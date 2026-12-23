"""Mailbox, logo, exclusion list, test and real sending, unsubscribe page
(EF-02 to 05, EF-50, EF-58, §9.2)."""

import asyncio
from datetime import UTC, datetime
from html import escape
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, select

from app.api.deps import TenantDB
from app.api.routes_drafts import get_draft_row, one_out, require_current
from app.api.schemas import (
    DraftOut,
    DraftVersion,
    ExclusionIn,
    ExclusionOut,
    HtmlOut,
    LogoOut,
    MailboxIn,
    MailboxOut,
    PauseIn,
    SendBatchOut,
    SendingOut,
    SignatureFileOut,
    TestSendOut,
)
from app.core.config import get_settings
from app.core.db import tenant_session
from app.core.security import CurrentPrincipal, Manager, Writer
from app.models import (
    AuditLog,
    EmailDraft,
    EmailExclusion,
    EmailSend,
    HtmlSignatureRow,
    Lead,
    Mailbox,
    SenderLogo,
)
from app.modules.campaigns import service as campaigns
from app.modules.drafting import guardrails
from app.modules.drafting.profile import SenderProfile, load_profile
from app.modules.drafting.review import draft_issues, emails_by_company
from app.modules.replies import imap
from app.modules.replies import service as replies
from app.modules.sending import exclusions, html_signature, render, secrets, service, smtp
from app.modules.sending import logo as logos

router = APIRouter(tags=["email-sending"])


def _conflict(code: str, detail: str = "") -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, {"code": code, "detail": detail})


async def _file(request: Request, max_bytes: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > max_bytes:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, {"code": "too_large"})
    return bytes(data)


# ---------------------------------------------------------------------------- logo
def _logo_out(logo: logos.Logo | None) -> LogoOut:
    if logo is None:
        return LogoOut()
    return LogoOut(data_url=render.data_uri(logo.png), width=logo.width, height=logo.height)


@router.get("/settings/logo", response_model=LogoOut)
async def get_logo(db: TenantDB, _: CurrentPrincipal):
    return _logo_out(await service.load_logo(db))


@router.put("/settings/logo", response_model=LogoOut)
async def put_logo(request: Request, db: TenantDB, p: Manager):
    """The raw image file as the request body."""
    data = await _file(request, logos.MAX_UPLOAD_BYTES)
    try:
        logo = logos.process(data)
    except logos.LogoError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": str(e)}) from e
    await db.execute(delete(SenderLogo))
    db.add(SenderLogo(png=logo.png, width=logo.width, height=logo.height))
    db.add(AuditLog(actor=p.user_id, action="logo.updated", entity="tenant"))
    return _logo_out(logo)


@router.delete("/settings/logo", status_code=status.HTTP_204_NO_CONTENT)
async def delete_logo(db: TenantDB, p: Manager):
    await db.execute(delete(SenderLogo))
    db.add(AuditLog(actor=p.user_id, action="logo.deleted", entity="tenant"))


# ------------------------------------------------------- signature as an HTML file
@router.get("/settings/signature-file", response_model=SignatureFileOut)
async def get_signature_file(db: TenantDB, _: CurrentPrincipal):
    found = await service.load_html_signature(db)
    return SignatureFileOut(active=found is not None, warnings=found.warnings if found else [])


@router.put("/settings/signature-file", response_model=SignatureFileOut)
async def put_signature_file(request: Request, db: TenantDB, p: Manager):
    """The raw HTML file as the request body. Cleaned first: only the result is stored. It
    replaces the logo and typed signature, which are kept for when the file is removed."""
    data = await _file(request, html_signature.MAX_UPLOAD_BYTES)
    try:
        # Off the event loop: parsing and redrawing pictures can take a moment.
        found = await asyncio.to_thread(html_signature.process, data)
    except html_signature.SignatureError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": str(e)}) from e
    await db.execute(delete(HtmlSignatureRow))
    db.add(
        HtmlSignatureRow(
            html=found.html, plain=found.plain, images=found.images, warnings=found.warnings
        )
    )
    db.add(AuditLog(actor=p.user_id, action="signature_file.updated", entity="tenant"))
    return SignatureFileOut(active=True, warnings=found.warnings)


@router.delete("/settings/signature-file", status_code=status.HTTP_204_NO_CONTENT)
async def delete_signature_file(db: TenantDB, p: Manager):
    await db.execute(delete(HtmlSignatureRow))
    db.add(AuditLog(actor=p.user_id, action="signature_file.deleted", entity="tenant"))


@router.post("/settings/messaging/preview", response_model=HtmlOut)
async def preview_signature(body: SenderProfile, db: TenantDB, _: CurrentPrincipal):
    """The signature as it will look, for a profile that is not saved yet."""
    html, _images = await service.signature(db, body, rtl=body.default_language == "ar")
    return HtmlOut(html=html)


# ------------------------------------------------------------------------- mailbox
async def _sending_out(db) -> SendingOut:
    m = await service.load_mailbox(db)
    return SendingOut(
        mode=get_settings().sending_mode,
        live_blockers=service.live_blockers(m),
        mailbox=MailboxOut.model_validate(m) if m else None,
        sent_today=await service.sent_today(db, m) if m else 0,
    )


@router.get("/settings/sending", response_model=SendingOut)
async def get_sending(db: TenantDB, _: CurrentPrincipal):
    return await _sending_out(db)


async def _reading_error(m: Mailbox) -> str | None:
    server = replies.server_of(m)
    if server is None:
        return None
    try:
        await asyncio.to_thread(imap.check_login, server)
    except imap.ImapError as e:
        return e.code
    return None


@router.put("/settings/mailbox", response_model=SendingOut)
async def put_mailbox(body: MailboxIn, db: TenantDB, p: Manager):
    """Saved only if the server accepts the login. The password is never returned, and must
    be typed again when the server or user changes, so it cannot be sent to another server."""
    if body.test_recipient and await service.is_prospect_address(
        db, body.test_recipient, body.email
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": "test_recipient_is_prospect"}
        )
    m = await service.load_mailbox(db, lock=True)
    connection = body.model_dump(include={"host", "port", "security", "username"})
    reading = body.model_dump(include={"imap_host", "imap_port", "username", "email"})
    other_inbox = m is None or any(getattr(m, k) != v for k, v in reading.items())
    # Turning reading off sends the password nowhere new.
    new_reader = m is None or (
        body.imap_host is not None
        and (body.imap_host, body.imap_port) != (m.imap_host, m.imap_port)
    )
    changed = new_reader or any(getattr(m, k) != v for k, v in connection.items())
    if changed and not body.password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": "password_required"})
    if body.password:
        try:
            await smtp.check_login(smtp.Server(**connection, password=body.password))
        except smtp.SmtpError as e:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": e.code, "detail": e.detail}
            ) from e
    if m is None:
        m = Mailbox(tenant_id=p.tenant_id)
        db.add(m)
    for k, v in body.model_dump(exclude={"password"}).items():
        setattr(m, k, v)
    if body.password:
        m.password_enc = secrets.encrypt(body.password)
        m.verified_at = datetime.now(UTC)
    if other_inbox:
        m.sync_uid = m.sync_uidvalidity = m.synced_at = m.sync_error = None
    if body.password or other_inbox:
        # Emails can leave even when replies cannot be read, so this never blocks saving.
        m.sync_error = await _reading_error(m)
        await replies.read_soon(db)
    db.add(AuditLog(actor=p.user_id, action="mailbox.updated", entity="tenant"))
    await db.flush()
    return await _sending_out(db)


@router.delete("/settings/mailbox", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mailbox(db: TenantDB, p: Manager):
    await db.execute(delete(Mailbox))
    db.add(AuditLog(actor=p.user_id, action="mailbox.deleted", entity="tenant"))


@router.post("/settings/sending/pause", response_model=SendingOut)
async def pause(body: PauseIn, db: TenantDB, p: Writer):
    """Emergency stop: nothing more leaves for companies until someone resumes (EF-58)."""
    m = await service.load_mailbox(db, lock=True)
    if m is None:
        raise _conflict("no_mailbox")
    m.paused, m.paused_reason = body.paused, None
    action = "sending.paused" if body.paused else "sending.resumed"
    db.add(AuditLog(actor=p.user_id, action=action, entity="tenant"))
    await db.flush()
    return await _sending_out(db)


# ---------------------------------------------------------------------- exclusions
@router.get("/settings/exclusions", response_model=list[ExclusionOut])
async def list_exclusions(db: TenantDB, _: CurrentPrincipal):
    q = select(EmailExclusion).order_by(EmailExclusion.created_at.desc())
    return (await db.execute(q)).scalars().all()


@router.post("/settings/exclusions", response_model=list[ExclusionOut])
async def add_exclusion(body: ExclusionIn, db: TenantDB, p: Writer):
    await exclusions.add(db, body.value, "manual", p.user_id)
    db.add(
        AuditLog(
            actor=p.user_id, action="exclusion.added", entity="tenant", data={"value": body.value}
        )
    )
    return await list_exclusions(db, p)


@router.delete("/settings/exclusions/{exclusion_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_exclusion(exclusion_id: UUID, db: TenantDB, p: Manager):
    """Someone who unsubscribed stays excluded."""
    res = await db.execute(
        delete(EmailExclusion)
        .where(EmailExclusion.id == exclusion_id, EmailExclusion.reason == "manual")
        .returning(EmailExclusion.value)
    )
    value = res.scalar_one_or_none()
    if value is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such manual exclusion")
    db.add(
        AuditLog(
            actor=p.user_id, action="exclusion.removed", entity="tenant", data={"value": value}
        )
    )


# ------------------------------------------------------------------ preview and test
@router.get("/drafts/{draft_id}/preview", response_model=HtmlOut)
async def preview_draft(draft_id: UUID, db: TenantDB, _: CurrentPrincipal):
    draft, _lead, _company = await get_draft_row(db, draft_id)
    return HtmlOut(html=(await service.preview(db, draft)).html)


@router.post("/drafts/{draft_id}/test-send", response_model=TestSendOut)
async def test_send(draft_id: UUID, body: DraftVersion, db: TenantDB, p: Writer):
    """Sends this email to the test address, never to the company. Does not change the draft."""
    draft, _lead, company = await get_draft_row(db, draft_id)
    require_current(draft, body.version)
    try:
        send = await service.send_test(db, draft, company, p.user_id)
    except service.NotSendable as e:
        raise _conflict(e.code, e.detail) from e
    except smtp.SmtpError as e:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, {"code": e.code, "detail": e.detail}
        ) from e
    except smtp.DeliveryUnknown as e:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, {"code": "delivery_unknown", "detail": str(e)}
        ) from e
    return TestSendOut(to_email=send.to_email, subject=send.subject)


# --------------------------------------------------------------------- real sending
async def _require_live(db) -> None:
    blockers = service.live_blockers(await service.load_mailbox(db))
    if hard := [b for b in blockers if b != "paused"]:
        raise _conflict(hard[0])


@router.post(
    "/drafts/{draft_id}/send", response_model=DraftOut, status_code=status.HTTP_202_ACCEPTED
)
async def send_draft(draft_id: UUID, body: DraftVersion, db: TenantDB, p: Writer):
    """Queues one approved email for its company."""
    await _require_live(db)
    draft, lead, company = await get_draft_row(db, draft_id, lock=True)
    require_current(draft, body.version)
    if draft.status != "approved":
        raise _conflict("not_approved")
    if code := await _not_ready(db, [(draft, lead)]):
        raise _conflict(code[draft.id])
    await service.queue_send(db, draft, p.user_id)
    return await one_out(db, draft, lead, company)


async def _not_ready(db, rows) -> dict[UUID, str]:
    """Why each approved draft cannot be queued; drafts that can are left out."""
    profile, excluded = await load_profile(db), await exclusions.load(db)
    company_ids = [d.company_id for d, _ in rows]
    emails = await emails_by_company(db, company_ids)
    active = ("queued", "sending", "sent", "unknown")
    q = select(EmailSend.company_id).where(
        EmailSend.kind == "real",
        EmailSend.status.in_(active),
        EmailSend.company_id.in_(company_ids),
    )
    contacted = set((await db.execute(q)).scalars())
    out = {}
    for draft, lead in rows:
        issues = guardrails.blocking(
            draft_issues(draft, profile, emails[draft.company_id], excluded)
        )
        if lead.status != "validated":
            out[draft.id] = "lead_not_validated"
        elif draft.company_id in contacted:
            out[draft.id] = "already_contacted"
        elif issues:
            out[draft.id] = issues[0].code
    return out


@router.post(
    "/lead-lists/{list_id}/send-approved",
    response_model=SendBatchOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_approved(list_id: UUID, db: TenantDB, p: Writer):
    """Queues every approved email of the list. They leave one by one, within the limits."""
    await _require_live(db)
    q = (
        select(EmailDraft, Lead)
        .join(Lead, Lead.id == EmailDraft.lead_id)
        .where(EmailDraft.list_id == list_id, EmailDraft.status == "approved")
        .order_by(Lead.rank)
        .with_for_update(of=EmailDraft)
    )
    rows = [tuple(r) for r in (await db.execute(q)).all()]
    refused = await _not_ready(db, rows)
    for draft, _lead in rows:
        if draft.id not in refused:
            await service.queue_send(db, draft, p.user_id)
    return SendBatchOut(queued=len(rows) - len(refused), refused=len(refused))


@router.post("/drafts/{draft_id}/cancel-send", response_model=DraftOut)
async def cancel_send(draft_id: UUID, db: TenantDB, p: Writer):
    draft, lead, company = await get_draft_row(db, draft_id, lock=True)
    if draft.status != "sending" or not await service.cancel_send(db, draft, p.user_id):
        raise _conflict("too_late")
    await db.flush()
    return await one_out(db, draft, lead, company)


# --------------------------------------------------------------- unsubscribe (public)
_PAGE = {
    "fr": (
        "Se désinscrire",
        "Ne plus recevoir d'emails de {company} à l'adresse {email} ?",
        "Confirmer la désinscription",
        "C'est fait. {email} ne recevra plus d'emails de {company}.",
        "Ceci est un email de test : le lien fonctionne, et aucune entreprise n'est désinscrite.",
    ),
    "en": (
        "Unsubscribe",
        "Stop receiving emails from {company} at {email}?",
        "Confirm",
        "Done. {email} will not receive any more emails from {company}.",
        "This is a test email: the link works, and no company was unsubscribed.",
    ),
    "ar": (
        "إلغاء الاشتراك",
        "هل تريد التوقف عن تلقي رسائل {company} على العنوان {email}؟",
        "تأكيد",
        "تم. لن يتلقى {email} رسائل أخرى من {company}.",
        "هذه رسالة تجريبية: الرابط يعمل ولم يتم إلغاء اشتراك أي شركة.",
    ),
}


def _page(language: str, title: str, content: str, code: int = 200) -> HTMLResponse:
    html = (
        f'<!DOCTYPE html><html lang="{language}" dir="{"rtl" if language == "ar" else "ltr"}">'
        '<head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f'<meta name="robots" content="noindex"><title>{escape(title)}</title><style>'
        "body{font:16px/1.6 Arial,sans-serif;color:#0f172a;max-width:32rem;margin:15vh auto;"
        "padding:0 1.5rem;overflow-wrap:anywhere}h1{font-size:1.5rem}button{font:inherit;"
        "font-weight:bold;padding:.7rem 1.4rem;border:0;border-radius:8px;background:#0f172a;"
        f"color:#fff;cursor:pointer}}</style></head><body><h1>{escape(title)}</h1>{content}"
        "</body></html>"
    )
    return HTMLResponse(html, code, headers={"Referrer-Policy": "no-referrer"})


async def _unsubscribe(token: str, *, confirm: bool) -> HTMLResponse:
    ids = secrets.read_unsubscribe_token(token)
    if ids is None:
        return _page("fr", "Lien invalide", "<p>Ce lien n'est pas valide.</p>", 404)
    tenant_id, send_id = ids
    async with tenant_session(tenant_id) as s:
        q = select(EmailSend).where(EmailSend.id == send_id)
        send = (await s.execute(q)).scalar_one_or_none()
        if send is None:
            return _page("fr", "Lien invalide", "<p>Ce lien n'est pas valide.</p>", 404)
        company = (await load_profile(s)).company_name
        title, question, button, done, test = _PAGE[send.language]
        words = {"company": company, "email": send.to_email}
        if not confirm:
            return _page(
                send.language,
                title,
                f"<p>{escape(question.format(**words))}</p>"
                f'<form method="post"><button>{escape(button)}</button></form>',
            )
        await campaigns.stop_for_send(s, send, "unsubscribed")
        if send.kind == "test":
            return _page(send.language, title, f"<p>{escape(test)}</p>")
        await exclusions.add(s, send.to_email, "unsubscribed", "recipient")
        s.add(
            AuditLog(
                actor="recipient",
                action="email.unsubscribed",
                entity="email_send",
                entity_id=str(send.id),
            )
        )
        return _page(send.language, title, f"<p>{escape(done.format(**words))}</p>")


@router.get("/unsubscribe/{token}", include_in_schema=False)
async def unsubscribe_page(token: str):
    """Only asks: mail scanners open every link, and must not unsubscribe people."""
    return await _unsubscribe(token, confirm=False)


@router.post("/unsubscribe/{token}", include_in_schema=False)
async def unsubscribe(token: str):
    """The page's button, and the mail apps' own button (RFC 8058)."""
    return await _unsubscribe(token, confirm=True)
