"""Durable job queue on Postgres.

Why not Celery/Redis for the MVP: jobs are created in the same transaction as the
lead list (no lost or orphan jobs), claiming uses FOR UPDATE SKIP LOCKED (safe with
many workers), expired locks are recovered, retries use exponential backoff, and there
is one less stateful system to operate. Multi-day email sequences will move to a
workflow engine (Temporal) in the next stage; see docs/architecture.md (decision D4).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any],
    *,
    idempotency_key: str | None = None,
    priority: int = 100,
    max_attempts: int = 3,
) -> Job:
    if idempotency_key:
        existing = (
            await session.execute(select(Job).where(Job.idempotency_key == idempotency_key))
        ).scalar_one_or_none()
        if existing:
            return existing
    job = Job(
        kind=kind,
        payload=payload,
        idempotency_key=idempotency_key,
        priority=priority,
        max_attempts=max_attempts,
    )
    session.add(job)
    await session.flush()
    return job


async def claim(session: AsyncSession, worker_id: str, lock_seconds: int) -> dict | None:
    row = (
        (
            await session.execute(
                text("SELECT * FROM claim_job(:w, :s)"), {"w": worker_id, "s": lock_seconds}
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


async def heartbeat(
    session: AsyncSession, job_id: UUID, lock_seconds: int, progress: dict[str, Any] | None = None
) -> None:
    values: dict[str, Any] = {"locked_until": datetime.now(UTC) + timedelta(seconds=lock_seconds)}
    if progress is not None:
        values["progress"] = progress
    await session.execute(update(Job).where(Job.id == job_id).values(**values))


async def mark_succeeded(session: AsyncSession, job_id: UUID) -> None:
    await session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(
            status="succeeded",
            finished_at=datetime.now(UTC),
            locked_by=None,
            locked_until=None,
            last_error=None,
        )
    )


def backoff_seconds(attempts: int) -> int:
    return min(15 * 2 ** max(attempts - 1, 0), 900)


async def mark_failed(session: AsyncSession, job: dict, error: str) -> bool:
    """Returns True if the job will be retried."""
    retry = job["attempts"] < job["max_attempts"]
    values: dict[str, Any] = {"last_error": error[:2000], "locked_by": None, "locked_until": None}
    if retry:
        values |= {
            "status": "queued",
            "run_after": datetime.now(UTC) + timedelta(seconds=backoff_seconds(job["attempts"])),
        }
    else:
        values |= {"status": "failed", "finished_at": datetime.now(UTC)}
    await session.execute(update(Job).where(Job.id == job["id"]).values(**values))
    return retry


class Defer(Exception):
    """Raised by a handler that is not allowed to run yet: try again at `until`. Unlike a
    failure, it does not use up an attempt."""

    def __init__(self, until: datetime, reason: str):
        super().__init__(reason)
        self.until = until
        self.reason = reason


async def defer(session: AsyncSession, job: dict, d: Defer) -> None:
    await session.execute(
        update(Job)
        .where(Job.id == job["id"])
        .values(
            status="queued",
            run_after=d.until,
            attempts=job["attempts"] - 1,
            locked_by=None,
            locked_until=None,
            progress={"waiting": d.reason},
        )
    )
