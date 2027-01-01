"""The process that is always on:  python -m agent.worker

It asks the guard every few seconds whether there is work. It keeps no state of its own, so it
can be stopped or killed at any moment: the guard notices, and starts the run again.
"""

from __future__ import annotations

import asyncio
import logging
import signal
from dataclasses import asdict
from functools import partial

import httpx

from agent.config import Settings
from agent.guard_client import GuardClient
from agent.llm import LLM, ModelError, create_llm
from agent.loop import AgentRun, LimitReached, Stats, Unfinished, run_with_deadline
from agent.trace import ModelCall, Traced
from agent.writer import Writer

logger = logging.getLogger("agent")


class Worker:
    def __init__(self, settings: Settings, guard: GuardClient, llm: LLM) -> None:
        self._settings, self._guard, self._llm = settings, guard, llm
        self._writer = Writer(settings.gateway_url, settings.gateway_api_key.get_secret_value())

    async def forever(self) -> None:
        while True:
            try:
                run_id = (await self._guard.tick(busy=False))["run_id"]
                if run_id is not None:
                    await self.run_once(run_id)
            except httpx.HTTPError as exc:
                # The guard is restarting or unreachable: keep asking.
                logger.warning("guard not available: %s", type(exc).__name__)
            await asyncio.sleep(self._settings.tick_seconds)

    async def run_once(self, run_id: int) -> None:
        """Run, watch for a stop signal at the same time, and always report the result."""
        logger.info("run %d started with %s", run_id, self._llm.name)
        if isinstance(self._llm, Traced):
            self._llm.on_call = partial(self._report_call, run_id)
        stats = Stats()
        error = ""
        work = asyncio.create_task(self._work(stats))
        watch = asyncio.create_task(self._cancel_when_paused(work))
        try:
            await work
        except asyncio.CancelledError:
            if not work.cancelled() or _shutting_down():
                raise  # the process itself is shutting down
            error = "paused by a person"
        except (ModelError, LimitReached, Unfinished) as exc:
            error = str(exc)
        except Exception as exc:
            logger.exception("run %d failed", run_id)
            error = f"unexpected error: {type(exc).__name__}"
        finally:
            watch.cancel()
        status = "failed" if error else "completed"
        logger.info("run %d %s %s", run_id, status, error)
        await self._report(run_id, status, error, stats)

    async def _work(self, stats: Stats) -> None:
        async with self._guard.tools() as tools:
            run = AgentRun(
                self._llm,
                tools,
                self._writer,
                max_steps=self._settings.max_steps,
                max_cost_usd=self._settings.max_run_cost_usd,
            )
            run.stats = stats
            try:
                await run_with_deadline(run, self._settings.max_run_minutes)
            except (ModelError, LimitReached, Unfinished) as exc:
                # Leave the connection normally; raising here would wrap the error in a group.
                failure = exc
            else:
                return
        raise failure

    async def _cancel_when_paused(self, work: asyncio.Task[None]) -> None:
        while True:
            await asyncio.sleep(self._settings.tick_seconds)
            try:
                if (await self._guard.tick(busy=True)).get("stop"):
                    work.cancel()
                    return
            except httpx.HTTPError:
                continue

    async def _report_call(self, run_id: int, call: ModelCall) -> None:
        """For the run page, while the run is going on. A lost record must not stop the run."""
        try:
            await self._guard.report_call(run_id, **asdict(call))
        except httpx.HTTPError as exc:
            logger.warning("model call not recorded: %s", type(exc).__name__)

    async def _report(self, run_id: int, status: str, error: str, stats: Stats) -> None:
        for attempt in range(5):
            try:
                await self._guard.report(
                    run_id, status=status, error=error[:500], model=self._llm.name, **asdict(stats)
                )
                return
            except httpx.HTTPError:
                await asyncio.sleep(2**attempt)
        logger.error("run %d could not be reported", run_id)


def _shutting_down() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "httpx2", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = Settings()
    guard = GuardClient(settings.guard_url, settings.guard_token.get_secret_value())
    llm = create_llm(settings)
    task = asyncio.create_task(Worker(settings, guard, llm).forever())
    loop = asyncio.get_running_loop()
    for name in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(name, task.cancel)
        except NotImplementedError:  # Windows: Ctrl+C still raises KeyboardInterrupt
            break
    logger.info("agent ready, using %s: %s", settings.llm, llm.name)
    try:
        await task
    except asyncio.CancelledError:
        logger.info("agent stopped")
    finally:
        await guard.close()


if __name__ == "__main__":
    asyncio.run(main())
