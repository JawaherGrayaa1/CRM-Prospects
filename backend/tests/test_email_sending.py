"""Sending through a real (local) SMTP server: what leaves, to whom, and above all what
must not leave."""

import base64
import email
import io
import re
import socket
import uuid
from datetime import UTC, datetime, timedelta
from email import policy

import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult
from PIL import Image
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import tenant_session
from app.models import Mailbox
from app.modules.drafting.profile import SenderProfile
from app.modules.sending import exclusions, html_signature, render, secrets, service, smtp
from app.modules.sending import logo as logos
from app.worker import Worker
from tests.conftest import login
from tests.test_email_drafts import (
    PROFILE,
    DraftLLM,
    _drafts,
    _drain_with,
    _review,
    _start,
    _validated_list,
)

ME = "moi@sender.example"


class Inbox:
    def __init__(self):
        self.received = []  # (recipients, parsed message)
        self.reply = "250 OK"

    async def handle_DATA(self, server, session, envelope):
        if self.reply.startswith("250"):
            msg = email.message_from_bytes(envelope.content, policy=policy.default)
            self.received.append((envelope.rcpt_tos, msg))
            self.raw = envelope.content
        return self.reply


@pytest.fixture
def inbox(monkeypatch):
    box = Inbox()
    server = Controller(
        box,
        hostname="127.0.0.1",
        port=0,
        auth_require_tls=False,
        authenticator=lambda srv, ses, env, mech, data: AuthResult(
            success=data.password == b"secret",
            handled=False,  # let the server send the 535 refusal itself
        ),
    )
    # Controller connects to its own port on start, so it cannot be 0.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        server.port = s.getsockname()[1]
    server.start()
    monkeypatch.setattr(get_settings(), "smtp_allow_insecure", True)
    box.port = server.port
    yield box
    server.stop()


def _live(monkeypatch, gap=0):
    s = get_settings()
    monkeypatch.setattr(s, "sending_mode", "live")
    monkeypatch.setattr(s, "public_url", "https://prospection.example.com")
    monkeypatch.setattr(s, "sending_gap_min_s", gap)
    monkeypatch.setattr(s, "sending_gap_max_s", gap)
    # any hour of any day, except in test_next_slot
    monkeypatch.setattr(service, "next_slot", lambda m, now, n, last: _slot(m, now, n))


def _slot(m, now, sent):
    return now if sent < m.daily_limit else now + timedelta(days=1)


def _png(w=800, h=300):
    out = io.BytesIO()
    Image.new("RGBA", (w, h), (239, 204, 11, 255)).save(out, "PNG")
    return out.getvalue()


def _mailbox(inbox, **kw):
    return {
        "email": "jawaher@sender.example",
        "from_name": "Jawaher Grayaa",
        "host": "127.0.0.1",
        "port": inbox.port,
        "security": "none",
        "username": "jawaher@sender.example",
        "password": "secret",
        "test_recipient": ME,
        **kw,
    }


async def _ready(client, monkeypatch, inbox, name, **mailbox):
    """Three drafts and a connected mailbox."""
    auth, list_id = await _validated_list(client, name)
    await _start(client, auth, list_id)
    await _drain_with(monkeypatch, DraftLLM())
    r = await client.put(
        "/api/v1/settings/mailbox", json=_mailbox(inbox, **mailbox), headers=auth["headers"]
    )
    assert r.status_code == 200, r.text
    return auth, list_id, (await _drafts(client, auth, list_id))["items"]


async def _post(client, auth, path, **body):
    return await client.post(f"/api/v1{path}", json=body, headers=auth["headers"])


async def _get(client, auth, path):
    return (await client.get(f"/api/v1{path}", headers=auth["headers"])).json()


async def _work():
    while await Worker("w").run_once():
        pass


async def _clear_jobs(auth):
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(text("UPDATE jobs SET status = 'cancelled' WHERE status = 'queued'"))


# ------------------------------------------------------------------- the main promise
async def test_default_mode_never_writes_to_companies(client, monkeypatch, inbox):
    assert get_settings().sending_mode == "test"  # what an installation gets by default
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, "send-test-mode")
    d = (await _review(client, auth, drafts[0])).json()
    assert d["status"] == "approved"

    r = await _post(client, auth, f"/drafts/{d['id']}/send", version=d["version"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "mode_not_live"
    r = await _post(client, auth, f"/lead-lists/{list_id}/send-approved")
    assert r.status_code == 409

    # Queued while live, then switched back: the worker refuses, nothing leaves.
    with monkeypatch.context() as m:
        _live(m)
        r = await _post(client, auth, f"/drafts/{d['id']}/send", version=d["version"])
        assert r.status_code == 202, r.text
    await _work()
    got = await _get(client, auth, f"/drafts/{d['id']}")
    assert got["status"] == "approved" and got["error"] == "mode_not_live"

    # The last check, right before SMTP, holds even if every other one were bypassed.
    send = service.EmailSend(kind="real", to_email="x@y.tn", from_email="a@b.tn")
    with pytest.raises(service.NotSendable):
        await service._deliver(None, {"To": "x@y.tn"}, send)
    assert inbox.received == []


async def test_test_email_goes_to_the_test_address_with_logo(client, monkeypatch, inbox):
    auth, _, drafts = await _ready(client, monkeypatch, inbox, "send-test")
    h = auth["headers"]
    r = await client.put("/api/v1/settings/logo", content=_png(), headers=h)
    assert r.status_code == 200 and (r.json()["width"], r.json()["height"]) == (165, 62)
    profile = PROFILE | {"website": "www.wind-erp.com", "signature": "Jawaher\nTel: +216 1"}
    await client.put("/api/v1/settings/messaging", json=profile, headers=h)

    d = drafts[0]
    r = await _post(client, auth, f"/drafts/{d['id']}/test-send", version=d["version"])
    assert r.status_code == 200 and r.json()["to_email"] == ME, r.text
    [(rcpt, msg)] = inbox.received
    assert rcpt == [ME] and msg["To"] == ME
    assert d["to_email"] not in msg.as_string()
    assert msg["From"] == "Jawaher Grayaa <jawaher@sender.example>"
    assert msg["Subject"] == f"[Test – {d['company_name']}] {d['subject']}"
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    # readable by mail apps as is: not folded, not encoded
    assert re.search(rb"\r\nList-Unsubscribe: <http://\S+/unsubscribe/[\w-]{64}>\r\n", inbox.raw)

    html = msg.get_body(("html",)).get_content()
    plain = msg.get_body(("plain",)).get_content()
    [image] = [p for p in msg.walk() if p.get_content_type() == "image/png"]
    assert f'src="cid:{image["Content-ID"][1:-1]}"' in html and "data:" not in html
    assert 'href="https://www.wind-erp.com"' in html
    for part in (html, plain):
        assert PROFILE["postal_address"] in part and "/api/v1/unsubscribe/" in part
        assert "Jawaher" in part

    # The draft is untouched, and the unsubscribe link of a test excludes nobody.
    assert (await _get(client, auth, f"/drafts/{d['id']}"))["status"] == "draft"
    path = re.search(r"/api/v1/unsubscribe/[\w-]+", plain).group(0)
    assert (await client.post(path)).status_code == 200
    assert await _get(client, auth, "/settings/exclusions") == []

    html = (await _get(client, auth, f"/drafts/{d['id']}/preview"))["html"]
    assert "data:image/png;base64," in html and "Jawaher" in html


async def test_test_address_cannot_be_a_prospect(client, monkeypatch, inbox):
    auth, _, drafts = await _ready(client, monkeypatch, inbox, "send-sneaky")
    for address in (drafts[0]["to_email"].upper(), "autre@marhaba.example.tn"):
        body = _mailbox(inbox, test_recipient=address)
        r = await client.put("/api/v1/settings/mailbox", json=body, headers=auth["headers"])
        assert r.status_code == 422, address
    # it became a prospect after being saved
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(text("UPDATE mailboxes SET test_recipient = 'monastir.beach@gmail.com'"))
    d = drafts[0]
    r = await _post(client, auth, f"/drafts/{d['id']}/test-send", version=d["version"])
    assert r.json()["detail"]["code"] == "test_recipient_is_prospect"
    assert inbox.received == []


async def test_mail_provider_is_not_a_prospect_domain(client, monkeypatch, inbox):
    """A place listed with "http://gmail.com" as its website blocked every Gmail address."""
    auth, _, drafts = await _ready(client, monkeypatch, inbox, "send-gmail")
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        ids = (await s.execute(text("SELECT id FROM companies ORDER BY name"))).scalars().all()
        for cid, domain in zip(ids, ("gmail.com", "sender.example"), strict=False):
            q = text("UPDATE companies SET domain = :d WHERE id = :i")
            await s.execute(q, {"d": domain, "i": cid})

    async def save(address):
        body = _mailbox(inbox, test_recipient=address)
        r = await client.put("/api/v1/settings/mailbox", json=body, headers=auth["headers"])
        return r.status_code

    assert await save("monastir.beach@gmail.com") == 422  # a prospect's own address: still no
    assert await save("collegue@sender.example") == 200  # same domain as the sending mailbox
    assert await save("moi.test@gmail.com") == 200
    d = drafts[0]
    r = await _post(client, auth, f"/drafts/{d['id']}/test-send", version=d["version"])
    assert r.status_code == 200, r.text
    assert [rcpt for rcpt, _ in inbox.received] == [["moi.test@gmail.com"]]


# ----------------------------------------------------------------------- live sending
async def test_live_send_unsubscribe_and_no_second_email(client, monkeypatch, inbox):
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, "send-live")
    _live(monkeypatch)
    d = drafts[0]
    r = await _post(client, auth, f"/drafts/{d['id']}/send", version=d["version"])
    assert r.json()["detail"]["code"] == "not_approved"
    for x in drafts:
        await _review(client, auth, x)
    # one address is excluded after approval
    out = drafts[1]["to_email"]
    assert (await _post(client, auth, "/settings/exclusions", value=out)).status_code == 200
    r = await _post(client, auth, f"/lead-lists/{list_id}/send-approved")
    assert r.json() == {"queued": 2, "refused": 1}

    # while it waits it cannot be edited or queued twice
    queued = next(x for x in (await _drafts(client, auth, list_id))["items"] if x["id"] == d["id"])
    assert queued["status"] == "sending"
    for path in ("review", "send", "regenerate"):
        r = await _post(
            client, auth, f"/drafts/{d['id']}/{path}", version=d["version"], decision="rejected"
        )
        assert r.status_code == 409, path

    await _work()
    assert sorted(r[0] for r, _ in inbox.received) == sorted(
        x["to_email"] for x in drafts if x["to_email"] != out
    )
    assert (await _get(client, auth, f"/drafts/{d['id']}"))["status"] == "sent"
    assert (await _get(client, auth, "/settings/sending"))["sent_today"] == 2
    msg = next(m for r, m in inbox.received if r == [d["to_email"]])
    url = msg["List-Unsubscribe"][1:-1]
    assert url.startswith("https://prospection.example.com/api/v1/unsubscribe/")
    path = url.removeprefix("https://prospection.example.com")

    # opening the link only asks; confirming excludes for good
    before = await _get(client, auth, "/settings/exclusions")
    page = await client.get(path)
    assert page.status_code == 200 and d["to_email"] in page.text
    assert await _get(client, auth, "/settings/exclusions") == before
    await client.post(path, data={"List-Unsubscribe": "One-Click"})
    rows = {e["value"]: e for e in await _get(client, auth, "/settings/exclusions")}
    assert rows[d["to_email"]]["reason"] == "unsubscribed"
    r = await client.delete(
        f"/api/v1/settings/exclusions/{rows[d['to_email']]['id']}", headers=auth["headers"]
    )
    assert r.status_code == 404
    for bad in (path[:-3] + "abc", "/api/v1/unsubscribe/x"):
        assert (await client.post(bad)).status_code == 404

    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        q = "SELECT count(*) FROM usage_events WHERE action = 'email_sent'"
        assert (await s.execute(text(q))).scalar_one() == 2


async def test_pause_limit_and_cancel(client, monkeypatch, inbox):
    auth, list_id, drafts = await _ready(client, monkeypatch, inbox, "send-limit", daily_limit=1)
    _live(monkeypatch)
    for x in drafts:
        await _review(client, auth, x)
    await _post(client, auth, "/settings/sending/pause", paused=True)
    await _post(client, auth, f"/lead-lists/{list_id}/send-approved")
    await _work()
    assert inbox.received == []

    await _post(client, auth, "/settings/sending/pause", paused=False)
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        waiting = (await s.execute(text("SELECT attempts FROM jobs WHERE kind='send_email'"))).all()
        assert {a for (a,) in waiting} == {0}  # waiting does not use up attempts
        await s.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
    await _work()
    assert len(inbox.received) == 1  # the daily limit

    left = [x for x in (await _drafts(client, auth, list_id))["items"] if x["status"] == "sending"]
    assert len(left) == 2
    r = await _post(client, auth, f"/drafts/{left[0]['id']}/cancel-send")
    assert r.json()["status"] == "approved"
    # it can be queued again after a cancellation
    r = await _post(client, auth, f"/drafts/{left[0]['id']}/send", version=left[0]["version"])
    assert r.status_code == 202
    await _clear_jobs(auth)


async def test_failures_retry_but_never_send_twice(client, monkeypatch, inbox):
    auth, _, drafts = await _ready(client, monkeypatch, inbox, "send-fail")
    _live(monkeypatch)
    tid = uuid.UUID(auth["tenant_id"])
    for x in drafts:
        await _review(client, auth, x)

    async def send(d):
        r = await _post(client, auth, f"/drafts/{d['id']}/send", version=d["version"])
        assert r.status_code == 202, r.text
        await _work()
        return await _get(client, auth, f"/drafts/{d['id']}")

    inbox.reply = "550 5.7.1 refused"  # permanent: back to approved with the reason
    got = await send(drafts[0])
    assert got["status"] == "approved" and got["error"].startswith("message_refused: 550")

    inbox.reply = "451 try later"  # temporary: waits for a retry, then succeeds
    assert (await send(drafts[1]))["status"] == "sending"
    inbox.reply = "250 OK"
    async with tenant_session(tid) as s:
        await s.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
    await _work()
    assert (await _get(client, auth, f"/drafts/{drafts[1]['id']}"))["status"] == "sent"

    async def dropped(*a):
        raise smtp.DeliveryUnknown("connection lost")

    monkeypatch.setattr(smtp, "send", dropped)
    got = await send(drafts[2])
    assert got["status"] == "sent" and got["error"] == "delivery_unknown"
    assert len(inbox.received) == 1

    # a worker killed between "sending" and the answer: the job runs again, the email does not
    async with tenant_session(tid) as s:
        await s.execute(text("UPDATE email_sends SET status = 'sending' WHERE status = 'sent'"))
        sid = (
            await s.execute(text("SELECT id FROM email_sends WHERE status = 'sending'"))
        ).scalar_one()
    assert await service.send_queued(tid, sid) == {"unknown": True}
    assert len(inbox.received) == 1


# --------------------------------------------------------------------------- settings
async def test_mailbox_settings_are_safe(client, monkeypatch, inbox):
    auth, _, _ = await _ready(client, monkeypatch, inbox, "send-mailbox")
    h, url = auth["headers"], "/api/v1/settings/mailbox"
    assert "secret" not in (await client.get("/api/v1/settings/sending", headers=h)).text
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        stored = (await s.execute(text("SELECT password_enc FROM mailboxes"))).scalar_one()
    assert "secret" not in stored and secrets.decrypt(stored) == "secret"

    async def put(**kw):
        r = await client.put(url, json=_mailbox(inbox, **kw), headers=h)
        return r.status_code, (r.json().get("detail") or {})

    assert (await put(password=None, daily_limit=20))[0] == 200
    # the UI explains this rule by its type
    code, detail = await put(hour_start=18, hour_end=8)
    assert code == 422 and detail[0]["type"] == "hours_order"
    # the stored password is never sent to a new server
    code, detail = await put(password=None, host="evil.example")
    assert code == 422 and detail["code"] == "password_required"
    code, detail = await put(password="wrong")
    assert code == 422 and detail["code"] == "login_refused"
    monkeypatch.setattr(get_settings(), "smtp_allow_insecure", False)
    assert (await put())[1]["code"] == "port_not_allowed"
    assert (await put(port=587, security="starttls"))[1]["code"] == "host_not_allowed"

    sdr = await login(client, "send-mailbox", roles=("sdr",))
    r = await client.put(url, json=_mailbox(inbox), headers=sdr["headers"])
    assert r.status_code == 403
    other = await login(client, "send-other")
    got = await _get(client, other, "/settings/sending")
    assert got["mailbox"] is None and got["mode"] == "test"
    assert (await _get(client, other, "/settings/logo"))["data_url"] is None


async def test_live_needs_a_public_https_address(monkeypatch):
    monkeypatch.setattr(get_settings(), "sending_mode", "live")
    for url, ok in {
        "http://localhost:8080": False,
        "https://localhost": False,
        "https://192.168.1.5": False,
        "http://crm.example.com": False,
        "https://crm.example.com": True,
    }.items():
        monkeypatch.setattr(get_settings(), "public_url", url)
        assert ("public_url" not in service.live_blockers(None)) is ok, url


def test_next_slot(monkeypatch):
    m = Mailbox(timezone="Africa/Tunis", hour_start=8, hour_end=18, daily_limit=40)

    def slot(day, hour, sent=0, last=None):
        now = datetime(2026, 12, day, hour, 30, tzinfo=UTC)  # Tunis is UTC+1
        return now, service.next_slot(m, now, sent, last)

    now, got = slot(23, 10)  # a Wednesday
    assert got == now
    assert slot(23, 5)[1].isoformat().startswith("2026-12-23T07:")  # before opening
    assert slot(23, 17)[1].isoformat().startswith("2026-12-24T07:")  # after closing
    assert slot(23, 10, sent=40)[1].isoformat().startswith("2026-12-24T07:")  # limit
    assert slot(25, 17)[1].isoformat().startswith("2026-12-28T07:")  # Friday evening
    now, got = slot(23, 10, last=datetime(2026, 12, 23, 10, 29, 50, tzinfo=UTC))
    assert timedelta(seconds=50) <= got - now <= timedelta(seconds=230)


def test_exclusions_cover_subdomains():
    excluded = {"hotel.tn", "a@b.tn"}
    assert exclusions.matches(excluded, "X@Mail.Hotel.tn")
    assert exclusions.matches(excluded, "A@b.tn")
    assert not exclusions.matches(excluded, "c@b.tn")
    assert not exclusions.matches(excluded, "x@otherhotel.tn")


def test_logo_is_reencoded_and_bad_files_refused():
    jpeg = io.BytesIO()
    Image.new("RGB", (100, 40), "red").save(jpeg, "JPEG")
    out = logos.process(jpeg.getvalue())
    assert out.png.startswith(b"\x89PNG") and (out.width, out.height) == (100, 40)
    for bad in (b"<svg onload=alert(1)>", b"", _png()[:60], b"x" * 2_000_001):
        with pytest.raises(logos.LogoError):
            logos.process(bad)


def test_signature_text_is_never_html():
    profile = SenderProfile(
        company_name='"><script>',
        signature="<script>alert(1)</script>\nsite: www.a.tn, mail: a@b.tn",
        website="a.tn",
    )
    html = render.signature_html(profile, logos.process(_png()), "cid:x", False)
    assert "<script" not in html
    assert 'href="https://www.a.tn"' in html and 'href="mailto:a@b.tn"' in html
    for bad in ('javascript:alert("x")', 'https://a.tn/" onclick="x'):
        with pytest.raises(ValueError):
            SenderProfile(website=bad)


# ------------------------------------------------------------- signature as an HTML file
def _thunderbird(img=""):
    """Laid out like a signature saved from Thunderbird."""
    logo = base64.b64encode(_png(389, 131)).decode()
    return f"""<!DOCTYPE html><html><head><title>secret title</title></head><body><p><br></p>
    <div class="moz-signature">-- <br><table style="color: rgb(51, 51, 51); position: fixed"
    width="797"><tbody><tr><td style="padding-right: 15px"><a href="http://www.wind-erp.com">
    <img src="data:image/png;filename=l.png;base64,{logo}" width="165" height="56"></a>
    <img style="display:block">{img}</td><td style="border-left: 1px solid #ddd">
    <div style="font-weight: bold">Jawaher G\u00e9</div><div>Tel: +216 1</div>
    <div><a href="mailto:emailhere">Email:&nbsp;j@wind.tn</a></div></td></tr></tbody></table>
    </div></body></html>""".encode()


def test_html_signature_is_kept_and_tidied():
    out = html_signature.process(_thunderbird())
    assert len(out.images) == 1 and out.warnings == []
    assert out.html.count("<img") == 1 and 'src="cid:sig0"' in out.html
    assert 'width="165"' in out.html and "border-left:1px solid #ddd" in out.html.replace(": ", ":")
    assert 'href="mailto:j@wind.tn"' in out.html  # the dummy address is repaired
    assert "position" not in out.html and "secret" not in out.html and "--" not in out.html
    assert out.plain == "Jawaher G\u00e9\nTel: +216 1\nEmail: j@wind.tn"
    cp1252 = "<p>Soci\u00e9t\u00e9</p>".encode("cp1252")
    assert html_signature.process(cp1252).plain == "Soci\u00e9t\u00e9"


@pytest.mark.parametrize(
    "evil",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "<svg onload=alert(1)><a href='javascript:alert(1)'>x</a></svg>",
        "<a href='java&#10;script:alert(1)'>x</a>",
        "<a href='data:text/html,<script>alert(1)</script>'>x</a>",
        "<iframe src='https://evil.example'></iframe><form action='//evil.example'><input></form>",
        "<style>*{display:none}</style><link rel=stylesheet href='//evil.example'>",
        "<div style='background-color:u\\72l(//evil.example)'>x</div>",
        "<div style='background:url(//evil.example)'>x</div>",
        "<div style='margin-bottom:-900px;position:absolute'>x</div>",
        "<img alt='><script>alert(1)</script>'>",
        "<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>",
        "</div></body><meta http-equiv=refresh content='0;url=//evil.example'>",
        "<img src='data:image/svg+xml,<svg onload=alert(1)>'>",
    ],
)
def test_html_signature_drops_anything_active(evil):
    html = html_signature.process(f"<p>Moi</p>{evil}".encode()).html.lower()
    tags = " ".join(re.findall(r"<[^>]*>", html))
    for bad in (
        "script", "onerror", "onload", "javascript", "evil", "url(", "-900", "position",
        "<style", "<svg", "<form", "<meta", "data:",
    ):  # fmt: skip
        assert bad not in tags, html
    assert html.count("<div") == html.count("</div>")
    assert "moi" in html


def test_html_signature_images_and_bad_files():
    def warnings(src):
        return html_signature.process(f'<p>Moi</p><img src="{src}">'.encode()).warnings

    assert warnings("signature_files/image001.png") == ["image_missing"]
    assert warnings("file:///C:/logo.png") == ["image_missing"]
    assert warnings("https://a.tn/logo.png") == ["image_remote"]
    assert warnings("data:image/png;base64,AAAA") == ["image_unreadable"]
    for data, code in {
        b"just text": "not_html",
        _png(): "not_html",
        b"<p> <br></p>": "empty",
        b"<p>" + b"mot " * 400 + b"</p>": "too_long",
    }.items():
        with pytest.raises(html_signature.SignatureError, match=code):
            html_signature.process(data)


async def test_html_signature_replaces_logo_and_text(client, monkeypatch, inbox):
    auth, _, drafts = await _ready(client, monkeypatch, inbox, "send-html-signature")
    h, url = auth["headers"], "/api/v1/settings/signature-file"
    await client.put("/api/v1/settings/logo", content=_png(), headers=h)
    r = await client.put(url, content=_thunderbird(), headers=h)
    assert r.status_code == 200 and r.json() == {"active": True, "warnings": []}, r.text

    # the typed signature is no longer required, but is kept
    profile = await _get(client, auth, "/settings/messaging")
    assert profile["signature"] == PROFILE["signature"]
    r = await client.put("/api/v1/settings/messaging", json=PROFILE | {"signature": ""}, headers=h)
    assert r.json()["missing_fields"] == [] and "wind.tn" in r.json()["html_signature_text"]

    d = drafts[0]
    r = await _post(client, auth, f"/drafts/{d['id']}/test-send", version=d["version"])
    assert r.status_code == 200, r.text
    [(rcpt, msg)] = inbox.received
    html = msg.get_body(("html",)).get_content()
    plain = msg.get_body(("plain",)).get_content()
    [image] = [p for p in msg.walk() if p.get_content_type() == "image/png"]
    assert rcpt == [ME] and html.count(f'src="cid:{image["Content-ID"][1:-1]}"') == 1
    assert "Tel: +216 1" in html and "Tel: +216 1" in plain
    assert "Amine" not in html + plain and "cid:sig0" not in html
    assert html.index("Tel:") < html.index("Se d\u00e9sinscrire")  # the legal footer stays
    assert "data:image/png" in (await _get(client, auth, f"/drafts/{d['id']}/preview"))["html"]

    sdr = await login(client, "send-html-signature", roles=("sdr",))
    r = await client.put(url, content=b"<p>x</p>", headers=sdr["headers"])
    assert r.status_code == 403
    other = await login(client, "send-other")
    assert (await _get(client, other, "/settings/signature-file"))["active"] is False
    assert (await client.put(url, content=b"\x00\x01", headers=h)).status_code == 422

    await client.delete(url, headers=h)  # a client cannot fake a file it did not upload
    body = PROFILE | {"signature": "", "html_signature_text": "x"}
    r = await client.put("/api/v1/settings/messaging", json=body, headers=h)
    assert r.json()["missing_fields"] == ["signature"]
