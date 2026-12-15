import uuid

from sqlalchemy import select, update

from app.core.db import system_session, tenant_session
from app.models import Job, LeadList
from app.modules.jobs import queue
from app.worker import HANDLERS, Worker
from tests.conftest import login


async def _enqueue(tenant_id, kind="noop", payload=None, max_attempts=3):
    async with tenant_session(tenant_id) as s:
        job = await queue.enqueue(s, kind, payload or {}, max_attempts=max_attempts)
        return job.id


async def test_skip_locked_claims_each_job_once(client):
    t = uuid.UUID((await login(client, "jobs-a"))["tenant_id"])
    ids = {await _enqueue(t) for _ in range(3)}
    claimed = set()
    for w in ("w1", "w2", "w3", "w4"):
        async with system_session() as s:
            j = await queue.claim(s, w, 60)
        if j:
            claimed.add(j["id"])
    assert claimed == ids


async def test_retry_with_backoff_then_final_failure(client, monkeypatch):
    auth = await login(client, "jobs-b")
    t = uuid.UUID(auth["tenant_id"])
    icp = (
        await client.post(
            "/api/v1/icps", json={"name": "x", "sectors": ["hotels"]}, headers=auth["headers"]
        )
    ).json()
    ll = (
        await client.post("/api/v1/lead-lists", json={"icp_id": icp["id"]}, headers=auth["headers"])
    ).json()

    async def boom(*_):
        raise RuntimeError("provider down")

    monkeypatch.setitem(HANDLERS, "build_lead_list", boom)
    w = Worker("w")
    for attempt in range(1, 4):
        assert await w.run_once() is True
        async with tenant_session(t) as s:
            job = (
                await s.execute(select(Job).where(Job.idempotency_key == f"lead_list:{ll['id']}"))
            ).scalar_one()
            assert job.attempts == attempt and "provider down" in job.last_error
            if attempt < 3:
                assert job.status == "queued" and job.run_after is not None
                await s.execute(
                    update(Job).where(Job.id == job.id).values(run_after=job.created_at)
                )  # skip the backoff wait
    async with tenant_session(t) as s:
        job = (
            await s.execute(select(Job).where(Job.idempotency_key == f"lead_list:{ll['id']}"))
        ).scalar_one()
        lst = (
            await s.execute(select(LeadList).where(LeadList.id == uuid.UUID(ll["id"])))
        ).scalar_one()
    assert job.status == "failed"
    assert lst.status == "failed" and "provider down" in lst.error


def test_backoff_is_capped():
    assert queue.backoff_seconds(1) == 15
    assert queue.backoff_seconds(3) == 60
    assert queue.backoff_seconds(20) == 900
