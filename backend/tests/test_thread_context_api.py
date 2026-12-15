"""API del contesto di una conversazione (W23): stato, "Compatta ora", modifica e azzeramento del riassunto, nuova chat
dal riassunto. Il modello che riassume è sostituito; nessuna rete."""
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agent import context_usage
from app.agent.nodes import retrieve_memory
from app.api import agent_runner
from app.api.main import api
from app.memory import thread_store


@pytest.fixture
def client():
    thread_store.init_db()
    return TestClient(api)


@pytest.fixture
def thread():
    thread_id = f"ctx-api-{time.time_ns()}"
    yield thread_id
    thread_store.delete_thread_messages(thread_id)


def _exchanges(thread_id, n):
    for i in range(n):
        thread_store.save_user_message(thread_id, f"domanda {i}", user_msg_id=f"u{i}")
        thread_store.save_assistant_message(thread_id, {"response": f"risposta {i}", "mode": "ask"}, ast_msg_id=f"a{i}")


def _err(res):
    return res.json()["detail"]["code"]


@pytest.fixture(autouse=True)
def no_window_lookup():
    with patch.object(context_usage, "window_for_turn", return_value=57344) as lookup:
        yield lookup


# --- Stato -------------------------------------------------------------------------------------------------

def test_context_of_a_conversation_without_summary(client, thread):
    _exchanges(thread, 3)
    body = client.get(f"/v1/threads/{thread}/context").json()
    assert body["summary"] is None and body["messages"] == 6 and body["unsummarized"] == 6
    assert body["autocompact"] == {"enabled": True, "threshold": 0.8} and body["compactions"] == []
    assert body["keep"] == retrieve_memory.MANUAL_KEEP


def test_context_of_an_unknown_conversation_is_empty_not_an_error(client):
    body = client.get("/v1/threads/never-seen/context").json()
    assert body["summary"] is None and body["messages"] == 0


def test_context_shows_the_summary_status(client, thread):
    _exchanges(thread, 4)
    thread_store.save_summary(thread, "il riassunto", 4, "private")
    body = client.get(f"/v1/threads/{thread}/context").json()
    assert body["summary"]["text"] == "il riassunto" and body["summary"]["covered"] == 4
    assert body["summary"]["sensitivity"] == "private"
    assert body["summary"]["updated_at"].endswith("Z") and "T" in body["summary"]["updated_at"]
    assert body["unsummarized"] == 4


def test_a_summary_that_covers_more_than_the_history_is_treated_as_gone(client, thread):
    _exchanges(thread, 1)
    thread_store.save_summary(thread, "superato", 40, None)
    assert client.get(f"/v1/threads/{thread}/context").json()["summary"] is None


# --- Compatta ora -------------------------------------------------------------------------------------------

def test_compact_folds_the_old_messages_and_returns_the_new_summary_and_note(client, thread, no_window_lookup):
    _exchanges(thread, 5)  # 10 messaggi
    with patch.object(retrieve_memory, "_update_summary", return_value="il nuovo riassunto") as update:
        res = client.post(f"/v1/threads/{thread}/compact")
    assert res.status_code == 200
    body = res.json()
    assert body["compacted"] is True and body["folded"] == 10 - retrieve_memory.MANUAL_KEEP
    assert body["summary"] == "il nuovo riassunto" and body["covered"] == body["folded"]
    assert body["compaction"]["trigger"] == "manual" and body["compaction"]["summary"] == "il nuovo riassunto"
    assert body["compaction"]["after_message_id"] == "a4"
    assert body["context"]["summary"]["text"] == "il nuovo riassunto" and body["context"]["unsummarized"] == 4
    assert thread_store.get_summary(thread) == ("il nuovo riassunto", 6)
    assert len(update.call_args.args[1]) == 6
    no_window_lookup.assert_called_once()  # la finestra del modello della conversazione guida i pezzi


def test_compact_with_too_few_messages_does_nothing(client, thread):
    _exchanges(thread, 2)
    with patch.object(retrieve_memory, "_update_summary") as update:
        body = client.post(f"/v1/threads/{thread}/compact").json()
    update.assert_not_called()
    assert body["compacted"] is False and body["folded"] == 0 and body["compaction"] is None


def test_compact_uses_the_model_and_provider_saved_with_the_conversation(client, thread):
    _exchanges(thread, 5)
    thread_store.set_thread_model(thread, "llamacpp", "il-modello")
    seen = {}

    def fake(previous, messages, model, tag):
        from app.llm import providers
        seen["model"], seen["provider"] = model, providers.turn_provider_name()
        return "ok"

    with patch.object(retrieve_memory, "_update_summary", side_effect=fake):
        assert client.post(f"/v1/threads/{thread}/compact").status_code == 200
    assert seen == {"model": "il-modello", "provider": "llamacpp"}


def test_compact_is_refused_in_incognito(client, thread):
    _exchanges(thread, 5)
    with patch.object(retrieve_memory, "_update_summary") as update:
        res = client.post(f"/v1/threads/{thread}/compact", json={"incognito": True})
    update.assert_not_called()
    assert res.status_code == 409 and _err(res) == "incognito"
    assert thread_store.get_summary(thread) == ("", 0)


def test_compact_is_refused_when_nothing_is_saved(client):
    res = client.post("/v1/threads/never-saved/compact")  # una conversazione in incognito non lascia messaggi
    assert res.status_code == 409 and _err(res) == "no_conversation"


def test_compact_is_refused_while_a_turn_is_running(client, thread):
    _exchanges(thread, 5)
    with patch.object(agent_runner, "thread_has_active_turn", return_value=True), \
            patch.object(retrieve_memory, "_update_summary") as update:
        res = client.post(f"/v1/threads/{thread}/compact")
    update.assert_not_called()
    assert res.status_code == 409 and _err(res) == "turn_in_progress"


def test_compact_reports_a_model_that_does_not_answer(client, thread):
    _exchanges(thread, 5)
    with patch.object(retrieve_memory, "_update_summary", return_value=""):
        res = client.post(f"/v1/threads/{thread}/compact")
    assert res.status_code == 502 and _err(res) == "summary_failed"
    assert thread_store.get_compactions(thread) == []


def test_compact_reports_a_model_call_that_raises(client, thread):
    _exchanges(thread, 5)
    with patch.object(retrieve_memory, "_update_summary", side_effect=RuntimeError("giù")):
        res = client.post(f"/v1/threads/{thread}/compact")
    assert res.status_code == 502 and _err(res) == "summary_failed"


# --- Riepilogo: modifica e azzeramento ----------------------------------------------------------------------

def _with_summary(thread, label="private", covered=4):
    _exchanges(thread, 4)
    thread_store.save_summary(thread, "riassunto originale", covered, label)


def test_edit_saves_the_text_and_keeps_what_the_summary_covers(client, thread):
    _with_summary(thread)
    res = client.put(f"/v1/threads/{thread}/summary", json={"summary": "  riassunto corretto dall'utente  "})
    assert res.status_code == 200
    assert res.json()["summary"]["text"] == "riassunto corretto dall'utente"
    assert thread_store.get_summary(thread) == ("riassunto corretto dall'utente", 4)


@pytest.mark.parametrize("stored", ["internal", "private"])
def test_edit_never_lowers_the_label(client, thread, stored):
    _with_summary(thread, label=stored)
    assert client.put(f"/v1/threads/{thread}/summary", json={"summary": "testo innocuo"}).status_code == 200
    assert thread_store.get_summary_sensitivity(thread) == stored


def test_edit_raises_the_label_to_the_conversations(client, thread):
    _with_summary(thread, label="internal")
    thread_store.set_thread_sensitivity(thread, "private")
    client.put(f"/v1/threads/{thread}/summary", json={"summary": "testo"})
    assert thread_store.get_summary_sensitivity(thread) == "private"


def test_edit_raises_the_label_when_the_text_has_personal_data(client, thread):
    _with_summary(thread, label="internal")
    client.put(f"/v1/threads/{thread}/summary", json={"summary": "Il mio IBAN è IT60X0542811101000000123456"})
    assert thread_store.get_summary_sensitivity(thread) in ("private", "secret")
    assert thread_store.get_summary_sensitivity(thread) != "internal"


def test_edit_does_not_invent_a_label_for_an_unlabelled_summary(client, thread):
    _with_summary(thread, label=None)
    client.put(f"/v1/threads/{thread}/summary", json={"summary": "testo"})
    assert thread_store.get_summary_sensitivity(thread) is None


def test_edit_refuses_a_secret(client, thread):
    _with_summary(thread)
    res = client.put(f"/v1/threads/{thread}/summary", json={"summary": "la chiave è sk-ant-api03-" + "a" * 60})
    assert res.status_code == 422 and _err(res) == "secret_in_summary"
    assert thread_store.get_summary(thread)[0] == "riassunto originale"


def test_edit_refuses_an_empty_text_and_a_missing_summary(client, thread):
    _with_summary(thread)
    res = client.put(f"/v1/threads/{thread}/summary", json={"summary": "   "})
    assert res.status_code == 422 and _err(res) == "empty_summary"
    thread_store.clear_summary(thread)
    res = client.put(f"/v1/threads/{thread}/summary", json={"summary": "x"})
    assert res.status_code == 409 and _err(res) == "no_summary"


def test_edit_refuses_a_text_that_is_too_long(client, thread):
    _with_summary(thread)
    assert client.put(f"/v1/threads/{thread}/summary", json={"summary": "x" * 20_001}).status_code == 422


def test_edit_is_refused_in_incognito(client, thread):
    _with_summary(thread)
    res = client.put(f"/v1/threads/{thread}/summary", json={"summary": "x", "incognito": True})
    assert res.status_code == 409 and _err(res) == "incognito"
    assert thread_store.get_summary(thread)[0] == "riassunto originale"


def test_reset_clears_the_summary_and_the_old_messages_return_to_the_window(client, thread):
    _with_summary(thread)
    body = client.delete(f"/v1/threads/{thread}/summary").json()
    assert body["summary"] is None and body["unsummarized"] == 8
    assert thread_store.get_summary(thread) == ("", 0)


def test_reset_is_refused_in_incognito_and_during_a_turn(client, thread):
    _with_summary(thread)
    assert _err(client.delete(f"/v1/threads/{thread}/summary?incognito=true")) == "incognito"
    with patch.object(agent_runner, "thread_has_active_turn", return_value=True):
        assert _err(client.delete(f"/v1/threads/{thread}/summary")) == "turn_in_progress"
    assert thread_store.get_summary(thread)[0] == "riassunto originale"


# --- Nuova chat dal riassunto -------------------------------------------------------------------------------

def test_new_chat_from_summary_carries_the_summary_its_label_the_model_and_the_level(client, thread):
    _with_summary(thread, label="private")
    thread_store.set_thread_title(thread, "Il NAS")
    thread_store.set_thread_model(thread, "llamacpp", "il-modello")
    thread_store.set_thread_sensitivity(thread, "internal")
    res = client.post(f"/v1/threads/{thread}/new-from-summary")
    assert res.status_code == 200
    new_id = res.json()["thread_id"]
    try:
        assert new_id != thread and res.json()["title"] == "Il NAS (dal riepilogo)"
        assert thread_store.get_summary(new_id) == ("riassunto originale", 0)  # nessun messaggio coperto: la chat è vuota
        assert thread_store.get_summary_sensitivity(new_id) == "private"
        assert thread_store.saved_thread_model(new_id) == ("llamacpp", "il-modello")
        assert thread_store.get_thread_sensitivity(new_id) == "internal"
        detail = client.get(f"/v1/threads/{new_id}").json()
        assert detail["messages"] == [] and detail["title"] == "Il NAS (dal riepilogo)"
        # E il riassunto entra nel prompt del primo turno
        assert retrieve_memory.conversation_window(new_id, [], None) == ("riassunto originale", [])
        # La conversazione di partenza non cambia
        assert thread_store.get_summary(thread) == ("riassunto originale", 4)
    finally:
        thread_store.delete_thread_messages(new_id)


def test_new_chat_from_summary_without_a_summary_is_refused(client, thread):
    _exchanges(thread, 2)
    res = client.post(f"/v1/threads/{thread}/new-from-summary")
    assert res.status_code == 409 and _err(res) == "no_summary"


def test_new_chat_from_summary_is_refused_in_incognito(client, thread):
    _with_summary(thread)
    res = client.post(f"/v1/threads/{thread}/new-from-summary", json={"incognito": True})
    assert res.status_code == 409 and _err(res) == "incognito"
    res = client.post("/v1/threads/never-saved/new-from-summary")
    assert res.status_code == 409 and _err(res) == "no_conversation"


def test_the_context_routes_need_the_api_key(monkeypatch, thread):
    from app.core.config import settings
    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-test")
    anonymous = TestClient(api)
    for method, path in (("get", "context"), ("post", "compact"), ("put", "summary"), ("delete", "summary"),
                         ("post", "new-from-summary")):
        res = getattr(anonymous, method)(f"/v1/threads/{thread}/{path}")
        assert res.status_code in (401, 403), (method, path, res.status_code)
