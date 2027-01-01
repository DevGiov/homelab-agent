"""Le immagini del web: `web_search` dice quali ci sono nelle pagine lette, `inspect_image` le fa vedere al modello del turno."""
import base64
import contextlib
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.agent.agent_loop import AgentLoop
from app.agent.llm_calls import agent_loop_llm_fns
from app.core.config import settings
from app.llm import providers
from app.mcp import images as tool_images
from app.registry import search_content
from app.registry.manager import ToolRegistryManager
from app.registry.search_content import fetch_webpage_content
from app.registry.vision import VisionRegistry
from app.registry.web_search_service import _MAX_IMAGE_URL_CHARS, _MAX_IMAGES_PER_PAGE, _image_lines, execute_search
from app.security import flows
from app.security.flows import Label
from tests.test_tool_images import TAG, Model, picture, pictures, world  # noqa: F401

PAGE = ("<html><head><title>La torre</title><meta property='og:image' content='/top.jpg'></head><body><main>"
        "<p>" + "La torre pende verso sud. " * 10 + "</p><img src='lato.jpg' alt='La torre da sud'></main></body></html>")


# --- la ricerca -----------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _site(html):
    response = SimpleNamespace(status_code=200, encoding="utf-8", headers={"Content-Type": "text/html"}, close=lambda: None,
                               iter_content=lambda chunk_size: [html.encode()])
    with patch.object(search_content, "is_safe_url", return_value=True), \
            patch.object(search_content, "public_session", return_value=SimpleNamespace(get=lambda *a, **k: response)):
        yield


def test_a_page_read_by_the_search_has_its_images_and_the_same_text():
    with _site(PAGE):
        page = fetch_webpage_content("https://sito.example/torre")
    assert [i["url"] for i in page["images"]] == ["https://sito.example/top.jpg", "https://sito.example/lato.jpg"]
    assert page["success"] and "pende verso sud" in page["content"]


def test_the_report_of_a_search_lists_them_with_the_page_they_come_from():
    found = ([{"url": "https://sito.example/torre", "title": "La torre", "snippet": "pende"}], "Prova")
    with _site(PAGE), patch("app.registry.web_search_service.is_safe_url", return_value=True), \
            patch("app.registry.web_search_service.search_with_fallback", return_value=found):
        text = execute_search("torre che pende")["summary_text"]
    assert "[PAGINA 1] La torre da sud: https://sito.example/lato.jpg" in text
    assert "inspect_image" in text and text.index("Testo principale") < text.index("IMMAGINI DELLE PAGINE")


def test_few_images_per_page_the_described_ones_first_and_no_endless_address():
    images = [{"url": f"https://a.example/{n}.jpg"} for n in range(4)] + [
        {"url": "https://a.example/x.jpg", "alt": "Il retro"}, {"url": "https://a.example/" + "y" * _MAX_IMAGE_URL_CHARS, "alt": "lungo"}]
    lines = _image_lines([{"source_index": 2, "images": images}, {"source_index": 3}])
    assert lines[0] == "[PAGINA 2] Il retro: https://a.example/x.jpg" and len(lines) == _MAX_IMAGES_PER_PAGE
    assert "senza descrizione" in lines[1]


# --- inspect_image --------------------------------------------------------------------------------------------------

@pytest.fixture
def upload():
    path = Path(settings.uploads_dir) / f"test-{uuid.uuid4().hex[:8]}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(picture()))
    yield path.name
    path.unlink(missing_ok=True)


def _turn(world, steps, **model):  # noqa: F811
    """Un turno con il vero `inspect_image` e il modello finto."""
    local, _, _ = world.build({}, steps, **model)
    manager = ToolRegistryManager()
    manager.register_registry(VisionRegistry())
    fns = agent_loop_llm_fns(None, None)
    fns.pop("interleaved")
    with patch("app.agent.agent_loop.get_registry_manager", return_value=manager):
        loop = AgentLoop("com'è?", "act", None, fns["call_llm_fn"], fns["call_llm_structured_fn"], world.session.thread_id, None,
                         None, "normal", call_llm_native_fn=fns["call_llm_native_fn"], allowed_registries=["vision"],
                         meta={"reasoning": {"choice": "off"}}, tag=TAG)
        return local, loop, loop.run()


def _look(name):
    return {"tool_calls": [{"id": "c1", "name": "inspect_image", "arguments": json.dumps({"image_path_or_url": name})}]}


def test_the_model_of_the_turn_sees_the_image_itself_with_no_call_in_between(world, upload):  # noqa: F811
    local, loop, result = _turn(world, [_look(upload), {"content": "È blu."}])

    assert result["final_response"] == "È blu." and len(local.requests) == 2
    assert len(pictures(local.requests[1])) == 1
    step = loop.execution_trace[0]
    assert step[tool_images.TRACE_KEY] == 1 and step["result"]["dimensions"] == "640x480" and "analysis" not in step["result"]
    assert loop.tag.untrusted  # un'immagine è contenuto di altri anche quando si guarda da sé


def test_a_model_that_does_not_see_still_gets_a_description_and_no_image(world, upload):  # noqa: F811
    local, loop, _ = _turn(world, [_look(upload), {"content": "un rettangolo blu"}, {"content": "È blu."}], sees=False)

    assert loop.execution_trace[0]["result"]["analysis"] == "un rettangolo blu"
    assert tool_images.TRACE_KEY not in loop.execution_trace[0] and pictures(local.requests[-1]) == []


def test_who_would_lose_the_image_gets_the_description(monkeypatch, upload):
    seeing = Model("vede", Label.PRIVATE, [{"content": "un rettangolo blu"}])
    monkeypatch.setattr(providers, "get_provider", lambda name=None: seeing)
    result = flows.run_with_call_tag(TAG, VisionRegistry().execute_tool, "inspect_image", {"image_path_or_url": upload})
    assert result["analysis"] == "un rettangolo blu" and tool_images.count(result) == 0


def test_the_looker_lasts_only_for_its_call():
    with tool_images.looked_at_by("m"):
        assert tool_images.looker().model == "m"
    assert tool_images.looker() is None
