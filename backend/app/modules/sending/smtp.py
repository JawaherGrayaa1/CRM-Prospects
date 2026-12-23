"""The SMTP connection. Tenants choose the server, so the address is checked first: this
process must not become a way to reach the internal network."""

from __future__ import annotations

import asyncio
import ipaddress
import smtplib
import socket
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from app.core.config import get_settings

ALLOWED_PORTS = (465, 587)


class SmtpError(Exception):
    """The message certainly did not leave. `code` is stable, `detail` is the server's words."""

    def __init__(self, code: str, detail: str = "", *, temporary: bool = False):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail, self.temporary = code, detail, temporary


class DeliveryUnknown(Exception):
    """The connection dropped while the message was being handed over: it may have left."""


@dataclass(frozen=True)
class Server:
    host: str
    port: int
    security: str  # "ssl" | "starttls" | "none"
    username: str
    password: str


def _checked_address(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise SmtpError("host_not_found", host, temporary=True) from e
    addresses = [str(i[4][0]) for i in infos]
    if not get_settings().smtp_allow_insecure:
        if any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise SmtpError("host_not_allowed", host)
    return addresses[0]


def _connect(server: Server) -> smtplib.SMTP:
    s = get_settings()
    if not s.smtp_allow_insecure and (
        server.port not in ALLOWED_PORTS or server.security == "none"
    ):
        raise SmtpError("port_not_allowed", str(server.port))
    address = _checked_address(server.host, server.port)
    context = ssl.create_default_context()

    # Connects to the address that was just checked (a second DNS lookup could answer
    # differently), while TLS still verifies the certificate against the host name.
    class _Pinned(smtplib.SMTP):
        def _get_socket(self, host, port, timeout):
            sock = socket.create_connection((address, port), timeout)
            if server.security == "ssl":
                return context.wrap_socket(sock, server_hostname=host)
            return sock

    try:
        smtp = _Pinned(server.host, server.port, timeout=s.smtp_timeout_s)
        try:
            if server.security == "starttls":
                smtp.starttls(context=context)
            if server.security != "none" or server.password:
                smtp.login(server.username, server.password)
        except BaseException:
            smtp.close()
            raise
    except smtplib.SMTPAuthenticationError as e:
        # 4xx is "try later" (rate limit), 5xx is a refused password.
        raise SmtpError("login_refused", _words(e), temporary=e.smtp_code < 500) from e
    except smtplib.SMTPNotSupportedError as e:
        raise SmtpError("not_supported", str(e)) from e
    except ssl.SSLError as e:
        raise SmtpError("tls_failed", str(e)) from e
    except (smtplib.SMTPException, OSError) as e:
        raise SmtpError("connection_failed", str(e), temporary=True) from e
    return smtp


def _words(e: smtplib.SMTPResponseException) -> str:
    raw = e.smtp_error
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return f"{e.smtp_code} {text}"[:300]


def _send(server: Server, msg: EmailMessage, sender: str, to: str) -> None:
    smtp = _connect(server)
    try:
        smtp.send_message(msg, from_addr=sender, to_addrs=[to])
    except smtplib.SMTPRecipientsRefused as e:
        code, words = next(iter(e.recipients.values()))
        words = words.decode("utf-8", "replace") if isinstance(words, bytes) else str(words)
        raise SmtpError("recipient_refused", f"{code} {words}"[:300], temporary=code < 500) from e
    except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError, smtplib.SMTPHeloError) as e:
        raise SmtpError("message_refused", _words(e), temporary=e.smtp_code < 500) from e
    except (smtplib.SMTPServerDisconnected, OSError) as e:
        raise DeliveryUnknown(str(e)) from e
    finally:
        try:
            smtp.quit()
        except (smtplib.SMTPException, OSError):
            smtp.close()


async def check_login(server: Server) -> None:
    def run() -> None:
        _connect(server).close()

    await asyncio.to_thread(run)


async def send(server: Server, msg: EmailMessage, sender: str, to: str) -> None:
    """Only app.modules.sending.service calls this: that is where the rules are."""
    await asyncio.to_thread(_send, server, msg, sender, to)
