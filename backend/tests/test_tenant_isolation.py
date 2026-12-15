"""Tenant isolation is enforced by Postgres RLS (spec ch. 8: zero cross-tenant leakage).
These tests attack it from the API and directly in SQL as the runtime role."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import system_session, tenant_session
from tests.conftest import login

ICP = {"name": "Hotels Sahel", "sectors": ["hotels"], "governorates": ["TN-51"]}


async def test_other_tenant_cannot_read_or_change(client):
    a = await login(client, "tenant-a")
    b = await login(client, "tenant-b")
    r = await client.post("/api/v1/icps", json=ICP, headers=a["headers"])
    icp_id = r.json()["id"]

    assert (await client.get(f"/api/v1/icps/{icp_id}", headers=b["headers"])).status_code == 404
    assert (
        await client.put(f"/api/v1/icps/{icp_id}", json=ICP, headers=b["headers"])
    ).status_code == 404
    assert icp_id not in [
        i["id"] for i in (await client.get("/api/v1/icps", headers=b["headers"])).json()
    ]
    r = await client.post("/api/v1/lead-lists", json={"icp_id": icp_id}, headers=b["headers"])
    assert r.status_code == 404


async def test_rls_in_sql_as_app_role(client):
    a = await login(client, "tenant-c")
    b = await login(client, "tenant-d")
    await client.post("/api/v1/icps", json=ICP, headers=a["headers"])
    ta, tb = uuid.UUID(a["tenant_id"]), uuid.UUID(b["tenant_id"])

    async with tenant_session(tb) as s:
        n = (
            await s.execute(text("SELECT count(*) FROM icps WHERE tenant_id = :t"), {"t": ta})
        ).scalar_one()
        assert n == 0  # even an explicit filter on A's id sees nothing
    async with system_session() as s:  # no tenant set at all
        assert (await s.execute(text("SELECT count(*) FROM icps"))).scalar_one() == 0
        assert (await s.execute(text("SELECT count(*) FROM tenants"))).scalar_one() == 0

    with pytest.raises(DBAPIError):  # writing into another tenant violates WITH CHECK
        async with tenant_session(tb) as s:
            await s.execute(
                text("INSERT INTO icps (tenant_id, name, created_by) VALUES (:t, 'x', 'evil')"),
                {"t": ta},
            )


async def test_usage_ledger_is_append_only(client):
    a = await login(client, "tenant-e")
    ta = uuid.UUID(a["tenant_id"])
    async with tenant_session(ta) as s:
        await s.execute(text("INSERT INTO usage_events (action) VALUES ('search')"))
    with pytest.raises(DBAPIError):
        async with tenant_session(ta) as s:
            await s.execute(text("UPDATE usage_events SET credits = 0"))


async def test_requires_token(client):
    assert (await client.get("/api/v1/icps")).status_code == 401
    r = await client.get("/api/v1/icps", headers={"Authorization": "Bearer forged.token.x"})
    assert r.status_code == 401


async def test_viewer_cannot_write(client):
    v = await login(client, "tenant-f", roles=("viewer",))
    assert (await client.post("/api/v1/icps", json=ICP, headers=v["headers"])).status_code == 403
