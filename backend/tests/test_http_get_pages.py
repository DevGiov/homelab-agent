"""http_get su una pagina che non si legge: disegnata da JavaScript (200 senza testo) o dietro un controllo anti-bot."""
from unittest.mock import patch

import pytest

from app.registry.web_search import WebSearchRegistry
from app.security import network

URL = "https://docs.example.org/pagina"
SCRIPTS = "<script src='/app.js'></script>"


def _get(body, status=200, headers=None, **args):
    result = network.FetchResult(status, {"Content-Type": "text/html; charset=utf-8", **(headers or {})},
                                 body.encode(), URL)
    with patch.object(network, "require_approval_unless_listed"), patch.object(network, "fetch", return_value=result):
        return WebSearchRegistry().execute_tool("http_get", {"url": URL, **args})


@pytest.mark.parametrize("body", [
    f"<html><head>{SCRIPTS}</head><body><div id='root'></div></body></html>",
    f"<html><head><title>Manuale della scheda</title></head><body><div id='root'></div>{SCRIPTS}</body></html>",
    f"<html><body><div>Caricamento...</div>{SCRIPTS}</body></html>",
    "<html><head><title>Solo il titolo</title></head><body></body></html>",
])
def test_a_page_without_readable_text_says_so(body):
    result = _get(body)
    assert result["status"] == 200 and "cerca un'altra fonte" in result["note"]


@pytest.mark.parametrize("body", [
    "<html><body><p>Va bene.</p></body></html>",
    f"<html><body><p>{'La scheda si programma via USB. ' * 4}</p>{SCRIPTS}</body></html>",
])
def test_a_page_with_text_has_no_note(body):
    result = _get(body)
    assert result["content"] and "note" not in result


CHALLENGE = "<html><head><title>Just a moment...</title></head><body>" + "x" * 150_000 + "</body></html>"


@pytest.mark.parametrize("body, status, headers, raw", [
    (CHALLENGE, 403, None, False),
    (CHALLENGE, 503, None, True),
    ("<html><body>verifica</body></html>", 403, {"cf-mitigated": "challenge"}, False),
])
def test_an_antibot_page_is_a_short_error(body, status, headers, raw):
    result = _get(body, status, headers, raw=raw)
    assert set(result) == {"status", "url", "error"} and result["status"] == status
    assert "anti-bot" in result["error"] and "altra fonte" in result["error"] and len(str(result)) < 400


def test_an_ordinary_403_and_a_real_page_with_that_title_are_left_alone():
    refused = _get("<html><head><title>403</title></head><body>Serve l'accesso</body></html>", 403)
    assert refused["error"] == "Errore HTTP 403" and "Serve l'accesso" in refused["content"]
    page = _get(f"<html><head><title>Just a moment</title></head><body><p>{'Una canzone. ' * 10}</p></body></html>")
    assert "Una canzone." in page["content"] and "error" not in page


def test_raw_gives_the_source_of_a_scripted_page():
    body = f"<html><body>{SCRIPTS}</body></html>"
    assert _get(body, raw=True) == {"status": 200, "url": URL, "content": body}
