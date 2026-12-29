"""Le pagine del web non portano nella rete di casa, nemmeno quando il nome cambia indirizzo tra il controllo e la
connessione. Nomi e indirizzi inventati."""
import http.server
import ipaddress
import socket
import threading
import urllib.error

import pytest

from app.registry import search_content, search_security
from app.registry.search_security import InternalAddress, connect_public, internal_host_reason, is_private_address
from app.security import network

PAGE = b"PANNELLO INTERNO " * 20


@pytest.fixture
def lan():
    """Un servizio della rete di casa: ricorda chi lo ha raggiunto."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            server.hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.hits = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def dns(monkeypatch):
    """`answers[nome]`: gli indirizzi che il nome dà, uno per domanda; l'ultimo si ripete."""
    real, answers = socket.getaddrinfo, {}

    def resolve(host, port, *args, **kwargs):
        if host not in answers:
            return real(host, port, *args, **kwargs)
        ips = answers[host]
        ip = ips.pop(0) if len(ips) > 1 else ips[0]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    return answers


def test_a_name_that_moves_home_after_the_check_is_not_followed(lan, dns):
    dns["cambia.example.org"] = ["93.184.216.34", "127.0.0.1"]
    result = search_content.fetch_webpage_content(f"http://cambia.example.org:{lan.server_port}/admin")
    assert not result["success"] and "PANNELLO" not in str(result) and lan.hits == []


def test_the_same_for_a_page_the_user_approved(lan, dns):
    dns["cambia.example.org"] = ["127.0.0.1"]
    with pytest.raises(urllib.error.URLError) as refused:
        network.fetch(f"http://cambia.example.org:{lan.server_port}/admin")
    assert isinstance(refused.value.reason, InternalAddress) and lan.hits == []


def test_a_listed_host_of_the_house_still_answers(lan, monkeypatch):
    monkeypatch.setattr(network, "allowed_patterns", lambda: ["127.0.0.1"])
    assert network.fetch(f"http://127.0.0.1:{lan.server_port}/stato").body == PAGE and lan.hits == ["/stato"]


def test_a_redirect_towards_a_tailscale_address_is_refused(monkeypatch):
    class Moved:
        status_code, headers = 302, {"Location": "http://100.101.102.103:8080/admin"}

        def close(self):
            pass

    opened = []
    monkeypatch.setattr(search_security, "resolve_hostname_ips", lambda host: [ipaddress.ip_address("93.184.216.34")])
    monkeypatch.setattr(search_content, "public_session",
                        lambda: type("S", (), {"get": lambda self, url, **k: opened.append(url) or Moved()})())
    assert not search_content.fetch_webpage_content("http://pagina.example.org/")["success"]
    assert opened == ["http://pagina.example.org/"]


@pytest.mark.parametrize("address", [
    "100.64.0.1", "100.101.102.103", "10.0.0.1", "127.0.0.1", "169.254.169.254", "192.0.2.1", "0.0.0.0", "224.0.0.1", "::1", "fd00::1",
    "::ffff:192.168.0.10", "64:ff9b::c0a8:000a", "2002:c0a8:000a::1"])
def test_what_is_not_on_the_internet_is_internal(address):
    assert is_private_address(ipaddress.ip_address(address)) and internal_host_reason(address)


@pytest.mark.parametrize("address", ["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111", "64:ff9b::0101:0101"])
def test_what_is_on_the_internet_is_not(address):
    assert not is_private_address(ipaddress.ip_address(address))


def test_one_internal_address_among_the_public_ones_is_enough(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80)) for ip in ("93.184.216.34", "192.168.0.10")])
    with pytest.raises(InternalAddress):
        connect_public(("misto.example.org", 80))
