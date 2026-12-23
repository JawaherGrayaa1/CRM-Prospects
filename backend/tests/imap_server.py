"""A tiny IMAP server for the tests: just what app.modules.replies.imap uses. It records the
commands it gets, so tests can check that nothing in the mailbox is ever changed."""

from __future__ import annotations

import re
import socketserver
import threading


class FakeImap:
    def __init__(self, password="secret"):
        self.password = password
        self.messages: dict[int, bytes] = {}
        self.uidvalidity = 7
        self.commands: list[str] = []
        self.opened: list[int] = []  # messages whose content was fetched
        box = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                box._serve(self.rfile, self.wfile)

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True

        self._server = Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()

    def stop(self):
        self._server.shutdown()
        self._server.server_close()

    def add(self, raw: bytes) -> int:
        uid = max(self.messages, default=0) + 1
        self.messages[uid] = re.sub(rb"\r?\n", b"\r\n", raw)
        return uid

    def _serve(self, rfile, wfile):
        def say(line: bytes):
            wfile.write(line + b"\r\n")

        say(b"* OK ready")
        while line := rfile.readline():
            tag, _, rest = line.decode().strip().partition(" ")
            self.commands.append(re.sub(r"(LOGIN \S+).*", r"\1", rest))
            word = rest.split(" ")[0].upper()
            ok = f"{tag} OK done".encode()
            if word == "CAPABILITY":
                say(b"* CAPABILITY IMAP4rev1")
            elif word == "LOGIN":
                if f'"{self.password}"' not in rest and not rest.endswith(self.password):
                    ok = f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials".encode()
            elif word in ("EXAMINE", "SELECT"):
                say(f"* {len(self.messages)} EXISTS".encode())
                say(f"* OK [UIDVALIDITY {self.uidvalidity}] ok".encode())
            elif rest.upper().startswith("UID SEARCH"):
                uids = sorted(self.messages)
                if m := re.search(r"UID (\d+):\*", rest):
                    first = int(m.group(1))
                    uids = [u for u in uids if u >= first] or uids[-1:]
                say(("* SEARCH " + " ".join(map(str, uids))).encode())
            elif rest.upper().startswith("UID FETCH"):
                self._fetch(rest, wfile)
            elif word == "LOGOUT":
                say(b"* BYE")
                say(ok)
                return
            else:
                ok = f"{tag} BAD unexpected".encode()
            say(ok)

    def _fetch(self, rest, wfile):
        m = re.match(r"UID FETCH ([\d,]+) \(UID (BODY\.PEEK\[(.*?)\].*)\)$", rest)
        for uid in map(int, m.group(1).split(",")):
            raw = self.messages.get(uid)
            if raw is None:
                continue
            if m.group(3):
                names = re.search(r"\((.*)\)", m.group(3)).group(1).lower().split()
                head = re.sub(rb"\r\n(?=[ \t])", b"\0", raw.split(b"\r\n\r\n")[0])
                kept = [
                    ln.replace(b"\0", b"\r\n")
                    for ln in head.split(b"\r\n")
                    if ln.split(b":")[0].decode().lower() in names
                ]
                raw = b"\r\n".join([*kept, b"", b""])
            else:
                self.opened.append(uid)
            wfile.write(f"* {uid} FETCH (UID {uid} BODY[] {{{len(raw)}}}\r\n".encode())
            wfile.write(raw + b")\r\n")
