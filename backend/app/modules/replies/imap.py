"""Reading the tenant's mailbox over IMAP. It is a real person's mailbox, so it is opened
read-only (EXAMINE) and messages are peeked at: nothing is marked as read, moved or deleted.
Only the headers that tell whether a message answers one of ours are fetched for every
message; the rest is fetched for those that do.

Everything here blocks: callers use asyncio.to_thread."""

from __future__ import annotations

import imaplib
import re
import socket
import ssl
from dataclasses import dataclass
from datetime import date

from app.core.config import get_settings
from app.modules.sending.smtp import SmtpError, checked_address

HEADERS = "MESSAGE-ID IN-REPLY-TO REFERENCES FROM SUBJECT CONTENT-TYPE LIST-UNSUBSCRIBE"
MAX_MESSAGE_BYTES = 1_000_000  # text comes first: a cut attachment does not matter
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_UID = re.compile(rb"\bUID (\d+)")


class ImapError(Exception):
    """`code` is stable, `detail` is the server's words."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Server:
    host: str
    port: int
    username: str
    password: str


def _connect(server: Server) -> imaplib.IMAP4:
    s = get_settings()
    if server.port != 993 and not s.smtp_allow_insecure:
        raise ImapError("port_not_allowed", str(server.port))
    try:
        address = checked_address(server.host, server.port)
    except SmtpError as e:
        raise ImapError(e.code, e.detail) from e

    # Same rule as for sending: connect to the address that was just checked, while TLS
    # verifies the certificate against the host name.
    class _Tls(imaplib.IMAP4_SSL):
        def _create_socket(self, timeout):
            sock = socket.create_connection((address, self.port), timeout)
            return self.ssl_context.wrap_socket(sock, server_hostname=self.host)

    class _Plain(imaplib.IMAP4):  # local test servers only
        def _create_socket(self, timeout):
            return socket.create_connection((address, self.port), timeout)

    if server.port == 993:
        return _Tls(
            server.host,
            server.port,
            ssl_context=ssl.create_default_context(),
            timeout=s.smtp_timeout_s,
        )
    return _Plain(server.host, server.port, timeout=s.smtp_timeout_s)


class Reader:
    """One read-only session on the inbox: `with Reader(server) as r: ...`"""

    def __init__(self, server: Server):
        try:
            self._c = _connect(server)
        except ssl.SSLError as e:
            raise ImapError("tls_failed", str(e)) from e
        except (imaplib.IMAP4.error, OSError) as e:
            raise ImapError("connection_failed", str(e)) from e
        try:
            self._c.login(server.username, server.password)
        except imaplib.IMAP4.abort as e:
            self.close()
            raise ImapError("connection_failed", str(e)) from e
        except imaplib.IMAP4.error as e:
            self.close()
            raise ImapError("login_refused", str(e)[:300]) from e
        except UnicodeEncodeError as e:  # imaplib only sends ASCII passwords
            self.close()
            raise ImapError("login_refused", "non-ASCII password") from e
        except OSError as e:
            self.close()
            raise ImapError("connection_failed", str(e)) from e
        try:
            self._ok(self._c.select("INBOX", readonly=True))
            validity = self._c.response("UIDVALIDITY")[1]
            self.uidvalidity = int(validity[0]) if validity and validity[0] else 0
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> Reader:
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._c.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    @staticmethod
    def _ok(answer) -> list:
        kind, data = answer
        if kind != "OK":
            words = data[0].decode("utf-8", "replace") if data and data[0] else kind
            raise ImapError("read_failed", words[:300])
        return data

    def _uid(self, command: str, *args) -> list:
        try:
            return self._ok(self._c.uid(command, *args))
        except (imaplib.IMAP4.error, OSError) as e:
            raise ImapError("connection_failed", str(e)[:300]) from e

    def uids(self, *, after: int | None, since: date) -> list[int]:
        """Messages above a UID, or received since a day when no UID is known yet."""
        if after is None:
            day = f"{since.day}-{_MONTHS[since.month - 1]}-{since.year}"
            data = self._uid("SEARCH", "SINCE", day)
        else:
            data = self._uid("SEARCH", "UID", f"{after + 1}:*")
        found = {int(x) for x in b" ".join(d for d in data if d).split()}
        # "n:*" always includes the last message, even below n.
        return sorted(u for u in found if after is None or u > after)

    def _fetch(self, uids: list[int], what: str) -> dict[int, bytes]:
        data = self._uid("FETCH", ",".join(map(str, uids)), f"(UID {what})")
        out = {}
        for i, item in enumerate(data):
            if not isinstance(item, tuple):
                continue
            # The UID comes before the content, or after it with some servers.
            after = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
            if m := _UID.search(item[0]) or _UID.search(after):
                out[int(m.group(1))] = item[1]
        return out

    def headers(self, uids: list[int]) -> dict[int, bytes]:
        return self._fetch(uids, f"BODY.PEEK[HEADER.FIELDS ({HEADERS})]")

    def message(self, uid: int) -> bytes | None:
        return self._fetch([uid], f"BODY.PEEK[]<0.{MAX_MESSAGE_BYTES}>").get(uid)


def check_login(server: Server) -> None:
    Reader(server).close()
