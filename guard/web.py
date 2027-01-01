"""Web pages for people, and the small API the agent reports to."""

from __future__ import annotations

import hmac
import json
import secrets
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from guard.odoo import OdooError
from guard.policy import PolicyViolation
from guard.schedule import DAYS, Schedule
from guard.service import Guard

# Every endpoint is async, so all database access happens on one thread. SQLite answers in
# microseconds, which is why it may run on the event loop.
router = APIRouter()
templates = Jinja2Templates(Path(__file__).parent / "templates")
templates.env.filters["fromjson"] = json.loads


def _local(at: str, tz: ZoneInfo, seconds: bool = False) -> str:
    """Stored times are UTC. People read them in the client's time zone."""
    form = "%d %b, %H:%M:%S" if seconds else "%d %b, %H:%M"
    return datetime.fromisoformat(at).astimezone(tz).strftime(form)


templates.env.filters["local"] = _local
_failed_logins: deque[float] = deque(maxlen=10)


def get_guard(request: Request) -> Guard:
    return request.app.state.guard  # type: ignore[no-any-return]


GuardDep = Annotated[Guard, Depends(get_guard)]


class LoginRequired(Exception):
    """Handled in main.py: redirects to the login page."""


def current_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise LoginRequired
    return str(user)


async def form_user(request: Request, csrf: Annotated[str, Form()] = "") -> str:
    """For every form that changes something: signed in, and sent from our own page."""
    user = current_user(request)
    if not hmac.compare_digest(csrf, request.session.get("csrf", "")):
        raise HTTPException(403, "This form has expired. Reload the page.")
    return user


User = Annotated[str, Depends(current_user)]
FormUser = Annotated[str, Depends(form_user)]


def _page(request: Request, name: str, status: int = 200, **values: Any) -> HTMLResponse:
    guard = get_guard(request)
    shared = {
        "user": request.session.get("user"),
        "csrf": request.session.get("csrf"),
        "flash": request.session.pop("flash", None),
        "paused": guard.paused,
        "silent": guard.store.get("silent"),
        "demo": guard.settings.odoo_mode == "demo",
        "page": name,
        "tz": guard.settings.tz,
    }
    return templates.TemplateResponse(request, f"{name}.html", shared | values, status_code=status)


def _back(request: Request, message: str, to: str = "/") -> RedirectResponse:
    request.session["flash"] = message
    return RedirectResponse(to, status_code=303)


# --- Sign in ----------------------------------------------------------------------------


@router.get("/login")
async def login_page(request: Request) -> Response:
    return _page(request, "login")


@router.post("/login")
async def login(
    request: Request,
    guard: GuardDep,
    name: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    # Ten wrong passwords within five minutes lock the form for everybody. With one or two
    # approvers that is acceptable, and it stops guessing.
    if len(_failed_logins) == _failed_logins.maxlen and time.monotonic() - _failed_logins[0] < 300:
        return _page(request, "login", 429, error="Too many attempts. Wait five minutes.")
    settings = guard.settings
    name_ok = hmac.compare_digest(name.encode(), settings.approver_name.encode())
    password_ok = hmac.compare_digest(
        password.encode(), settings.approver_password.get_secret_value().encode()
    )
    if not (name_ok and password_ok):
        _failed_logins.append(time.monotonic())
        guard.store.audit("guard", "login_failed")
        return _page(request, "login", 401, error="Name or password is wrong.")
    request.session.clear()
    request.session.update(user=name, csrf=secrets.token_urlsafe(24))
    guard.store.audit(name, "login")
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
async def logout(request: Request, _: FormUser) -> Response:
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# --- Pages ------------------------------------------------------------------------------


@router.get("/")
async def inbox(request: Request, guard: GuardDep, _: User) -> Response:
    try:
        items, error = await guard.open_items(), None
    except OdooError as exc:
        items, error = [], str(exc)
    done = guard.store.rows(
        "SELECT * FROM items WHERE status NOT IN ('pending', 'sending', 'unknown', 'reset') "
        "ORDER BY decided_at DESC, id DESC LIMIT 15"
    )
    return _page(request, "inbox", items=items, done=done, error=error)


@router.get("/activity")
async def activity(request: Request, guard: GuardDep, _: User) -> Response:
    return _page(
        request,
        "activity",
        runs=guard.store.rows(
            "SELECT runs.*, "
            "(SELECT count(*) FROM items WHERE run_id = runs.id AND kind = 'reminder') "
            "AS reminders, "
            "(SELECT count(*) FROM items WHERE run_id = runs.id AND kind = 'escalation') "
            "AS escalations FROM runs ORDER BY id DESC LIMIT 50"
        ),
        # The page reloads itself while something is going on.
        live=bool(
            guard.store.get("run_requested")
            or guard.store.one("SELECT id FROM runs WHERE status = 'running'")
        ),
        audit=guard.store.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 60"),
        broken=guard.store.first_broken_audit_row(),
        heartbeat=guard.store.get("heartbeat"),
        month_cost=guard.month_cost(),
        budget=guard.settings.monthly_budget_usd,
        schedule=guard.schedule.describe(),
        next_run=guard.next_run(),
        timezone=guard.settings.timezone,
    )


@router.get("/runs/{run_id}")
async def run_page(request: Request, guard: GuardDep, _: User, run_id: int) -> Response:
    run = guard.store.one("SELECT * FROM runs WHERE id = ?", run_id)
    if run is None:
        raise HTTPException(404, "No such run")
    try:
        items = await guard.run_items(run_id)
    except OdooError as exc:
        return _back(request, f"Customer data is not available: {exc}.", "/activity")
    seconds = None
    if run["finished_at"]:
        took = datetime.fromisoformat(run["finished_at"]) - datetime.fromisoformat(
            run["started_at"]
        )
        seconds = int(took.total_seconds())
    return _page(
        request,
        "run",
        run=run,
        items=items,
        steps=guard.run_steps(run_id),
        calls=guard.store.rows("SELECT * FROM model_calls WHERE run_id = ? ORDER BY id", run_id),
        seconds=seconds,
    )


@router.get("/schedule")
async def schedule_page(request: Request, guard: GuardDep, _: User) -> Response:
    return _page(
        request,
        "schedule",
        schedule=guard.schedule,
        all_days=DAYS,
        next_run=guard.next_run(),
        timezone=guard.settings.timezone,
    )


@router.post("/schedule")
async def save_schedule(
    request: Request,
    guard: GuardDep,
    user: FormUser,
    mode: Annotated[str, Form()],
    every_minutes: Annotated[int, Form()],
    run_at: Annotated[str, Form()],
    days: Annotated[list[str] | None, Form()] = None,
) -> Response:
    try:
        guard.set_schedule(Schedule(mode, every_minutes, run_at, tuple(days or ())), user)
    except ValueError as exc:
        return _back(request, f"Not saved: {exc}.", "/schedule")
    return _back(request, f"Saved. The agent runs {guard.schedule.describe()}.", "/schedule")


@router.post("/demo-reset")
async def demo_reset(request: Request, guard: GuardDep, user: FormUser) -> Response:
    try:
        guard.reset_demo(user)
    except PolicyViolation as exc:
        return _back(request, f"Not possible: {exc}.")
    return _back(request, "Reset. The next run looks at every customer again.", "/schedule")


@router.get("/rules")
async def rules(request: Request, guard: GuardDep, _: User) -> Response:
    return _page(request, "rules", policy=guard.policy)


# --- Decisions --------------------------------------------------------------------------


@router.post("/items/{item_id}/{action}")
async def decide(
    request: Request,
    guard: GuardDep,
    user: FormUser,
    item_id: int,
    action: Literal["approve", "reject", "resolve", "was_sent", "not_sent"],
    body: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
) -> Response:
    messages = {
        "sent": "Reminder sent.",
        "outdated": "Not sent: an invoice was paid or changed. The agent will look at it again.",
        "pending": "Not sent: Odoo refused or could not be reached. You can try again.",
        "unknown": "The connection broke while sending. Check in Odoo whether it went out.",
    }
    try:
        if action == "approve":
            # Browsers send line breaks as \r\n.
            status = await guard.approve(item_id, user, body.replace("\r\n", "\n"))
            return _back(request, messages[status])
        if action == "reject":
            guard.reject(item_id, user, note)
        elif action == "resolve":
            guard.resolve(item_id, user, note)
        else:
            guard.confirm_delivery(item_id, user, action == "was_sent")
    except PolicyViolation as exc:
        return _back(request, f"Not possible: {exc}.")
    return _back(request, "Saved.")


@router.post("/agent-control/{action}")
async def control(
    request: Request, guard: GuardDep, user: FormUser, action: Literal["pause", "resume", "run"]
) -> Response:
    if action == "run":
        guard.store.set("run_requested", user)
        guard.store.audit(user, "run_requested")
        return _back(request, "The agent starts within a few seconds.", "/activity")
    guard.pause(user, action == "pause")
    return _back(request, "Agent paused." if action == "pause" else "Agent resumed.")


# --- API for the agent process (its token is checked in main.py) ------------------------


class Tick(BaseModel):
    busy: bool = False


class RunReport(BaseModel):
    status: Literal["completed", "failed"]
    model: str = Field(max_length=100)
    steps: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    summary: str = Field(default="", max_length=4000)
    error: str = Field(default="", max_length=500)


class CallReport(BaseModel):
    url: str = Field(max_length=300)
    model: str = Field(max_length=200)
    attempt: int = Field(ge=1)
    status: str = Field(max_length=100)
    seconds: float = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    detail: str = Field(max_length=300)


@router.post("/agent/tick")
async def tick(body: Tick, guard: GuardDep) -> dict[str, Any]:
    return await guard.tick(body.busy)


@router.post("/agent/runs/{run_id}", status_code=204)
async def report_run(run_id: int, body: RunReport, guard: GuardDep) -> None:
    await guard.finish_run(run_id, **body.model_dump())


@router.post("/agent/runs/{run_id}/calls", status_code=204)
async def report_call(run_id: int, body: CallReport, guard: GuardDep) -> None:
    guard.record_call(run_id, **body.model_dump())


@router.get("/healthz")
async def healthz(guard: GuardDep) -> dict[str, str]:
    guard.store.one("SELECT 1")
    return {"status": "ok"}
