"""Lo stop del canale mentre `getUpdates` è in attesa lunga, con la Bot API finta su un socket vero (anche con TLS, come
quella di Telegram): una richiesta in attesa si interrompe solo sul socket, e non si conta che il server la chiuda."""
import json
import logging
import queue
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.channels import telegram
from app.channels.base import OutgoingMessage
from app.channels.hub import ChannelHub
from app.channels.telegram import TelegramChannel

TOKEN = "123456789:AAH-invented_token-for-the-tests-only"
HOLD_SECONDS = 30  # quanto la finta tiene aperta una getUpdates senza update


class Server(ThreadingHTTPServer):
    daemon_threads = True
    scheme = "http"

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.batches = queue.Queue()
        self.hang_up = False  # la risposta della prossima attesa lunga chiude la sua connessione
        self.latest = None  # l'attesa lunga che vale: come Telegram, una nuova rende inutile la precedente
        self.calls = []  # (metodo, parametri, porta del client)
        self.closing = threading.Event()

    def waiting(self):
        return [p for m, p, _ in self.calls if m == "getUpdates" and p.get("timeout")]

    def handle_error(self, request, client_address):
        pass  # il client chiude mentre la finta aspetta


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        params = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or b"{}")
        method = self.path.rsplit("/", 1)[-1]
        self.server.calls.append((method, params, self.client_address[1]))
        result = []
        if method == "getUpdates" and params.get("timeout"):
            me = self.server.latest = object()
            deadline = time.monotonic() + HOLD_SECONDS
            while time.monotonic() < deadline and not self.server.closing.is_set() and self.server.latest is me:
                try:
                    result = self.server.batches.get(timeout=0.02)
                    if self.server.latest is me:
                        break
                    self.server.batches.put(result)  # è arrivata un'altra attesa: questi update sono suoi
                    result = []
                except queue.Empty:
                    pass
        body = json.dumps({"ok": True, "result": result}).encode()
        self.send_response(200)
        if self.server.hang_up and method == "getUpdates" and params.get("timeout"):
            self.server.hang_up = False
            self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def use_tls(server, folder):
    """Un certificato fatto al momento per 127.0.0.1."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "bot-api-finta")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256()))
    cert_file, key_file = folder / "cert.pem", folder / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.scheme = "https"


class Loopback(httpx.HTTPTransport):
    def __init__(self, server):
        super().__init__(verify=False)
        self.scheme, self.port = server.scheme, server.server_address[1]

    def handle_request(self, request):
        url = request.url.copy_with(scheme=self.scheme, host="127.0.0.1", port=self.port)
        return super().handle_request(httpx.Request(request.method, url, headers=request.headers, stream=request.stream,
                                                    extensions=request.extensions))


@pytest.fixture(params=["http", "https"])
def server(request, tmp_path):
    srv = Server()
    if request.param == "https":
        use_tls(srv, tmp_path)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    yield srv
    srv.closing.set()
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def channel(server, monkeypatch):
    monkeypatch.setattr(telegram, "_bot_transport", lambda: Loopback(server))
    ch = TelegramChannel(TOKEN, frozenset({42}), ChannelHub(), poll_timeout=HOLD_SECONDS)
    yield ch
    ch.stop()


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_stop_ends_the_long_poll_at_once_and_confirms_only_what_was_handled(server, channel, caplog):
    channel.start()
    server.batches.put([{"update_id": 41, "edited_message": {}}])
    assert wait_for(lambda: any(p.get("offset") == 42 for p in server.waiting()))
    thread = channel._thread
    with caplog.at_level(logging.WARNING):
        started = time.monotonic()
        channel.stop()
        elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"stop in {elapsed:.2f} s"
    assert not thread.is_alive()
    assert not [r for r in caplog.records if r.name == "channels.telegram"]
    method, params, _ = server.calls[-1]
    assert (method, params) == ("getUpdates", {"timeout": 0, "limit": 1, "offset": 42})


def test_polls_reuse_one_connection(server, channel):
    channel.start()
    server.batches.put([{"update_id": 1, "edited_message": {}}])
    server.batches.put([{"update_id": 2, "edited_message": {}}])
    assert wait_for(lambda: len(server.waiting()) >= 3)
    assert len({port for _, p, port in server.calls if p.get("timeout")}) == 1


def test_the_long_poll_never_runs_on_a_connection_opened_by_another_call(server, channel):
    channel.start()
    assert wait_for(lambda: len(server.waiting()) == 1)
    channel.deliver("42", OutgoingMessage(["ciao"]))  # mentre l'attesa è aperta: l'invio apre la sua connessione
    server.hang_up = True
    server.batches.put([{"update_id": 1, "edited_message": {}}])
    assert wait_for(lambda: len(server.waiting()) == 2)
    started = time.monotonic()
    channel.stop()
    assert time.monotonic() - started < 1.0


def test_a_channel_started_again_polls_and_stops_as_before(server, channel):
    channel.start()
    assert wait_for(lambda: server.waiting())
    channel.stop()
    channel.start()
    assert wait_for(lambda: len(server.waiting()) == 2)
    server.batches.put([{"update_id": 7, "edited_message": {}}])
    assert wait_for(lambda: any(p.get("offset") == 8 for p in server.waiting()))
    started = time.monotonic()
    channel.stop()
    assert time.monotonic() - started < 1.0


def test_the_cut_keeps_tls_on_the_socket(server):
    # Senza TLS una scrittura fatta nel frattempo uscirebbe in chiaro, token compreso nel percorso
    poll = telegram._LongPoll()
    with httpx.Client(transport=Loopback(server), timeout=10) as client:
        response = client.post("http://bot/getMe", json={}, extensions={"trace": poll.trace})
        sock = response.extensions["network_stream"].get_extra_info("socket")
        poll.cut()
        if server.scheme == "https":
            assert sock.version()
        started = time.monotonic()
        with pytest.raises(httpx.TransportError):
            client.post("http://bot/getUpdates", json={"timeout": HOLD_SECONDS}, extensions={"trace": poll.trace})
    assert time.monotonic() - started < 1.0


def test_a_connection_opened_while_stopping_does_not_wait(server):
    poll = telegram._LongPoll()
    poll.cut()  # lo stop arriva prima che la connessione sia aperta
    with httpx.Client(transport=Loopback(server), timeout=10) as client:
        started = time.monotonic()
        with pytest.raises(httpx.TransportError):
            client.post("http://bot/getUpdates", json={"timeout": HOLD_SECONDS}, extensions={"trace": poll.trace})
    assert time.monotonic() - started < 1.0
