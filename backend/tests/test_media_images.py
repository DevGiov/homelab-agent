"""Immagini esterne nelle risposte (W25): il backend le scarica solo da host ammessi, anche dopo i redirect, solo se sono
immagini e non troppo grandi. Nessuna rete: `network._open` è sostituito."""
import urllib.error
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.api.routes import media
from app.security import network

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _response(status=200, body=PNG, content_type="image/png"):
    resp = MagicMock()
    resp.status = status
    resp.headers = {"Content-Type": content_type}
    resp.read.side_effect = lambda n=-1: body if n < 0 else body[:n]
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = None
    return resp


def _redirect(url, location):
    return urllib.error.HTTPError(url, 302, "Found", {"Location": location}, None)


class Site:
    """Il web dei test: indirizzo → risposta (o eccezione); registra le richieste."""

    def __init__(self, monkeypatch):
        self.routes, self.requests = {}, []
        monkeypatch.setattr(network, "_open", self)

    def __call__(self, request, timeout):
        self.requests.append(request.full_url)
        answer = self.routes.get(request.full_url)
        if answer is None:
            raise urllib.error.URLError("nessuna risposta")
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def site(monkeypatch):
    network.init_network_db()
    added = [network.add_allowed_host(h, origin="test") for h in ("img.example.org", "cdn.example.org")]
    yield Site(monkeypatch)
    for h in ("img.example.org", "cdn.example.org"):
        network.remove_allowed_host(h)
    assert added


@pytest.fixture
def client():
    return TestClient(api)


def get(client, url):
    return client.get("/v1/media/image", params={"url": url})


def test_an_image_from_an_allowed_host_is_served_with_safe_headers(site, client):
    site.routes["https://img.example.org/a.png?w=200"] = _response()
    res = get(client, "https://img.example.org/a.png?w=200")
    assert res.status_code == 200 and res.content == PNG
    assert res.headers["content-type"] == "image/png"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in res.headers["content-security-policy"] and "default-src 'none'" in res.headers["content-security-policy"]
    assert site.requests == ["https://img.example.org/a.png?w=200"]


def test_a_host_that_is_not_allowed_is_never_contacted(site, client):
    res = get(client, "https://93.184.216.34/pixel.png?d=segreto")
    assert res.status_code == 403 and res.json()["detail"]["code"] == "host_not_allowed"
    assert site.requests == []


@pytest.mark.parametrize("url", ["http://192.168.1.10/x.png", "http://127.0.0.1:8090/v1/health", "file:///etc/passwd", "ftp://img.example.org/a.png"])
def test_internal_hosts_and_other_schemes_are_blocked(site, client, url):
    res = get(client, url)
    assert res.status_code == 403 and res.json()["detail"]["code"] == "blocked"
    assert site.requests == []


def test_a_redirect_to_an_allowed_host_is_followed(site, client):
    site.routes["https://img.example.org/r.png"] = _redirect("https://img.example.org/r.png", "https://cdn.example.org/r.png")
    site.routes["https://cdn.example.org/r.png"] = _response()
    assert get(client, "https://img.example.org/r.png").status_code == 200


def test_a_redirect_to_a_host_that_is_not_allowed_stops_before_contacting_it(site, client):
    site.routes["https://img.example.org/r.png"] = _redirect("https://img.example.org/r.png", "https://93.184.216.34/leak.png")
    res = get(client, "https://img.example.org/r.png")
    assert res.status_code == 403 and res.json()["detail"]["code"] == "blocked"
    assert site.requests == ["https://img.example.org/r.png"]


def test_only_images_are_served(site, client):
    site.routes["https://img.example.org/page"] = _response(body=b"<html><script>alert(1)</script></html>", content_type="text/html")
    res = get(client, "https://img.example.org/page")
    assert res.status_code == 415 and res.json()["detail"]["code"] == "not_an_image"


def test_an_image_over_the_limit_is_refused(site, client, monkeypatch):
    monkeypatch.setattr(media, "MAX_IMAGE_BYTES", 32)
    site.routes["https://img.example.org/big.png"] = _response(body=b"x" * 100)
    res = get(client, "https://img.example.org/big.png")
    assert res.status_code == 413 and res.json()["detail"]["code"] == "too_large"


def test_upstream_errors_become_502(site, client):
    site.routes["https://img.example.org/missing.png"] = urllib.error.HTTPError("https://img.example.org/missing.png", 404, "Not Found", {}, None)
    res = get(client, "https://img.example.org/missing.png")
    assert res.status_code == 502 and res.json()["detail"]["status"] == 404
    res = get(client, "https://img.example.org/down.png")
    assert res.status_code == 502 and res.json()["detail"]["code"] == "unreachable"


def test_the_endpoint_needs_the_api_key(site, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-prova")
    site.routes["https://img.example.org/a.png"] = _response()
    assert TestClient(api).get("/v1/media/image", params={"url": "https://img.example.org/a.png"}).status_code in (401, 403)
    assert site.requests == []
