"""The dashboard's figures, checked against emails really sent and answered over the local
SMTP and IMAP servers."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.db import tenant_session
from tests.conftest import login
from tests.test_campaigns import _due, _launch, _ready
from tests.test_email_sending import _get, _live, _post, _work, inbox  # noqa: F401
from tests.test_replies import _answer, _bounce, _check, _setup, _test_send, imap_box  # noqa: F401


async def _sql(auth, sql, **params):
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(text(sql), params)


def _types(d):
    return {e["type"] for e in d["activity"]}


async def test_nothing_sent_yet(client):
    auth = await login(client, "dash-empty", roles=("viewer",))
    d = await _get(client, auth, "/dashboard")
    zero = {"sent": 0, "contacted": 0, "replied": 0, "meetings": None, "opportunities": 0}
    assert d["days"] == 30 and d["test"] is False
    assert d["current"] == d["previous"] == zero
    assert d["activity"] == d["campaigns"] == []
    assert [w["replies"] for w in d["weeks"]] == [0] * 8
    days = [date.fromisoformat(w["start"]) for w in d["weeks"]]
    assert all(x.weekday() == 0 for x in days)
    assert {b - a for a, b in zip(days, days[1:], strict=False)} == {timedelta(days=7)}


@pytest.mark.parametrize("days", ["0", "31", "abc"])
async def test_other_periods_are_refused(client, days):
    auth = await login(client, "dash-empty")
    r = await client.get(f"/api/v1/dashboard?days={days}", headers=auth["headers"])
    assert r.status_code == 422
    assert (await client.get("/api/v1/dashboard")).status_code == 401


async def test_real_campaign(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, imap_box, "dash-real")
    _live(monkeypatch)
    c = await _launch(client, auth, list_id, "real")
    await _due(auth)
    sent = {m["To"]: m for _, m in inbox.received}
    assert len(sent) == 3
    imap_box.add(_answer(sent[drafts[0]["to_email"]], "Oui, je suis intéressé, appelez-moi"))
    imap_box.add(_bounce(sent[drafts[1]["to_email"]]))
    imap_box.add(_answer(sent[drafts[2]["to_email"]], "Désinscription"))
    await _check(client, auth)

    d = await _get(client, auth, "/dashboard?days=7")
    left = len(inbox.received)
    assert d["test"] is False
    assert d["current"] == {
        "sent": left, "contacted": 3, "replied": 1, "meetings": None, "opportunities": 1,
    }  # fmt: skip
    assert d["previous"]["sent"] == 0
    assert sum(w["replies"] for w in d["weeks"]) == 1  # neither the bounce nor the unsubscribe
    assert {"sent", "reply", "unsubscribed"} <= _types(d)
    [reply] = [e for e in d["activity"] if e["type"] == "reply"]
    assert reply["company"] == drafts[0]["company_name"] and reply["detail"] == "interested"
    [gone] = [e for e in d["activity"] if e["type"] == "unsubscribed"]  # not once per source
    assert gone["company"] == drafts[2]["company_name"]
    assert d["campaigns"] == []  # every company is done: the campaign is over
    assert (await _get(client, auth, f"/campaigns/{c['id']}"))["status"] == "finished"

    # the same emails, 10 days ago: now in the previous week
    await _sql(auth, "UPDATE email_sends SET attempted_at = attempted_at - interval '10 days'")
    d = await _get(client, auth, "/dashboard?days=7")
    assert (d["current"]["sent"], d["previous"]["sent"]) == (0, left)
    assert (d["previous"]["contacted"], d["previous"]["replied"]) == (3, 1)
    assert (await _get(client, auth, "/dashboard?days=30"))["current"]["sent"] == left

    other = await login(client, "dash-other")
    d = await _get(client, other, "/dashboard")
    assert d["current"]["sent"] == d["current"]["opportunities"] == 0
    assert d["activity"] == [] and sum(w["replies"] for w in d["weeks"]) == 0


async def test_tests_are_shown_until_a_company_is_written_to(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, imap_box, "dash-test")
    c = await _launch(client, auth, list_id)
    await _work()
    imap_box.add(_answer(inbox.received[0][1], "Oui, volontiers"))
    await _check(client, auth)
    await _post(client, auth, f"/campaigns/{c['id']}/status", status="paused")
    d = await _get(client, auth, "/dashboard")
    assert d["test"] is True
    assert (d["current"]["sent"], d["current"]["replied"]) == (3, 1)
    [mine] = d["campaigns"]
    assert mine == {
        "id": c["id"], "name": "Relance", "test": True, "status": "paused",
        "contacted": 3, "replied": 1, "meetings": None,
    }  # fmt: skip

    _live(monkeypatch)
    await _post(client, auth, f"/drafts/{drafts[0]['id']}/send", version=drafts[0]["version"])
    await _work()
    d = await _get(client, auth, "/dashboard")
    assert d["test"] is False
    assert (d["current"]["sent"], d["current"]["replied"]) == (1, 0)  # tests are not added
    assert d["campaigns"] == [mine]


async def test_answers_and_blocked_sends(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, "dash-blocked")
    d = await _get(client, auth, "/dashboard")
    [todo] = d["activity"]
    assert (todo["type"], todo["count"], todo["list_id"]) == ("to_validate", 3, list_id)

    mail = await _test_send(client, auth, inbox, drafts[0])
    imap_box.add(_answer(mail, "Oui, je suis intéressé"))
    await _check(client, auth)
    [reply] = (await _get(client, auth, "/replies"))["items"]
    r = await _post(client, auth, f"/replies/{reply['id']}/answer", body="Merci, à demain.")
    assert r.status_code == 200, r.text
    assert (await _get(client, auth, "/dashboard"))["current"]["sent"] == 1  # not the answer

    await _sql(
        auth,
        "INSERT INTO email_sends (kind, draft_id, draft_version, company_id, status, to_email,"
        " language, subject, attempted_at, created_by)"
        " SELECT 'real', id, version, company_id, 'sent', to_email, language, subject, now(), 'x'"
        " FROM email_drafts WHERE id = :id",
        id=drafts[0]["id"],
    )
    await _sql(
        auth,
        "INSERT INTO audit_log (actor, action, entity, entity_id, data)"
        " SELECT 'system', 'email.refused', 'email_send', id::text,"
        """ '{"reason": "message_refused: 554 spam"}' FROM email_sends WHERE kind = 'real'""",
    )
    d = await _get(client, auth, "/dashboard")
    [blocked] = [e for e in d["activity"] if e["type"] == "blocked"]
    assert blocked["detail"] == "message_refused"  # not the words of the mail server
    assert blocked["company"] == drafts[0]["company_name"] and blocked["list_id"] == list_id
    await _post(client, auth, "/settings/sending/pause", paused=True)
    first = (await _get(client, auth, "/dashboard"))["activity"][0]
    assert (first["type"], first["company"], first["detail"]) == ("paused", None, None)


async def test_week_of_a_reply_is_local(client, monkeypatch, inbox, imap_box):  # noqa: F811
    """Sunday 23:30 UTC is already Monday in Tunis."""
    auth, _, drafts = await _setup(client, monkeypatch, inbox, imap_box, "dash-week")
    mail = await _test_send(client, auth, inbox, drafts[0])
    imap_box.add(_answer(mail, "Oui, volontiers"))
    await _check(client, auth)
    monday = date.fromisoformat((await _get(client, auth, "/dashboard"))["weeks"][4]["start"])
    at = datetime(monday.year, monday.month, monday.day, tzinfo=UTC) - timedelta(minutes=30)
    await _sql(auth, "UPDATE email_replies SET received_at = :at", at=at)
    d = await _get(client, auth, "/dashboard")
    assert [w["replies"] for w in d["weeks"]] == [0, 0, 0, 0, 1, 0, 0, 0]
