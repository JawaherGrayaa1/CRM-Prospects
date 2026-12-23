"""Replies through a real (local) IMAP server: which messages are taken from the mailbox,
what they mean, and what they change."""

import email.message
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import system_session, tenant_session
from app.modules.jobs import queue
from app.modules.replies import imap, parse, service, sorting
from app.modules.scoring.llm import LLMError, LLMResult
from tests.conftest import login
from tests.imap_server import FakeImap
from tests.test_email_drafts import _drafts, _review
from tests.test_email_sending import (  # noqa: F401 (inbox is a fixture)
    ME,
    _get,
    _live,
    _mailbox,
    _post,
    _ready,
    _work,
    inbox,
)

US = "jawaher@sender.example"


@pytest.fixture
def imap_box():
    box = FakeImap()
    yield box
    box.stop()


def _mail(sender, subject, body, *, to=US, html=None, **headers) -> bytes:
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, to, subject
    m["Date"] = datetime.now(UTC)
    m["Message-ID"] = f"<{uuid.uuid4()}@client.example>"
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    return m.as_bytes()


def _answer(sent, body, *, sender=None, **kw) -> bytes:
    """What a mail app sends when someone clicks "Reply"."""
    quoted = "\n".join("> " + ln for ln in sent.get_body(("plain",)).get_content().splitlines())
    text_ = f"{body}\n\nLe mer. 23 déc. 2026 à 10:00, Jawaher <{US}> a\nécrit :\n\n{quoted}\n"
    return _mail(
        sender or sent["To"],
        f"Re: {sent['Subject']}",
        text_,
        In_Reply_To=sent["Message-ID"],
        References=sent["Message-ID"],
        **kw,
    )


def _bounce(sent, status="5.1.1", action="failed") -> bytes:
    return (
        f"From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\nTo: {US}\n"
        "Subject: Delivery Status Notification (Failure)\n"
        f"Date: Wed, 23 Dec 2026 10:00:00 +0000\nMessage-ID: <{uuid.uuid4()}@google.com>\n"
        "MIME-Version: 1.0\n"
        'Content-Type: multipart/report; boundary="b"; report-type=delivery-status\n\n'
        "--b\nContent-Type: text/plain\n\nAddress not found\n\n"
        "--b\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; googlemail.com\n\n"
        f"Final-Recipient: rfc822; {sent['To']}\nAction: {action}\nStatus: {status}\n\n"
        f"--b\nContent-Type: message/rfc822\n\nMessage-ID: {sent['Message-ID']}\n"
        f"To: {sent['To']}\nSubject: x\n\nbody\n--b--\n"
    ).encode()


async def _setup(client, monkeypatch, inbox, imap_box, name, **kw):  # noqa: F811
    kw = {"imap_host": "127.0.0.1", "imap_port": imap_box.port} | kw
    return await _ready(client, monkeypatch, inbox, name, **kw)


async def _test_send(client, auth, inbox, draft):  # noqa: F811
    r = await _post(client, auth, f"/drafts/{draft['id']}/test-send", version=draft["version"])
    assert r.status_code == 200, r.text
    return inbox.received[-1][1]


async def _send_all(client, monkeypatch, auth, list_id, drafts, inbox):  # noqa: F811
    _live(monkeypatch)
    for d in drafts:
        await _review(client, auth, d)
    await _post(client, auth, f"/lead-lists/{list_id}/send-approved")
    await _work()
    return {msg["To"]: msg for _, msg in inbox.received}


async def _check(client, auth):
    r = await _post(client, auth, "/replies/check")
    assert r.status_code == 200, r.text
    return r.json()["new"]


# ------------------------------------------------------- the mailbox is someone's own
async def test_only_answers_are_taken_and_nothing_is_changed(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, _, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-private")
    private = imap_box.add(_mail("maman@family.example", "Dimanche", "On mange ensemble ?"))
    imap_box.commands.clear()
    # Nothing was sent yet: the mailbox is not even opened.
    assert await _check(client, auth) == 0 and imap_box.commands == []

    sent = await _test_send(client, auth, inbox, drafts[0])
    imap_box.add(sent.as_bytes())  # the test address is often the mailbox itself
    news = imap_box.add(_mail(f"Moi <{ME}>", "Photos", "Sans rapport avec le test"))
    answer = imap_box.add(_answer(sent, "Oui, jeudi 10h me convient.", sender=f"Moi <{ME}>"))
    other = imap_box.add(_mail("mailer-daemon@x.example", "Undelivered", "550 5.1.1 <a@b.example>"))
    assert await _check(client, auth) == 1

    page = await _get(client, auth, "/replies")
    [r] = page["items"]
    assert r["body"] == "Oui, jeudi 10h me convient." and r["from_name"] == "Moi"
    assert r["test"] is True and r["company_name"] == drafts[0]["company_name"]
    assert r["category"] == "interested" and r["sent_body"] == drafts[0]["body"]
    assert page["todo"] == 1 and page["counts"] == {"interested": 1} and page["synced_at"]

    # Someone unknown is judged on the headers alone. Those that might concern us (the test
    # address, a mail robot) are opened, and only the answer is kept.
    assert private not in imap_box.opened and {news, answer, other} >= set(imap_box.opened)
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        stored = (await s.execute(text("SELECT string_agg(body, ' ') FROM email_replies"))).scalar()
    assert "Sans rapport" not in stored and "mange" not in stored
    words = {c.split(" ")[0] + " " + c.split(" ")[1] for c in imap_box.commands if " " in c}
    assert words <= {
        "LOGIN " + f'"{US}"',
        "LOGIN " + US,
        "EXAMINE INBOX",
        "UID SEARCH",
        "UID FETCH",
    }
    assert all("PEEK" in c for c in imap_box.commands if "FETCH" in c)

    assert await _check(client, auth) == 0  # read once
    imap_box.uidvalidity += 1  # the server renumbered everything
    assert await _check(client, auth) == 0
    assert (await _get(client, auth, "/replies"))["total"] == 1

    other = await login(client, "rep-other")
    assert (await _get(client, other, "/replies"))["total"] == 0
    r = await client.get(f"/api/v1/replies/{r['id']}", headers=other["headers"])
    assert r.status_code == 404


async def test_a_test_reply_never_touches_the_company(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-test")
    sent = await _test_send(client, auth, inbox, drafts[0])
    imap_box.add(_answer(sent, "Merci de ne plus m'écrire."))
    imap_box.add(_bounce(sent))
    assert await _check(client, auth) == 2
    got = {r["category"]: r for r in (await _get(client, auth, "/replies"))["items"]}
    assert set(got) == {"unsubscribe", "bounce"} and all(r["test"] for r in got.values())
    assert await _get(client, auth, "/settings/exclusions") == []
    after = next(
        d for d in (await _drafts(client, auth, list_id))["items"] if d["id"] == drafts[0]["id"]
    )
    assert after["to_email"] == drafts[0]["to_email"] and after["issues"] == drafts[0]["issues"]


# --------------------------------------------------------------------- real consequences
async def test_unsubscribe_by_reply_and_correction(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-unsub")
    sent = await _send_all(client, monkeypatch, auth, list_id, drafts, inbox)
    to, msg = next(iter(sent.items()))
    imap_box.add(_answer(msg, "Désinscrivez-moi svp", sender="patron@autre.example"))
    assert await _check(client, auth) == 1
    [r] = (await _get(client, auth, "/replies"))["items"]
    assert r["category"] == "unsubscribe" and r["handled_at"] and not r["test"]
    excluded = {e["value"]: e["reason"] for e in await _get(client, auth, "/settings/exclusions")}
    assert excluded == {to: "reply", "patron@autre.example": "reply"}

    url, h = f"/api/v1/replies/{r['id']}", auth["headers"]
    r = (await client.patch(url, json={"category": "interested"}, headers=h)).json()
    assert r["category_source"] == "person" and r["handled_at"] is None
    assert await _get(client, auth, "/settings/exclusions") == []
    r = (await client.patch(url, json={"handled": True}, headers=h)).json()
    assert r["handled_at"] and (await _get(client, auth, "/replies?todo=true"))["total"] == 0
    assert (await client.patch(url, json={"category": "bounce"}, headers=h)).status_code == 409
    viewer = await login(client, "rep-unsub", roles=("viewer",))
    r = await client.patch(url, json={"handled": False}, headers=viewer["headers"])
    assert r.status_code == 403


async def test_bounces_mark_addresses_and_stop_the_mailbox(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-bounce")
    sent = list((await _send_all(client, monkeypatch, auth, list_id, drafts, inbox)).values())
    assert len(sent) == 3

    async def invalid():
        async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
            q = "SELECT value FROM contact_points WHERE verification = 'invalid'"
            return set((await s.execute(text(q))).scalars())

    imap_box.add(_bounce(sent[0], "4.4.1", action="delayed"))  # still trying: not a bounce
    assert await _check(client, auth) == 0
    imap_box.add(_bounce(sent[0], "5.7.1"))  # refused by policy: the address is fine
    assert await _check(client, auth) == 1 and await invalid() == set()
    imap_box.add(_bounce(sent[0]))
    imap_box.add(_bounce(sent[1]))
    assert await _check(client, auth) == 2
    assert await invalid() == {sent[0]["To"], sent[1]["To"]}
    assert (await _get(client, auth, "/settings/sending"))["mailbox"]["paused"] is False
    imap_box.add(_bounce(sent[2], "5.1.10"))
    await _check(client, auth)
    m = (await _get(client, auth, "/settings/sending"))["mailbox"]
    assert m["paused"] is True and m["paused_reason"] == "bounce_rate"
    r = await _post(client, auth, "/settings/sending/pause", paused=False)
    assert r.json()["mailbox"]["paused_reason"] is None


async def test_reply_found_without_references(client, monkeypatch, inbox, imap_box):  # noqa: F811
    """Some servers rewrite Message-ID on the way out."""
    auth, list_id, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-rewritten")
    sent = await _test_send(client, auth, inbox, drafts[0])
    link = sent["List-Unsubscribe"][1:-1]
    imap_box.add(_mail(ME, "Votre message", f"Pas intéressé\n\n> Se désinscrire : {link}"))
    imap_box.add(_mail(ME, f"RE : {sent['Subject']}", "Pas pour le moment"))
    forged = link[:-4] + "AAAA"
    imap_box.add(_mail(ME, "Autre", f"Bonjour\n\n> {forged}"))
    assert await _check(client, auth) == 2
    got = {r["category"] for r in (await _get(client, auth, "/replies"))["items"]}
    assert got == {"refused", "not_now"}


# ------------------------------------------------------------------------------ sorting
class SortLLM:
    name = "fake"

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    async def complete_json(self, system, user, schema, schema_name):
        self.prompts.append(user)
        if isinstance(self.answer, Exception):
            raise self.answer
        return LLMResult({"category": self.answer}, "fake-1", 10, 5)


async def test_model_sorts_what_is_not_obvious(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, _, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-ai")
    sent = await _test_send(client, auth, inbox, drafts[0])
    llm = SortLLM("wrong_person")
    monkeypatch.setattr(service, "get_provider", lambda *a: llm)
    imap_box.add(_answer(sent, "Voyez avec Sami, sami@hotel.example ou +216 71 000 000."))
    imap_box.add(_answer(sent, "STOP"))
    assert await _check(client, auth) == 2
    items = (await _get(client, auth, "/replies"))["items"]
    assert {r["category"] for r in items} == {None, "unsubscribe"}  # obeyed without the model
    await _work()
    [prompt] = llm.prompts
    assert "Voyez avec Sami" in prompt and "sami@" not in prompt and "71 000" not in prompt
    got = {
        (r["category"], r["category_source"])
        for r in (await _get(client, auth, "/replies"))["items"]
    }
    assert got == {("wrong_person", "ai"), ("unsubscribe", "rules")}

    llm.answer = LLMError("down")  # after the last try, the phrases decide
    imap_box.add(_answer(sent, "Nous sommes intéressés, appelez-moi"))
    await _check(client, auth)
    for _ in range(3):
        async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
            await s.execute(
                text(
                    "UPDATE jobs SET run_after = now()"
                    " WHERE kind = 'sort_reply' AND status = 'queued'"
                )
            )
        await _work()
    newest = (await _get(client, auth, "/replies"))["items"][0]
    assert (newest["category"], newest["category_source"]) == ("interested", "rules")


@pytest.mark.parametrize(
    ("said", "category"),
    [
        ("Oui, jeudi 10h me convient.", "interested"),
        ("Recontactez-moi en janvier svp.", "not_now"),
        ("Je transmets à notre gérant.", "wrong_person"),
        ("Bonjour, nous ne sommes pas intéressés.", "refused"),
        ("Merci de ne plus m'écrire", "unsubscribe"),
        ("Stop.", "unsubscribe"),
        ("Not interested, thanks", "refused"),
        ("نحن مهتمون، اتصل بنا", "interested"),
        ("لا شكرا", "refused"),
        ("الرجاء إلغاء الاشتراك", "unsubscribe"),
        ("Bien reçu", "other"),
    ],
)
def test_phrases(said, category):
    assert sorting.by_phrases("Re: Vos réservations", said) == category


def test_automatic_answers():
    raw = _mail(
        "a@b.tn", "Absence", "Je lis mes emails le 2 janvier", Auto_Submitted="auto-replied"
    )
    msg = parse.parse(raw)
    assert sorting.obvious(msg.subject, msg.text, automatic=msg.automatic) == "absent"
    assert sorting.obvious("Réponse automatique : x", "Bonjour", automatic=False) is None
    assert sorting.by_phrases("Réponse automatique : x", "Bonjour") == "absent"


# ------------------------------------------------------------------------------ parsing
OURS = "Bonjour, notre offre\n\nSe désinscrire : http://x/y"


@pytest.mark.parametrize(
    "quoted",
    [
        "Le mer. 23 déc. 2026 à 10:00, Jawaher <a@b.tn> a écrit :\n\n> Bonjour\n> Se désinscrire",
        "On Wed, Dec 23, 2026 at 10:00 AM Jawaher Grayaa\n<a@b.tn> wrote:\n\n> Se désinscrire",
        f"Le 23/12/2026 à 10:00, Jawaher a écrit\u00a0:\n{OURS}",
        f"-----Message d'origine-----\n{OURS}",
        f"De : Jawaher <a@b.tn>\nEnvoyé : mercredi 23 décembre 2026 10:00\nÀ : c@d.tn\n\n{OURS}",
        f"From: Jawaher\nSent: Wednesday\nTo: c@d.tn\nSubject: x\n\n{OURS}",
        f"________________________________\n{OURS}",
        "في الأربعاء، 23 ديسمبر 2026 تمت كتابة ما يلي بواسطة Jawaher <a@b.tn>:\n\n> Se désinscrire",
        "-- \nSami\nSe désinscrire",
    ],
)
def test_our_own_words_are_removed(quoted):
    assert parse.visible_text(f"Le devis\r\nsvp ?\r\n\r\n{quoted}") == "Le devis\nsvp ?"


def test_answer_below_the_quote_and_html():
    below = "Le 23 déc. 2026, X a écrit :\n> Bonjour\n> Se désinscrire\n\nOui, volontiers"
    assert parse.visible_text(below) == "Oui, volontiers"
    html = (
        "<style>p{}</style><div>Oui,<br>jeudi <b>10h</b></div><script>x</script>"
        '<div class="gmail_quote">Le 23 X a écrit :<blockquote>Se désinscrire</blockquote></div>'
    )
    m = email.message.EmailMessage()
    m["From"], m["Subject"] = "=?utf-8?q?Ren=C3=A9e?= <R@B.tn>", "=?utf-8?q?R=C3=A9?="
    m.set_content(html, subtype="html")
    m.add_attachment(b"x", maintype="application", subtype="pdf", filename="devis.pdf")
    got = parse.parse(m.as_bytes())
    assert got.text == "Oui,\njeudi 10h" and got.attachments == ["devis.pdf"]
    assert (got.from_name, got.from_email, got.subject) == ("Renée", "r@b.tn", "Ré")
    assert got.message_id.endswith("@no-message-id>")


def test_strange_messages_do_not_break_reading():
    for raw in (
        b"",
        b"\xff\xfe\x00",
        b"From: \xe9\xe8 <a@b.tn>\nSubject: =?bad?q?x?=\nDate: hier\n\nBonjour \x00 \xe9",
        b"Content-Type: text/plain; charset=nope\n\nBonjour",
        b"Content-Type: multipart/report; report-type=delivery-status; boundary=b\n\n--b\n",
        b"From: mailer-daemon@x\nContent-Type: multipart/mixed\n\nnothing",
    ):
        parse.head(raw)
        got = parse.parse(raw)
        assert "\x00" not in got.text + got.subject and got.received_at <= datetime.now(UTC)
    receipt = (
        b"From: a@b.tn\nContent-Type: multipart/report; boundary=b;"
        b" report-type=disposition-notification\n\n--b--"
    )
    assert parse.parse(receipt).ignore


# ---------------------------------------------------------------- the job and settings
async def test_reading_job_survives_errors(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, _, drafts = await _setup(client, monkeypatch, inbox, imap_box, "rep-job")
    tid = uuid.UUID(auth["tenant_id"])

    async def jobs():
        async with tenant_session(tid) as s:
            q = "SELECT status, run_after, attempts FROM jobs WHERE kind = 'read_replies'"
            return (await s.execute(text(q))).all()

    for _ in range(2):  # one job per mailbox, however many workers ask
        async with system_session() as s:
            await service.ensure_readers(s)
    sent = await _test_send(client, auth, inbox, drafts[0])
    imap_box.add(_answer(sent, "Volontiers"))
    await _work()
    assert (await _get(client, auth, "/replies"))["total"] == 1
    [(status, run_after, attempts)] = await jobs()
    assert (status, attempts) == ("queued", 0)
    assert timedelta(0) < run_after - datetime.now(UTC) <= timedelta(minutes=2)

    imap_box.password = "changed"
    with pytest.raises(queue.Defer) as e:
        await service.read_replies(tid)
    assert e.value.until - datetime.now(UTC) > timedelta(minutes=9)  # do not hammer the login
    assert (await _get(client, auth, "/replies"))["sync_error"] == "login_refused"
    r = await _post(client, auth, "/replies/check")
    assert r.status_code == 502 and r.json()["detail"]["code"] == "read_login_refused"

    monkeypatch.setattr(parse, "head", lambda raw: 1 / 0)
    imap_box.password = "secret"
    imap_box.add(_mail("a@b.tn", "x", "y"))
    with pytest.raises(queue.Defer):
        await service.read_replies(tid)
    assert (await _get(client, auth, "/replies"))["sync_error"] == "unexpected"

    await client.delete("/api/v1/settings/mailbox", headers=auth["headers"])
    assert await service.read_replies(tid) == {"stopped": True}


async def test_reading_settings_are_safe(client, monkeypatch, inbox, imap_box):  # noqa: F811
    auth, _, _ = await _ready(client, monkeypatch, inbox, "rep-settings")
    h, url = auth["headers"], "/api/v1/settings/mailbox"

    async def put(**kw):
        r = await client.put(url, json=_mailbox(inbox, **kw), headers=h)
        return r.status_code, r.json()

    page = await _get(client, auth, "/replies")
    assert page["reading"] is False
    here = {"imap_host": "127.0.0.1", "imap_port": imap_box.port}
    # the stored password is never sent to a new server
    code, out = await put(password=None, **here)
    assert code == 422 and out["detail"]["code"] == "password_required"
    imap_box.password = "another"
    code, out = await put(**here)  # sending works, so it is saved, and the page says why
    assert code == 200 and out["mailbox"]["sync_error"] == "login_refused"
    imap_box.password = "secret"
    code, out = await put(**here)
    assert code == 200 and out["mailbox"]["sync_error"] is None
    assert (await put(password=None, **here))[0] == 200
    assert (await put(password=None, imap_host=None))[0] == 200  # turned off

    monkeypatch.setattr(get_settings(), "smtp_allow_insecure", False)
    for host, port, code in (
        ("127.0.0.1", 143, "port_not_allowed"),
        ("127.0.0.1", 993, "host_not_allowed"),
    ):
        with pytest.raises(imap.ImapError) as e:
            imap.check_login(imap.Server(host, port, "a", "b"))
        assert e.value.code == code
