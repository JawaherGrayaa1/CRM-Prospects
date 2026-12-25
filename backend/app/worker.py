"""Background worker: `python -m app.worker`.

Run as many replicas as needed; jobs are claimed with SKIP LOCKED so each runs once.
SIGTERM stops claiming new jobs and lets the current one finish (Kubernetes-friendly:
set terminationGracePeriodSeconds above the typical job duration).
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import time
import traceback
from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog

from app.core.config import get_settings
from app.core.db import dispose_engines, system_session, tenant_session
from app.core.logging import configure_logging, get_logger
from app.modules.campaigns import service as campaigns
from app.modules.crm import service as crm
from app.modules.drafting.service import generate_draft, mark_draft_failed
from app.modules.jobs import queue
from app.modules.leads.pipeline import ListCancelled, build_lead_list, mark_list_failed
from app.modules.replies import agent, answers
from app.modules.replies import service as replies
from app.modules.sending.service import mark_send_failed, send_queued

log = get_logger("worker")

Handler = Callable[[UUID, dict, UUID], Awaitable[dict | None]]


async def _build_list(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await build_lead_list(tenant_id, UUID(payload["list_id"]), job_id)


async def _build_list_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await mark_list_failed(tenant_id, UUID(payload["list_id"]), error)


async def _draft_email(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await generate_draft(tenant_id, UUID(payload["draft_id"]), payload["version"])


async def _draft_email_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await mark_draft_failed(tenant_id, UUID(payload["draft_id"]), payload["version"], error)


async def _send_email(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await send_queued(tenant_id, UUID(payload["send_id"]))


async def _send_email_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await mark_send_failed(tenant_id, UUID(payload["send_id"]), error)


async def _read_replies(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await replies.read_replies(tenant_id)


async def _sort_reply(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await replies.sort_reply(tenant_id, UUID(payload["reply_id"]))


async def _sort_reply_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await replies.sort_failed(tenant_id, UUID(payload["reply_id"]), error)


async def _campaign_step(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await campaigns.run_step(tenant_id, UUID(payload["enrollment_id"]))


async def _campaign_step_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await campaigns.step_failed(tenant_id, UUID(payload["enrollment_id"]), error)


async def _suggest_answer(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await answers.suggest(tenant_id, UUID(payload["reply_id"]))


async def _suggest_answer_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await answers.suggest_failed(tenant_id, UUID(payload["reply_id"]))


async def _decide_reply(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await agent.decide(tenant_id, UUID(payload["reply_id"]))


async def _decide_reply_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await agent.decide_failed(tenant_id, UUID(payload["reply_id"]), error)


async def _follow_up_reply(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await agent.follow_up(tenant_id, UUID(payload["reply_id"]), payload["at"])


async def _push_opportunity(tenant_id: UUID, payload: dict, job_id: UUID) -> dict | None:
    return await crm.push(tenant_id, UUID(payload["opportunity_id"]))


async def _push_opportunity_failed(tenant_id: UUID, payload: dict, error: str) -> None:
    await crm.push_failed(tenant_id, UUID(payload["opportunity_id"]))


HANDLERS: dict[str, Handler] = {
    "build_lead_list": _build_list,
    "draft_email": _draft_email,
    "send_email": _send_email,
    "read_replies": _read_replies,
    "sort_reply": _sort_reply,
    "campaign_step": _campaign_step,
    "suggest_answer": _suggest_answer,
    "decide_reply": _decide_reply,
    "follow_up_reply": _follow_up_reply,
    "push_opportunity": _push_opportunity,
}
ON_FINAL_FAILURE = {
    "build_lead_list": _build_list_failed,
    "draft_email": _draft_email_failed,
    "send_email": _send_email_failed,
    "sort_reply": _sort_reply_failed,
    "campaign_step": _campaign_step_failed,
    "suggest_answer": _suggest_answer_failed,
    "decide_reply": _decide_reply_failed,
    "push_opportunity": _push_opportunity_failed,
}


ENSURE_READERS_EVERY_S = 30


class Worker:
    def __init__(self, worker_id: str | None = None):
        self.settings = get_settings()
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_once(self) -> bool:
        """Claim and run one job. Returns False when the queue was empty."""
        async with system_session() as s:
            job = await queue.claim(s, self.worker_id, self.settings.job_lock_timeout_s)
        if not job:
            return False
        tenant_id: UUID = job["tenant_id"]
        structlog.contextvars.bind_contextvars(
            job_id=str(job["id"]), tenant_id=str(tenant_id), kind=job["kind"]
        )
        try:
            handler = HANDLERS[job["kind"]]
            await asyncio.wait_for(
                handler(tenant_id, job["payload"], job["id"]),
                timeout=self.settings.worker_job_timeout_s,
            )
            async with tenant_session(tenant_id) as s:
                await queue.mark_succeeded(s, job["id"])
            log.info("job.succeeded")
        except ListCancelled:
            async with tenant_session(tenant_id) as s:
                await queue.mark_succeeded(s, job["id"])
            log.info("job.cancelled")
        except queue.Defer as d:
            async with tenant_session(tenant_id) as s:
                await queue.defer(s, job, d)
            log.info("job.deferred", until=d.until.isoformat(), reason=d.reason)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            log.error(
                "job.failed",
                error=err,
                attempts=job["attempts"],
                trace=traceback.format_exc(limit=5),
            )
            async with tenant_session(tenant_id) as s:
                retry = await queue.mark_failed(s, job, err)
            if not retry and job["kind"] in ON_FINAL_FAILURE:
                await ON_FINAL_FAILURE[job["kind"]](tenant_id, job["payload"], err)
        finally:
            structlog.contextvars.clear_contextvars()
        return True

    async def run(self) -> None:
        log.info("worker.started", worker_id=self.worker_id)
        next_ensure = 0.0
        while not self._stop.is_set():
            try:
                if time.monotonic() >= next_ensure:
                    next_ensure = time.monotonic() + ENSURE_READERS_EVERY_S
                    async with system_session() as s:
                        await replies.ensure_readers(s)
                worked = await self.run_once()
            except Exception as e:  # DB blip: back off, don't die
                log.error("worker.loop_error", error=repr(e))
                worked = False
                await asyncio.sleep(5)
            if not worked:
                try:
                    await asyncio.wait_for(
                        self._stop.wait(), timeout=self.settings.worker_poll_interval_s
                    )
                except TimeoutError:
                    pass
        log.info("worker.stopped")


async def main() -> None:
    s = get_settings()
    configure_logging(s.log_level, json=s.env == "prod")
    w = Worker()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, w.stop)
    try:
        await w.run()
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(main())
