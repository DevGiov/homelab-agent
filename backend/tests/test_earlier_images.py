"""Un'immagine mandata prima torna nel turno quando il router dice che serve guardarla di nuovo; e le altre scelte del router
nate dalle chat vere del 28-30/12/2026: la data di oggi, i server MCP in `ask`, il titolo dopo un'interruzione."""
import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from app.agent import mode_router, tool_groups
from app.agent.nodes import delegate, routing
from app.agent.nodes.respond import INTERRUPTED_NOTE
from app.memory import thread_store
from app.security import flows
from app.security.flows import Label, Tag

PHOTO = "data:image/jpeg;base64,AAAA"
OLD_PHOTO = "data:image/jpeg;base64,BBBB"
REQUEST = "Analizza meglio la bottiglia di destra"


def _model(**answer):
    provider = MagicMock()
    provider.chat.return_value = {"content": json.dumps({"mode": "ask", "web_search_needed": False, **answer})}
    return provider


def _node(state, **answer):
    """Il nodo del router con un modello finto: (aggiornamento dello stato, testo che il modello ha ricevuto)."""
    provider = _model(**answer)
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        out = routing.mode_router_node({"task": REQUEST, "tag": flows.PUBLIC_TAG.to_dict(), **state})
    return out, json.dumps(provider.chat.call_args.args[0], ensure_ascii=False)


@pytest.fixture
def thread():
    tid = thread_store.new_thread_id()
    thread_store.save_user_message(tid, "Guarda", images=[OLD_PHOTO], sensitivity="public")
    thread_store.save_assistant_message(tid, {"response": "Una stanza.", "sensitivity": flows.PUBLIC_TAG.to_dict()})
    thread_store.save_user_message(tid, "Che bottiglie sono?", images=[PHOTO], sensitivity="private")
    thread_store.save_assistant_message(tid, {"response": "Quattro bottiglie.", "sensitivity": flows.PUBLIC_TAG.to_dict()})
    thread_store.save_user_message(tid, REQUEST, sensitivity="public")
    yield tid
    thread_store.delete_thread_messages(tid)


def test_the_last_image_comes_back_with_its_label(thread):
    out, prompt = _node({"thread_id": thread}, earlier_image=True)
    assert "An image was sent earlier in this conversation: yes" in prompt
    assert out["images"] == [PHOTO]
    for key in ("tag", "routing_tag", "request_tag"):
        tag = Tag.from_dict(out[key])
        assert tag.label == Label.PRIVATE and tag.untrusted


def test_a_request_about_something_else_leaves_the_image_where_it_is(thread):
    for answer in ({"earlier_image": False}, {}, {"earlier_image": "true"}):
        out, _ = _node({"thread_id": thread}, **answer)
        assert not {"images", "tag"} & set(out)


def test_a_job_looks_in_the_conversation_it_comes_from_and_receives_the_image(thread):
    out, _ = _node({"thread_id": "task:1", "context_thread_id": thread}, earlier_image=True)
    assert out["images"] == [PHOTO]
    with patch("app.tasks.manager.create_task", return_value={"task_id": "t", "status": "queued", "request": "r"}) as create:
        delegate.delegate_node({"thread_id": thread, "mode": "act", "task": "r", **out}, {"configurable": {"delegate": {"images": None}}})
    assert create.call_args.kwargs["options"]["images"] == [PHOTO]
    assert Tag.from_dict(create.call_args.kwargs["tag"]).label == Label.PRIVATE


@pytest.mark.parametrize("state", [{"incognito": True}, {"images": [OLD_PHOTO]}])
def test_no_earlier_image_in_incognito_or_with_a_new_one(thread, state):
    out, prompt = _node({"thread_id": thread, **state}, earlier_image=True)
    assert "sent earlier in this conversation: yes" not in prompt and "images" not in out


def test_a_guest_never_reaches_a_saved_image(thread):
    with patch("app.agent.nodes.routing.user_roles.current", return_value=MagicMock()):
        out, _ = _node({"thread_id": thread}, earlier_image=True)
    assert "images" not in out


def test_an_image_too_far_back_is_not_looked_for(thread):
    for i in range(routing.EARLIER_IMAGE_MESSAGES):
        thread_store.save_user_message(thread, f"messaggio {i}")
    assert thread_store.last_images(thread, routing.EARLIER_IMAGE_MESSAGES) is None
    assert thread_store.last_images(None, 5) is None


def test_the_router_knows_what_day_it_is():
    _, prompt = _node({})
    assert f"Today: {datetime.now().astimezone().strftime('%A %d %B %Y')}" in prompt


@pytest.mark.parametrize("groups, forced, mode", [
    (["web", "mcp:scout"], None, "act"), (["web"], None, "ask"), ([], None, "ask"), (["mcp:scout"], "ask", "ask"),
])
def test_a_request_for_the_tools_of_a_server_goes_where_they_are(groups, forced, mode):
    known = [tool_groups.ToolGroup("web", "", ("web_search",)), tool_groups.ToolGroup("mcp:scout", "", ("scout__papers_search",))]
    with patch("app.agent.mode_router.get_provider", return_value=_model(tool_groups=groups)), \
            patch("app.agent.tool_groups.router_groups", return_value=known):
        decision = mode_router.route_turn("usa i tool di Scout", tag=flows.PUBLIC_TAG, force_mode=forced)
    assert (decision.mode, decision.tool_groups) == (mode, groups)


def test_the_cut_title_of_an_interrupted_first_turn_is_provisional():
    tid = thread_store.new_thread_id()
    text = "Quanto costavano i biglietti per il parterre del concerto?"
    thread_store.save_user_message(tid, text)
    thread_store.set_thread_title(tid, text[:35])
    assert thread_store.title_is_provisional(tid)
    thread_store.save_assistant_message(tid, {"response": f"Un inizio.\n\n{INTERRUPTED_NOTE}"})
    assert thread_store.title_is_provisional(tid)
    thread_store.set_thread_title(tid, "Scelto da me")
    assert not thread_store.title_is_provisional(tid)
    thread_store.set_thread_title(tid, text[:35])
    thread_store.save_assistant_message(tid, {"response": "Costavano 50 euro."})
    assert not thread_store.title_is_provisional(tid)
    thread_store.delete_thread_messages(tid)
