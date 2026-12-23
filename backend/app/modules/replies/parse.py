"""From a raw email to what the person wrote: no quoted text, no signature delimiter, no HTML.
The quote matters: it holds our own email, with the word "unsubscribe" in it."""

from __future__ import annotations

import email
import email.errors
import email.header
import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime

from selectolax.lexbor import LexborHTMLParser

MAX_TEXT = 20_000
_ID = re.compile(r"<[^<>\s]+@[^<>\s]+>")
_TOKEN = re.compile(r"/api/v1/unsubscribe/([\w-]{64})")
_STATUS = re.compile(r"\b([245])\.(\d{1,3})\.(\d{1,3})\b")
_ROBOTS = ("mailer-daemon", "postmaster", "mail-daemon")
_RE_PREFIX = re.compile(r"^\s*(?:(?:re|rép|rep|tr|fwd?|aw|sv|رد)\s*(?:\[\d+\])?\s*:\s*)+", re.I)

# "Le mer. 23 déc. 2026 à 10:00, X <x@y> a écrit :", often wrapped on two or three lines.
_ATTRIBUTION = re.compile(
    r"^[ \t>]*(?:Le|On|Il|El|Am|في)\b[^\n]{1,300}?(?:\n[^\n]{1,200}){0,2}?"
    r"(?:a\s+écrit|wrote|ha\s+scritto|escribió|schrieb|كتب|كتابة)[^\n]{0,120}?:[ \t]*$",
    re.M,
)
_CUTS = re.compile(
    r"^[ \t]*(?:"
    r"-{2,}\s*(?:Original Message|Message d['’]origine|Message original|Forwarded message|"
    r"Message transféré|الرسالة الأصلية)\s*-{2,}"
    r"|_{20,}"
    r"|\*?(?:De|From|من)\s?:\*?\s[^\n]+\n(?:[^\n]*\n){0,3}?"
    r"\*?(?:Envoyé|Sent|Date|À|To|Objet|Subject|تاريخ الإرسال|إلى)\s?:"
    r")",
    re.M | re.I,
)
_SIGNATURE = re.compile(r"^--[ \t]*$.*", re.M | re.S)


@dataclass
class Incoming:
    message_id: str
    from_email: str
    from_name: str
    subject: str
    received_at: datetime
    text: str
    attachments: list[str] = field(default_factory=list)
    automatic: bool = False  # an out-of-office or other robot answer
    ignore: bool = False  # a read receipt, or a "still trying" notice
    bounce: str | None = None  # "hard" | "soft" | "blocked"
    original_ids: set[str] = field(default_factory=set)  # quoted by a bounce
    tokens: set[str] = field(default_factory=set)  # our unsubscribe links, in the quote


@dataclass(frozen=True)
class Head:
    message_id: str
    refs: list[str]
    from_email: str
    subject: str
    robot: bool  # may be a bounce
    ours: bool  # an email sent by this app, seen in the inbox


def head(raw: bytes) -> Head:
    m = email.message_from_bytes(raw, policy=policy.compat32)
    sender = _address(m)[1]
    kind = str(m.get("Content-Type", "")).lower()
    return Head(
        message_id=_first_id(m.get("Message-ID")),
        refs=_ID.findall(f"{m.get('In-Reply-To', '')} {m.get('References', '')}"),
        from_email=sender,
        subject=_decoded(m.get("Subject")),
        robot=sender.partition("@")[0] in _ROBOTS or "multipart/report" in kind,
        ours=bool(_TOKEN.search(str(m.get("List-Unsubscribe", "")))),
    )


def bare_subject(subject: str) -> str:
    return " ".join(_RE_PREFIX.sub("", subject).split()).lower()


def _first_id(value) -> str:
    found = _ID.search(str(value or ""))
    return found.group(0) if found else ""


def _decoded(value) -> str:
    try:
        text = str(email.header.make_header(email.header.decode_header(str(value or ""))))
    except (LookupError, ValueError, email.errors.HeaderParseError):
        text = str(value or "")
    return " ".join(text.replace("\x00", "").split())


def _address(m: Message) -> tuple[str, str]:
    name, address = parseaddr(str(m.get("From", "")))
    return _decoded(name)[:200], address.strip().lower()[:254]


def _content(part: Message) -> str:
    payload = part.get_payload(decode=True) or b""
    for charset in (part.get_content_charset(), "utf-8", "cp1252"):
        try:
            return payload.decode(charset or "utf-8").replace("\x00", "")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace").replace("\x00", "")


def html_to_text(html: str) -> str:
    html = re.sub(r"\s+", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(?:p|div|tr|li|h\d|table)>", "\\g<0>\n", html)
    tree = LexborHTMLParser(html)
    # Quotes, as the main mail apps mark them.
    for node in tree.css("script, style, head, title, blockquote, .gmail_quote, .yahoo_quoted"):
        node.decompose()
    text = tree.body.text() if tree.body else ""
    return "\n".join(line.strip() for line in text.split("\n"))


def visible_text(text: str) -> str:
    text = re.sub(r"[\u00a0\u202f]", " ", text.replace("\r\n", "\n"))
    if m := _CUTS.search(text):
        text = text[: m.start()]
    if m := _ATTRIBUTION.search(text):
        rest = text[m.end() :]
        # Some people answer below the quote. Without ">" marks, nothing tells the two apart.
        text = text[: m.start()] + (rest if re.search(r"^[ \t]*>", rest, re.M) else "")
    text = "\n".join(ln for ln in text.split("\n") if not ln.lstrip().startswith(">"))
    text = _SIGNATURE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_TEXT]


def _bounce_kind(action: str, status: str) -> str | None:
    """Only "hard" means the address itself is wrong. None: the server is still trying."""
    if action in ("delayed", "delivered", "relayed", "expanded"):
        return None
    if status.startswith("4") or status == "5.2.2":  # gave up for now, or mailbox full
        return "soft"
    if status.startswith("5.1.") and status != "5.1.8" or status in ("5.2.1", "5.4.1", "5.0.0"):
        return "hard"
    return "blocked"  # policy, reputation, size: about our email, not about the address


def _read_report(m: Message, out: Incoming, robot: bool) -> None:
    kind = (m.get_param("report-type") or "") if m.get_content_type() == "multipart/report" else ""
    if str(kind).lower() == "disposition-notification":
        out.ignore = True
        return
    statuses = []
    for part in m.walk():
        ctype = part.get_content_type()
        if ctype == "message/delivery-status" and isinstance(part.get_payload(), list):
            for block in part.get_payload():
                if block.get("Action") or block.get("Status"):
                    found = _STATUS.search(str(block.get("Status", "")))
                    status = found.group(0) if found else ""
                    statuses.append((str(block.get("Action", "")).strip().lower(), status))
        elif ctype == "message/rfc822" and isinstance(part.get_payload(), list):
            out.original_ids.add(_first_id(part.get_payload()[0].get("Message-ID")))
        elif ctype == "text/rfc822-headers":
            out.original_ids.add(_first_id(email.message_from_string(_content(part))["Message-ID"]))
    if statuses:
        kinds = [_bounce_kind(a, st) for a, st in statuses]
        out.bounce = next((k for k in ("hard", "blocked", "soft") if k in kinds), None)
        out.ignore = out.bounce is None
    elif robot:  # an old mail server, in its own words
        found = _STATUS.search(out.text)
        out.bounce = (_bounce_kind("failed", found.group(0)) if found else None) or "soft"
        out.original_ids |= set(_ID.findall(out.text))
    out.original_ids.discard("")


def parse(raw: bytes, now: datetime | None = None) -> Incoming:
    now = now or datetime.now(UTC)
    m = email.message_from_bytes(raw, policy=policy.compat32)
    name, sender = _address(m)
    plain, html, attachments = "", "", []
    for part in m.walk():
        if part.is_multipart() or part.get_content_maintype() == "message":
            continue
        filename = part.get_filename()
        if filename or part.get_content_disposition() == "attachment":
            attachments.append(_decoded(filename)[:200] or "?")
        elif part.get_content_type() == "text/plain" and not plain:
            plain = _content(part)
        elif part.get_content_type() == "text/html" and not html:
            html = _content(part)
    try:
        received = parsedate_to_datetime(str(m.get("Date")))
        received = received.astimezone(UTC) if received.tzinfo else received.replace(tzinfo=UTC)
    except (TypeError, ValueError, OverflowError):
        received = now
    automatic = str(m.get("Auto-Submitted", "no")).strip().lower() != "no" or any(
        m.get(h) for h in ("X-Autoreply", "X-Autorespond", "X-Auto-Response-From")
    )
    robot = sender.partition("@")[0] in _ROBOTS
    is_report = robot or m.get_content_type() == "multipart/report"
    text = plain if plain.strip() else html_to_text(html)
    out = Incoming(
        message_id=_first_id(m.get("Message-ID"))
        or f"<{hashlib.sha256(raw).hexdigest()}@no-message-id>",
        from_email=sender,
        from_name=name,
        subject=_decoded(m.get("Subject"))[:300],
        received_at=min(received, now),
        text=text if is_report else visible_text(text),
        attachments=attachments[:20],
        automatic=automatic or str(m.get("Precedence", "")).strip().lower() == "auto_reply",
        tokens=set(_TOKEN.findall(f"{plain}\n{html}")),
    )
    if is_report:
        _read_report(m, out, robot)
        out.text = out.text.strip()[:2000]
    return out
