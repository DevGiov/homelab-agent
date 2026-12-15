"""Ripiegamento del contesto in base al modello (W23): soglia sulla finestra, limiti fissi senza finestra, mai con
l'autocompattazione spenta, budget dei messaggi recenti che cresce con la finestra, ripiegamento a pezzi, nota della
conversazione e sezione `memory` delle impostazioni."""
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agent.nodes import retrieve_memory
from app.agent.nodes.retrieve_memory import (
    CONTEXT_TOKEN_BUDGET,
    RECENT_KEEP,
    compact_thread,
    conversation_window,
    recent_budget,
    retrieve_memory_node,
)
from app.agent.stream_session import create_session, current_session_var, remove_session
from app.api.main import api
from app.core import runtime_settings
from app.memory import facts, profile, thread_store


@pytest.fixture(autouse=True)
def thread():
    thread_id = "ctx-compact"
    thread_store.init_db()
    runtime_settings.init_db()
    runtime_settings.reset("memory")
    thread_store.delete_thread_messages(thread_id)
    profile.init_profile_db()
    profile.save_profile("")
    yield thread_id
    runtime_settings.reset("memory")
    thread_store.delete_thread_messages(thread_id)


def _exchanges(thread_id, n, size=0, start=0):
    """`n` scambi; `size` aggiunge caratteri a ogni messaggio (4 caratteri = 1 token stimato)."""
    pad = "x" * size
    for i in range(start, start + n):
        thread_store.save_user_message(thread_id, f"domanda {i} {pad}", user_msg_id=f"u{i}")
        thread_store.save_assistant_message(thread_id, {"response": f"risposta {i} {pad}", "mode": "ask"}, ast_msg_id=f"a{i}")


def _window(thread, window=None, fixed=0, summarize="riassunto"):
    with patch.object(retrieve_memory, "_update_summary", return_value=summarize) as update:
        result = conversation_window(thread, thread_store.get_history(thread), None, window=window, fixed_tokens=fixed)
    return result, update


# --- Soglia sulla finestra --------------------------------------------------------------------------------

def test_with_a_known_window_it_folds_when_history_would_pass_the_threshold(thread):
    # 40 messaggi da circa 250 token: 10.000 token. Finestra 12.000, soglia 0,8 = 9.600: sopra
    _exchanges(thread, 20, size=1000)
    (summary, kept), update = _window(thread, window=12_000)
    assert update.called  # (più di un pezzo: la storia da riassumere è più di metà finestra)
    assert summary == "riassunto" and len(kept) < 40
    assert thread_store.get_summary(thread)[1] == 40 - len(kept)


def test_with_a_known_window_it_does_not_fold_below_the_threshold(thread):
    # Stessa storia, finestra 14.000: la soglia è 11.200, la storia (circa 10.000) sta sotto. 40 messaggi superano anche
    # RECENT_MAX: con la finestra nota non vale il limite fisso
    _exchanges(thread, 20, size=1000)
    (summary, kept), update = _window(thread, window=14_000)
    update.assert_not_called()
    assert summary == "" and len(kept) == 40


def test_the_fixed_parts_of_the_prompt_count_against_the_threshold(thread):
    _exchanges(thread, 20, size=1000)
    (_, kept), update = _window(thread, window=14_000, fixed=2000)  # 11.200 - 2.000 = 9.200 < 10.000
    assert update.called
    assert len(kept) < 40


def test_the_threshold_is_the_one_in_the_settings(thread):
    _exchanges(thread, 20, size=1000)
    runtime_settings.update("memory", {"fields": {"autocompact_threshold": 0.5}})  # 14.000 * 0,5 = 7.000
    _, update = _window(thread, window=14_000)
    assert update.called



def test_what_is_kept_after_a_fold_is_the_recent_tail_not_the_whole_history(thread):
    _exchanges(thread, 20, size=1000)
    (_, kept), update = _window(thread, window=12_000)
    assert 4 <= len(kept) <= RECENT_KEEP
    assert update.call_args_list[0].args[1][0]["content"].startswith("domanda 0")
    assert kept[-1]["content"].startswith("risposta 19")


def test_without_a_known_window_the_fixed_limits_apply_unchanged(thread):
    _exchanges(thread, 8)  # 16 messaggi brevi: nessun limite superato
    _, update = _window(thread, window=None)
    update.assert_not_called()
    _exchanges(thread, 3, start=8)  # 22 messaggi > 20
    (_, kept), update = _window(thread, window=None)
    update.assert_called_once()
    assert len(kept) == RECENT_KEEP


def test_without_a_known_window_the_token_budget_applies_too(thread):
    _exchanges(thread, 4, size=4000)  # 8 messaggi da 1.000 token: 8.000 > 6.000
    assert retrieve_memory._estimate_tokens(thread_store.get_history(thread)) > CONTEXT_TOKEN_BUDGET
    _, update = _window(thread, window=None)
    update.assert_called_once()


# --- Autocompattazione spenta ------------------------------------------------------------------------------

@pytest.mark.parametrize("window", [None, 12_000])
def test_with_autocompact_off_nothing_is_ever_folded_automatically(thread, window):
    _exchanges(thread, 20, size=1000)
    runtime_settings.update("memory", {"fields": {"autocompact": False}})
    (summary, kept), update = _window(thread, window=window)
    update.assert_not_called()
    assert summary == "" and len(kept) == 40  # il taglio al budget lo fa il nodo
    assert thread_store.get_summary(thread) == ("", 0) and thread_store.get_compactions(thread) == []


def test_with_autocompact_off_the_prompt_is_cut_to_the_budget_and_the_gauge_can_say_so(thread):
    _exchanges(thread, 20, size=1000)
    runtime_settings.update("memory", {"fields": {"autocompact": False}})
    sess = create_session(thread, task="x")
    sess.context.set_window(12_000)
    token = current_session_var.set(sess)
    try:
        with patch.object(retrieve_memory, "_update_summary") as update, patch.object(facts, "search_facts", return_value=[]):
            context = retrieve_memory_node({"thread_id": thread, "task": "ciao", "mode": "ask"})["memory_context"]
        update.assert_not_called()
        history = sess.context.snapshot()["history"]
    finally:
        current_session_var.reset(token)
        remove_session(thread)
    assert history["autocompact"] is False
    assert history["unsummarized"] == 40 and 0 < history["in_prompt"] < 40
    assert "risposta 19" in context and "domanda 0 " not in context


# --- Budget dei messaggi recenti ---------------------------------------------------------------------------

def test_the_recent_budget_keeps_the_mode_value_without_a_window():
    assert recent_budget(6000, "ask", None, 0.8, 5000) == 6000
    assert recent_budget(1500, "chat", None, 0.8, 1500) == 1500


def test_the_recent_budget_grows_with_the_window_but_stays_under_the_threshold():
    ask = recent_budget(6000, "ask", 57_344, 0.8, 6500)
    assert ask > 6000 and ask <= int(57_344 * 0.8) - 6500
    chat = recent_budget(1500, "chat", 57_344, 0.8, 1500)
    assert 1500 < chat < ask  # la chat resta una finestra più piccola
    assert recent_budget(6000, "ask", 200_000, 0.8, 6500) > ask


def test_a_small_window_keeps_the_current_value_as_the_floor():
    assert recent_budget(6000, "ask", 4096, 0.8, 5000) == 6000
    assert recent_budget(1500, "chat", 2000, 0.9, 1500) == 1500


def test_the_node_uses_the_scaled_budget_of_a_big_window(thread):
    _exchanges(thread, 8, size=1000)  # 16 messaggi da 250 token: 4.000, sotto i 6.000 di ask
    _exchanges(thread, 8, size=1000, start=8)  # 8.000: sopra
    sess = create_session(thread, task="x")
    sess.context.set_window(200_000)
    token = current_session_var.set(sess)
    try:
        with patch.object(retrieve_memory, "_update_summary") as update, patch.object(facts, "search_facts", return_value=[]):
            context = retrieve_memory_node({"thread_id": thread, "task": "ciao", "mode": "ask"})["memory_context"]
    finally:
        current_session_var.reset(token)
        remove_session(thread)
    update.assert_not_called()
    assert "domanda 0 " in context  # con 6.000 token la prima domanda sarebbe fuori


# --- Ripiegamento a pezzi e nota ---------------------------------------------------------------------------

def test_a_history_bigger_than_a_summary_call_can_read_is_folded_in_chunks(thread):
    _exchanges(thread, 20, size=1000)
    calls = []

    def fake(previous, messages, model, tag):
        calls.append((previous, len(messages)))
        return f"riassunto {len(calls)}"

    with patch.object(retrieve_memory, "_update_summary", side_effect=fake):
        summary, covered, done = retrieve_memory._fold(thread, "", 0, thread_store.get_history(thread)[:36], None, 4000, "auto")
    # finestra 4.000, un pezzo legge al massimo metà: 2.000 token, cioè 8 messaggi da 250
    assert len(calls) > 1 and all(n <= 8 for _, n in calls)
    assert calls[1][0] == "riassunto 1"  # ogni pezzo estende il riassunto del precedente
    assert done == 36 and covered == 36 and summary == f"riassunto {len(calls)}"
    assert thread_store.get_summary(thread) == (summary, 36)
    assert len(thread_store.get_compactions(thread)) == 1  # una nota sola per il ripiegamento


def test_a_failing_chunk_keeps_the_progress_and_retries_the_rest_later(thread):
    _exchanges(thread, 20, size=1000)
    answers = iter(["riassunto 1", ""])
    with patch.object(retrieve_memory, "_update_summary", side_effect=lambda *a: next(answers)):
        summary, covered, done = retrieve_memory._fold(thread, "", 0, thread_store.get_history(thread)[:36], None, 4000, "auto")
    assert summary == "riassunto 1" and 0 < done < 36 and covered == done
    assert thread_store.get_summary(thread) == ("riassunto 1", done)


def test_an_automatic_fold_leaves_a_note_with_the_summary_and_the_anchor(thread):
    _exchanges(thread, 20, size=1000)
    (_, _), _ = _window(thread, window=12_000, summarize="il riassunto")
    [note] = thread_store.get_compactions(thread)
    covered = thread_store.get_summary(thread)[1]
    assert note["trigger"] == "auto" and note["folded"] == covered and note["covered"] == covered
    assert note["summary"] == "il riassunto" and note["at"].endswith("Z")
    assert note["after_message_id"] == "a19"  # l'ultimo messaggio salvato quando è successo


def test_the_note_is_not_a_message_and_never_reaches_the_model(thread):
    _exchanges(thread, 20, size=1000)
    before = thread_store.get_history(thread)
    _window(thread, window=12_000)
    assert thread_store.get_compactions(thread)
    assert thread_store.get_history(thread) == before
    assert [m["id"] for m in thread_store.get_thread_messages(thread)] == [m for i in range(20) for m in (f"u{i}", f"a{i}")]


def test_a_fold_that_fails_leaves_no_note(thread):
    _exchanges(thread, 20, size=1000)
    _window(thread, window=12_000, summarize="")
    assert thread_store.get_compactions(thread) == [] and thread_store.get_summary(thread) == ("", 0)


def test_deleting_the_conversation_deletes_its_notes(thread):
    thread_store.add_compaction(thread, "manual", 4, 4, "riassunto")
    thread_store.delete_thread_messages(thread)
    assert thread_store.get_compactions(thread) == []


# --- Compatta ora -----------------------------------------------------------------------------------------

def test_manual_compaction_folds_everything_but_the_last_messages(thread):
    _exchanges(thread, 4)  # 8 messaggi
    with patch.object(retrieve_memory, "_update_summary", return_value="riassunto a mano") as update:
        result = compact_thread(thread, None)
    assert result == {"folded": 4, "covered": 4, "summary": "riassunto a mano", "failed": False}
    assert len(update.call_args.args[1]) == 4 and update.call_args.args[1][0]["content"] == "domanda 0"
    assert thread_store.get_compactions(thread)[0]["trigger"] == "manual"


def test_manual_compaction_extends_the_summary_that_exists(thread):
    _exchanges(thread, 6)
    thread_store.save_summary(thread, "riassunto vecchio", 4, "private")
    with patch.object(retrieve_memory, "_update_summary", return_value="riassunto nuovo") as update:
        result = compact_thread(thread, None)
    assert update.call_args.args[0] == "riassunto vecchio" and len(update.call_args.args[1]) == 4
    assert result["covered"] == 8 and result["folded"] == 4
    assert thread_store.get_summary_sensitivity(thread) == "private"  # l'etichetta del riassunto non scende


def test_manual_compaction_with_nothing_to_fold_calls_no_model(thread):
    _exchanges(thread, 2)
    with patch.object(retrieve_memory, "_update_summary") as update:
        result = compact_thread(thread, None)
    update.assert_not_called()
    assert result["folded"] == 0 and result["failed"] is False and thread_store.get_compactions(thread) == []


def test_manual_compaction_reports_a_model_that_does_not_answer(thread):
    _exchanges(thread, 4)
    with patch.object(retrieve_memory, "_update_summary", return_value=""):
        result = compact_thread(thread, None)
    assert result["folded"] == 0 and result["failed"] is True


# --- La sezione `memory` delle impostazioni -----------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api)


def test_the_memory_section_has_the_defaults_80_percent_and_on(client):
    body = client.get("/v1/settings/memory").json()
    assert body["autocompact"] == {"value": True, "source": "default"}
    assert body["autocompact_threshold"] == {"value": 0.8, "source": "default"}


def test_the_memory_section_saves_and_resets(client):
    body = client.patch("/v1/settings/memory", json={"fields": {"autocompact": False, "autocompact_threshold": 0.9}}).json()
    assert body["autocompact"] == {"value": False, "source": "ui"}
    assert body["autocompact_threshold"] == {"value": 0.9, "source": "ui"}
    from app.memory import context_config
    assert context_config.autocompact_settings() == (False, 0.9)
    reset = client.post("/v1/settings/memory/reset").json()
    assert reset["autocompact"]["value"] is True and reset["autocompact_threshold"]["value"] == 0.8
    assert client.patch("/v1/settings/memory", json={"fields": {"autocompact_threshold": None}}).json()["autocompact_threshold"]["source"] == "default"


@pytest.mark.parametrize("fields", [
    {"autocompact_threshold": 0.49}, {"autocompact_threshold": 0.96}, {"autocompact_threshold": "0.8"},
    {"autocompact_threshold": True}, {"autocompact": "si"}, {"autocompact": 1}, {"boh": 1},
])
def test_the_memory_section_refuses_invalid_values(client, fields):
    assert client.patch("/v1/settings/memory", json={"fields": fields}).status_code == 422


@pytest.mark.parametrize("value", [0.5, 0.95])
def test_the_range_includes_its_ends(client, value):
    assert client.patch("/v1/settings/memory", json={"fields": {"autocompact_threshold": value}}).status_code == 200


def test_the_env_is_the_base_value(monkeypatch):
    from app.core.config import settings
    from app.memory import context_config
    monkeypatch.setattr(settings, "memory_autocompact_threshold", 0.6)
    monkeypatch.setattr(settings, "memory_autocompact", False)
    settings.__pydantic_fields_set__.update({"memory_autocompact_threshold", "memory_autocompact"})
    try:
        assert context_config.autocompact_settings() == (False, 0.6)
        monkeypatch.setattr(settings, "memory_autocompact_threshold", 0.2)  # fuori dall'intervallo: vale il predefinito
        assert context_config.autocompact_settings()[1] == 0.8
    finally:
        settings.__pydantic_fields_set__.difference_update({"memory_autocompact_threshold", "memory_autocompact"})
