"""Turns a reviewed draft into the email that leaves: plain text plus a light HTML version
with the signature (logo beside the contact lines) and the mandatory footer.

The body stays the plain text the reviewer approved. Everything is escaped here: no tenant
or prospect text is ever treated as HTML."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import EmailPolicy
from email.utils import format_datetime, formataddr, make_msgid
from html import escape

from app.modules.drafting.profile import SenderProfile
from app.modules.sending.logo import Logo

FONT = "font-family:Arial,Helvetica,sans-serif"
_LINK = re.compile(r"https?://[^\s<>\"']+|www\.[^\s<>\"']+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.I)


class _Policy(EmailPolicy):
    """Python encodes a header value too long to fold, which makes the unsubscribe address
    unreadable to mail apps. That one header is written on a single line instead."""

    def fold_binary(self, name, value):
        if name.lower() == "list-unsubscribe":
            return f"{name}: {value}{self.linesep}".encode("ascii")
        return super().fold_binary(name, value)


@dataclass(frozen=True)
class Rendered:
    subject: str
    text: str
    html: str


def _linkify(text: str, color: str) -> str:
    out, pos = [], 0
    for m in _LINK.finditer(text):
        shown = m.group(0).rstrip(".,;:!?)")
        href = (
            shown
            if shown.lower().startswith("http")
            else f"https://{shown}"
            if shown.lower().startswith("www.")
            else f"mailto:{shown}"
        )
        out.append(escape(text[pos : m.start()]))
        out.append(
            f'<a href="{escape(href)}" style="color:{color};text-decoration:underline">'
            f"{escape(shown)}</a>"
        )
        pos = m.start() + len(shown)
    out.append(escape(text[pos:]))
    return "".join(out)


def signature_html(profile: SenderProfile, logo: Logo | None, logo_src: str, rtl: bool) -> str:
    color = profile.accent_color  # validated as #rrggbb
    lines = [ln.strip() for ln in profile.signature.splitlines() if ln.strip()]
    if not lines and not logo:
        return ""
    contact = "".join(
        f'<div style="font-size:14px;font-weight:bold;color:{color}">{_linkify(ln, color)}</div>'
        if i == 0
        else f'<div style="color:#555555">{_linkify(ln, color)}</div>'
        for i, ln in enumerate(lines)
    )
    near, far = ("right", "left") if rtl else ("left", "right")
    cells = ""
    if logo:
        img = (
            f'<img src="{escape(logo_src)}" width="{logo.width}" height="{logo.height}" '
            f'alt="{escape(profile.company_name)}" border="0" '
            f'style="display:block;border:0;width:{logo.width}px;height:{logo.height}px">'
        )
        if profile.website:
            img = f'<a href="{escape(profile.website)}">{img}</a>'
        cells = f'<td style="vertical-align:middle;padding-{far}:15px">{img}</td>'
    border = f"border-{near}:1px solid #dddddd;padding-{near}:15px;" if logo else ""
    cells += (
        f'<td style="vertical-align:middle;{border}{FONT};font-size:12px;line-height:1.5;'
        'word-break:break-word;overflow-wrap:anywhere">'
        f"{contact}</td>"
    )
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" '
        f'style="margin-top:24px"><tr>{cells}</tr></table>'
    )


def render(
    *,
    subject: str,
    body: str,
    language: str,
    footer: dict,
    signature: str,
    unsubscribe_url: str,
) -> Rendered:
    rtl = language == "ar"
    identity = ", ".join(x for x in (footer["company"], footer["postal_address"]) if x)
    label = footer["unsubscribe_label"]
    text = "\n".join(
        [
            body.strip(),
            "",
            "-- ",
            footer["signature"],
            "",
            identity,
            footer["source_notice"],
            f"{label} : {unsubscribe_url}",
            "",
        ]
    )
    paragraphs = "".join(
        f'<p style="margin:0 0 14px">{_linkify(p, "#315b91").replace(chr(10), "<br>")}</p>'
        for p in re.split(r"\n\s*\n", body.replace("\r\n", "\n").strip())
    )
    html = (
        f'<!DOCTYPE html><html lang="{language}" dir="{"rtl" if rtl else "ltr"}"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width"></head>'
        f'<body style="margin:0;padding:16px;background:#ffffff;{FONT};font-size:14px;'
        f'line-height:1.6;color:#222222"><div style="max-width:640px">{paragraphs}'
        f"{signature}"
        '<div style="margin-top:24px;padding-top:12px;border-top:1px solid #eeeeee;'
        'font-size:11px;line-height:1.5;color:#767676">'
        f"{escape(identity)}<br>{escape(footer['source_notice'])}<br>"
        f'<a href="{escape(unsubscribe_url)}" style="color:#767676">{escape(label)}</a>'
        "</div></div></body></html>"
    )
    return Rendered(" ".join(subject.split()), text, html)


def data_uri(png: bytes) -> str:
    """For on-screen previews only: Gmail and Outlook do not show data: images."""
    return "data:image/png;base64," + base64.b64encode(png).decode()


def new_cid(domain: str) -> str:
    return make_msgid("logo", domain=domain)


def build_message(
    r: Rendered,
    *,
    sender: tuple[str, str],
    to: str,
    images: list[tuple[str, bytes]],
    unsubscribe_url: str,
    now,
    thread: list[str] | tuple = (),
) -> EmailMessage:
    """`images` are the signature's pictures with their Content-ID. They travel inside the
    message, so they show without the reader having to allow remote images and no file has
    to be hosted."""
    name, address = sender
    msg = EmailMessage(policy=_Policy())
    msg["From"] = formataddr((name, address))
    msg["To"] = to
    msg["Subject"] = r.subject
    msg["Date"] = format_datetime(now)
    msg["Message-ID"] = make_msgid(domain=address.rpartition("@")[2])
    if thread:  # a follow-up shows under the first email
        msg["In-Reply-To"] = thread[-1]
        msg["References"] = " ".join(thread)
    # RFC 8058 one-click unsubscribe, which Gmail and Yahoo ask of bulk senders.
    msg["List-Unsubscribe"] = f"<{unsubscribe_url}>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(r.text)
    msg.add_alternative(r.html, subtype="html")
    for i, (cid, png) in enumerate(images, 1):
        msg.get_payload()[1].add_related(
            png, "image", "png", cid=cid, filename=f"image{i}.png", disposition="inline"
        )
    return msg
