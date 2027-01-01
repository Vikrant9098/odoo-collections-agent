import re

import pytest
from fastapi.testclient import TestClient

from guard import web
from guard.main import create_app

TOKEN = {"Authorization": "Bearer dev-agent-token"}


@pytest.fixture
def client(settings):
    web._failed_logins.clear()
    with TestClient(create_app(settings), follow_redirects=False) as test_client:
        yield test_client


def sign_in(client):
    assert client.post("/login", data={"name": "demo", "password": "demo"}).status_code == 303
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/").text)[1]


@pytest.mark.parametrize("path", ["/", "/activity", "/rules", "/schedule", "/runs/1"])
def test_pages_need_a_login(client, path):
    assert client.get(path).headers["location"] == "/login"


def test_forms_need_login_and_csrf_token(client):
    assert client.post("/items/1/approve").headers["location"] == "/login"
    sign_in(client)
    assert client.post("/items/1/approve", data={"csrf": "wrong"}).status_code == 403
    assert client.post("/agent-control/pause").status_code == 403


@pytest.mark.parametrize("path", ["/mcp", "/agent/tick", "/agent/runs/1", "/mcp/"])
def test_agent_api_needs_the_token(client, path):
    sign_in(client)  # a person's session does not open the agent's door
    assert client.post(path, json={}).status_code == 401
    assert client.post(path, json={}, headers={"Authorization": "Bearer x"}).status_code == 401


def test_agent_token_does_not_open_the_pages(client):
    assert client.get("/", headers=TOKEN).headers["location"] == "/login"
    assert client.post("/agent/tick", json={}, headers=TOKEN).json() == {"run_id": None}


def test_password_guessing_is_slowed_down(client):
    for _ in range(10):
        assert client.post("/login", data={"name": "demo", "password": "x"}).status_code == 401
    assert client.post("/login", data={"name": "demo", "password": "demo"}).status_code == 429


def test_pause_and_rules_page(client):
    csrf = sign_in(client)
    client.post("/agent-control/pause", data={"csrf": csrf})
    assert "The agent is paused" in client.get("/").text
    assert "message_post" in client.get("/rules").text


def test_schedule_is_changed_on_the_page(client):
    csrf = sign_in(client)
    form = {"csrf": csrf, "mode": "interval", "every_minutes": "20", "run_at": "08:30"}
    client.post("/schedule", data=form)
    assert "every 20 minutes" in client.get("/activity").text
    client.post("/schedule", data=form | {"every_minutes": "1"})
    assert "Not saved" in client.get("/schedule").text
    assert "every 20 minutes" in client.get("/activity").text
    assert client.post("/schedule", data=form | {"csrf": "x"}).status_code == 403
    assert client.post("/demo-reset", data={"csrf": "x"}).status_code == 403


def test_unknown_run(client):
    sign_in(client)
    assert client.get("/runs/99").status_code == 404
