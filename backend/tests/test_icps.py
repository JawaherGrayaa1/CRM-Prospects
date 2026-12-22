"""Deleting an ICP hides it and blocks new searches, but keeps what it already produced."""

from tests.conftest import login

ICP = {"name": "Hotels Sahel", "sectors": ["hotels"], "governorates": ["TN-51"]}


async def test_delete_hides_icp_and_keeps_its_lists(client):
    h = (await login(client, "icp-delete"))["headers"]
    icp_id = (await client.post("/api/v1/icps", json=ICP, headers=h)).json()["id"]
    kept_id = (await client.post("/api/v1/icps", json=ICP, headers=h)).json()["id"]
    r = await client.post("/api/v1/lead-lists", json={"icp_id": icp_id}, headers=h)
    list_id = r.json()["id"]
    # The database is shared by all tests: leave no queued job for the job tests to claim.
    await client.post(f"/api/v1/lead-lists/{list_id}/cancel", headers=h)

    assert (await client.delete(f"/api/v1/icps/{icp_id}", headers=h)).status_code == 204

    assert [i["id"] for i in (await client.get("/api/v1/icps", headers=h)).json()] == [kept_id]
    assert (await client.get(f"/api/v1/lead-lists/{list_id}", headers=h)).status_code == 200
    r = await client.post("/api/v1/lead-lists", json={"icp_id": icp_id}, headers=h)
    assert r.status_code == 404


async def test_delete_needs_write_role_and_same_tenant(client):
    owner = (await login(client, "icp-owner"))["headers"]
    viewer = (await login(client, "icp-owner", roles=("viewer",)))["headers"]
    other = (await login(client, "icp-other"))["headers"]
    icp_id = (await client.post("/api/v1/icps", json=ICP, headers=owner)).json()["id"]
    url = f"/api/v1/icps/{icp_id}"

    assert (await client.delete(url, headers=viewer)).status_code == 403
    assert (await client.delete(url, headers=other)).status_code == 404
    assert len((await client.get("/api/v1/icps", headers=owner)).json()) == 1
