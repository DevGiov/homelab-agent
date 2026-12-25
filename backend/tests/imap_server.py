"""Un piccolo server IMAP finto su 127.0.0.1, senza TLS: socket e thread veri, per i test della posta.

Capisce solo ciò che serve a leggere. Ogni altro comando, `SELECT` al posto di `EXAMINE` e un `BODY[]` senza `PEEK` finiscono
in `violations`: chi usa il server controlla che resti vuoto."""
import re
import shlex
import socket
import threading
from email.message import EmailMessage
from typing import Dict, List, Optional, Set

READING = ("CAPABILITY", "LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT", "NOOP")


def message(subject: str = "Riunione di giovedì", body: str = "Ci vediamo giovedì alle 10.",
            sender: str = "Marta Prova <marta@example.com>", date: str = "Thu, 15 Oct 2026 09:00:00 +0200",
            headers: Optional[Dict[str, str]] = None) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Date"] = sender, "io@example.com", subject, date
    for name, value in (headers or {}).items():
        msg[name] = value
    msg.set_content(body)
    return msg.as_bytes()


class FakeImap:
    """`behaviour`: None, "hang" (accetta e non dice niente) o "trickle" (un byte ogni tanto, per sempre)."""

    def __init__(self, password: str = "segreta-finta", behaviour: Optional[str] = None):
        self.password, self.behaviour = password, behaviour
        self.uidvalidity = 1
        self.folders: Dict[str, Dict[int, bytes]] = {"INBOX": {}}
        self.seen: Set[int] = set()
        self.arrived = "15-Oct-2026 09:00:05 +0200"
        self.commands: List[str] = []
        self.violations: List[str] = []
        self.on_fetch = None  # chiamata prima di rispondere a una FETCH, con l'UID
        self._stop = threading.Event()
        self._open: List[socket.socket] = []
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def add(self, uid: int, raw: bytes, folder: str = "INBOX") -> None:
        self.folders.setdefault(folder, {})[uid] = raw

    def close(self) -> None:
        self._stop.set()
        for sock in [self._server, *self._open]:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            self._open.append(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            if self.behaviour == "hang":
                self._stop.wait(30)
                return
            if self.behaviour == "trickle":
                while not self._stop.wait(0.05):
                    client.sendall(b"x")
                return
            client.sendall(b"* OK finto pronto\r\n")
            folder: Dict[int, bytes] = {}
            for line in client.makefile("rb"):
                folder = self._command(client, line.decode("utf-8").rstrip("\r\n"), folder)
                if folder is None:
                    return
        except OSError:
            pass
        finally:
            client.close()

    def _command(self, client: socket.socket, line: str, folder: Dict[int, bytes]):
        tag, _, rest = line.partition(" ")
        words = rest.split(" ")
        name = " ".join(words[:2]) if words[0].upper() == "UID" else words[0]
        name = name.upper()
        self.commands.append(rest)
        peeking = "BODY[" not in rest.upper() and "RFC822" not in rest.upper()
        if name not in READING or (name == "UID FETCH" and not peeking):
            self.violations.append(rest)

        def reply(*untagged: bytes, status: str = "OK done") -> None:
            client.sendall(b"".join(u + b"\r\n" for u in untagged) + f"{tag} {status}\r\n".encode())

        if name == "CAPABILITY":
            reply(b"* CAPABILITY IMAP4rev1")
        elif name == "LOGIN":
            user, password = shlex.split(rest)[1:3]
            if password != self.password:
                # Come certi server veri: il testo dell'errore ripete il nome dell'utente
                reply(status=f"NO [AUTHENTICATIONFAILED] credenziali errate per {user}")
            else:
                reply()
        elif name in ("EXAMINE", "SELECT"):
            wanted = shlex.split(rest)[1]
            if wanted not in self.folders:
                reply(status="NO cartella inesistente")
            else:
                folder = self.folders[wanted]
                reply(f"* {len(folder)} EXISTS".encode(), f"* OK [UIDVALIDITY {self.uidvalidity}] ok".encode(),
                      status="OK [READ-ONLY] done")
        elif name == "UID SEARCH":
            reply(("* SEARCH " + " ".join(map(str, self._search(words[2:], folder)))).encode())
        elif name == "UID FETCH":
            uid = int(words[2])
            if self.on_fetch:
                self.on_fetch(uid)
            if uid not in folder:
                reply()
                return folder
            limit = re.search(r"<0\.(\d+)>", rest)
            raw = folder[uid][:int(limit.group(1)) if limit else None]
            flags = "\\Seen" if uid in self.seen else ""
            head = (f"* {sorted(folder).index(uid) + 1} FETCH (UID {uid} FLAGS ({flags}) "
                    f"INTERNALDATE \"{self.arrived}\" BODY[]<0> {{{len(raw)}}}\r\n").encode()
            client.sendall(head + raw + b")\r\n" + f"{tag} OK done\r\n".encode())
        elif name == "LOGOUT":
            reply(b"* BYE ciao")
            return None
        else:
            reply(status="BAD comando non previsto")
        return folder

    def _search(self, criteria: List[str], folder: Dict[int, bytes]) -> List[int]:
        uids = sorted(folder)
        if criteria == ["ALL"]:
            return uids
        if criteria == ["UNSEEN"]:
            return [u for u in uids if u not in self.seen]
        first = criteria[1].split(":")[0]
        if first == "*":
            return uids[-1:]
        # Come in IMAP: `n:*` comprende sempre l'ultimo, anche se è sotto n
        return sorted({u for u in uids if u >= int(first)} | set(uids[-1:]))


# --- Le integrazioni che puntano al server finto ------------------------------------------------------

def add_mailbox(integration_id: str, server: FakeImap, user: str = "", password: str = "") -> None:
    """Un'integrazione email, come la salva la Web UI."""
    from app.core.config import settings
    from app.integrations.manager import get_integration_manager

    user = user or f"{integration_id}@example.com"
    get_integration_manager(db_path=settings.automations_db_path).save_integration({
        "id": integration_id, "service_type": "email", "name": f"Email ({user})",
        "config": {"imap_host": "127.0.0.1", "imap_port": server.port, "imap_user": user, "imap_use_ssl": False},
        "secrets": {"imap_password": password or server.password}})


def drop_mailboxes() -> None:
    from app.core.config import settings
    from app.integrations.manager import get_integration_manager

    manager = get_integration_manager(db_path=settings.automations_db_path)
    for item in manager.list_integrations(service_type="email"):
        manager.delete_integration(item["id"])
