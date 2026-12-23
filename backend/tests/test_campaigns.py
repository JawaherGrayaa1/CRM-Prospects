"""Campaigns end to end, over local SMTP and IMAP servers: who gets a follow-up, and above all
who must not."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.core.db import tenant_session
from app.modules.sending import service as sending
from app.modules.sending import smtp
from tests.conftest import login
from tests.test_email_drafts import _drafts, _review
from tests.test_email_sending import ME, _get, _live, _post, _work, inbox  # noqa: F401
from tests.test_replies import _answer, _bounce, _check, _setup, imap_box  # noqa: F401

STEPS = [
    {"delay_days": 3, "body": "Bonjour,\n\nAvez-vous vu mon message à {{societe}} ?"},
    {"delay_days": 5, "body": "Dernier message de {{mon_entreprise}}."},
]


async def _ready(client, monkeypatch, inbox, imap_box, name):  # noqa: F811
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, name)
    for d in drafts:
        await _review(client, auth, d)
    return auth, list_id, drafts


async def _launch(client, auth, list_id, kind="test", steps=STEPS, code=201):
    r = await _post(
        client, auth, "/campaigns", list_id=list_id, name="Relance", kind=kind, steps=steps
    )
    assert r.status_code == code, r.text
    return r.json()


async def _due(auth):
    """Time passes: whatever was waiting is due now."""
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(
            text("UPDATE campaign_enrollments SET next_at = now() WHERE next_at > now()")
        )
        await s.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
    await _work()


def _states(campaign):
    return {e["company_name"]: e["status"] for e in campaign["enrollments"]}


async def test_test_campaign_only_writes_to_me_and_stops(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, imap_box, "camp-test")
    c = await _launch(client, auth, list_id)
    url = f"/campaigns/{c['id']}"
    await _work()
    assert len(inbox.received) == 3
    c = await _get(client, auth, url)
    for e in c["enrollments"]:  # a day counts as a minute
        wait = datetime.fromisoformat(e["next_at"]) - datetime.now(UTC)
        assert timedelta(minutes=2) < wait <= timedelta(minutes=3) and e["sent"] == 1
    await _work()
    assert len(inbox.received) == 3  # not due yet

    first = {m["Subject"].split("[Test – ")[1].split("]")[0]: m for _, m in inbox.received}
    names = sorted(first)
    imap_box.add(_answer(first[names[0]], "Oui, volontiers"))
    link = first[names[1]]["List-Unsubscribe"][1:-1]
    await client.post(link[link.index("/api") :])
    await _due(auth)  # the reply was not read before: the campaign reads it itself
    assert _states(await _get(client, auth, url)) == {
        names[0]: "replied", names[1]: "unsubscribed", names[2]: "active",
    }  # fmt: skip
    [(_, follow)] = inbox.received[3:]
    assert follow["Subject"] == f"Re: {first[names[2]]['Subject']}"
    assert follow["In-Reply-To"] == first[names[2]]["Message-ID"]
    assert f"message à {names[2]} ?" in follow.get_body(("plain",)).get_content()
    assert "/api/v1/unsubscribe/" in follow.get_body(("plain",)).get_content()

    await _due(auth)
    last = inbox.received[-1][1]
    assert last["References"].split() == [first[names[2]]["Message-ID"], follow["Message-ID"]]
    c = await _get(client, auth, url)
    assert c["status"] == "finished" and _states(c)[names[2]] == "finished"
    await _due(auth)
    assert len(inbox.received) == 5 and {r[0] for r, _ in inbox.received} == {ME}
    # nothing changed for the companies
    assert await _get(client, auth, "/settings/exclusions") == []
    assert {d["status"] for d in (await _drafts(client, auth, list_id))["items"]} == {"approved"}
    other = await login(client, "camp-other")
    assert await _get(client, other, "/campaigns") == []


async def test_real_campaign(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, imap_box, "camp-real")
    out = await _launch(client, auth, list_id, "real", code=409)
    assert out["detail"]["code"] == "mode_not_live" and inbox.received == []
    _live(monkeypatch)
    # one first email left before the campaign
    d = drafts[0]
    await _post(client, auth, f"/drafts/{d['id']}/send", version=d["version"])
    await _work()
    c = await _launch(client, auth, list_id, "real")
    url = f"/campaigns/{c['id']}"
    await _due(auth)
    await _due(auth)
    sent = {m["To"]: m for _, m in inbox.received}
    assert len(inbox.received) == 6  # three first emails, one follow-up each: no double
    assert set(sent) == {x["to_email"] for x in drafts}
    assert all(m["Subject"].startswith("Re: ") and m["In-Reply-To"] for m in sent.values())

    imap_box.add(_bounce(sent[drafts[0]["to_email"]]))
    imap_box.add(_answer(sent[drafts[1]["to_email"]], "Absent", Auto_Submitted="auto-replied"))
    await _post(client, auth, "/settings/exclusions", value=drafts[2]["to_email"])
    await _due(auth)
    states = _states(await _get(client, auth, url))
    assert states == {
        drafts[0]["company_name"]: "bounced",
        drafts[1]["company_name"]: "finished",  # a robot answered: the sequence goes on
        drafts[2]["company_name"]: "unsubscribed",
    }
    assert len(inbox.received) == 7
    assert (await _launch(client, auth, list_id, "real", code=409))["detail"]["code"] == (
        "nothing_to_send"
    )


async def test_back_to_test_mode_stops_real_follow_ups(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, _ = await _ready(client, monkeypatch, inbox, imap_box, "camp-lock")
    with monkeypatch.context() as m:
        _live(m)
        c = await _launch(client, auth, list_id, "real")
        await _due(auth)
        n = len(inbox.received)
    await _due(auth)
    assert len(inbox.received) == n
    got = await _get(client, auth, f"/campaigns/{c['id']}")
    assert {e["error"] for e in got["enrollments"]} == {"mode_not_live"}


async def test_pause_stop_and_unreadable_mailbox(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, imap_box, "camp-pause")
    _live(monkeypatch)
    c = await _launch(client, auth, list_id, "real")
    url = f"/campaigns/{c['id']}"
    assert (await _post(client, auth, f"{url}/status", status="paused")).status_code == 200
    await _due(auth)
    assert inbox.received == []  # first emails wait too
    await _post(client, auth, f"{url}/status", status="active")
    one = c["enrollments"][0]
    r = await _post(client, auth, f"{url}/enrollments/{one['id']}/stop")
    assert _states(r.json())[one["company_name"]] == "stopped"
    await _due(auth)
    assert len(inbox.received) == 2
    imap_box.password = "changed"  # replies cannot be read: do not chase anyone
    await _due(auth)
    assert len(inbox.received) == 2
    imap_box.password = "secret"
    r = await _post(client, auth, f"{url}/status", status="stopped")
    assert r.json()["status"] == "stopped" and set(_states(r.json()).values()) == {"stopped"}
    await _due(auth)
    assert len(inbox.received) == 2
    r = await _post(client, auth, f"{url}/status", status="active")
    assert r.status_code == 409


async def test_lost_connection_is_never_sent_twice(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, _ = await _ready(client, monkeypatch, inbox, imap_box, "camp-lost")
    inbox.reply = "451 later"
    c = await _launch(client, auth, list_id)
    await _work()
    inbox.reply = "250 OK"  # certainly not sent: tried again
    calls = []

    async def dropped(server, msg, sender, to):
        calls.append(to)
        raise smtp.DeliveryUnknown("lost")

    with monkeypatch.context() as m:
        m.setattr(sending.smtp, "send", dropped)
        await _due(auth)
    await _due(auth)
    got = await _get(client, auth, f"/campaigns/{c['id']}")
    assert len(calls) == 3 and inbox.received == []
    assert {e["error"] for e in got["enrollments"]} == {"delivery_unknown"}


async def test_launch_checks(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, "camp-checks")
    out = await _launch(client, auth, list_id, code=409)
    assert out["detail"]["code"] == "nothing_to_send"  # nothing approved
    for body, code in (("Bonjour {{nom}}", "placeholder"), ("Résultat garanti", "forbidden_word")):
        out = await _launch(
            client, auth, list_id, steps=[{"delay_days": 2, "body": body}], code=409
        )
        assert out["detail"]["issues"][0]["code"] == code
    await _launch(client, auth, list_id, steps=[{"delay_days": 1, "body": "x"}], code=422)
    viewer = await login(client, "camp-checks", roles=("viewer",))
    await _launch(client, viewer, list_id, code=403)
    assert await _check(client, auth) == 0
