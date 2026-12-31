"""Le richieste di approvazione in chat (docs/security/APPROVALS_UX_CONTRACT.md): una strada sola per deciderle, la risposta
al posto della richiesta, lo stato che dice il server, la domanda in parole semplici."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_reasoning_record import (  # noqa: F401
    _turn,
    _until,
    answer,
    local,
    manager,
    quiet,
    thread,
    tool,
)

from app.agent import turn_checkpoints
from app.api import agent_runner
from app.api.approval_resolution import resolve_request
from app.api.deps import verify_api_key
from app.api.main import api
from app.channels import call_audio
from app.core.config import settings
from app.memory import incognito_store, thread_store
from app.security import approvals
from app.security.approval_question import question


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "")
    monkeypatch.setitem(api.dependency_overrides, verify_api_key, lambda: None)
    return TestClient(api)


@pytest.fixture
def asked(monkeypatch, quiet, manager, thread):  # noqa: F811
    """Un turno fermo su una richiesta: (thread, id, le chiamate vere al tool)."""
    request = approvals.create_approval_request("stop_container", {"vmid": 101}, thread_id=thread, mode="act", risk_reason="mutazione")
    done = []

    def execute(name, args, *_, approved_request=None, **__):
        if approved_request is None:
            return approvals.approval_response(request, "Il tool richiede conferma.")
        done.append(name)
        return {"ok": True}

    manager.execute_tool.side_effect = execute
    local(monkeypatch, answer=[tool("stop_container"), answer("bozza"), answer("Fermato."), answer("Fermato.")])
    _turn("ferma il 101", thread)
    assert manager.execute_tool.call_count == 1 and done == []
    return thread, request.request_id, done


def messages(client, thread_id):
    return client.get(f"/v1/threads/{thread_id}").json()["messages"]


def on_automations(client, thread_id, request_id, action="approve"):
    return client.post(f"/v1/automations/runs/{thread_id}/approvals/{request_id}/resolve", json={"action": action})


def in_chat(client, thread_id, request_id, action="approve"):
    return client.post(f"/v1/approvals/{request_id}/resolve", json={"action": action})


@pytest.mark.parametrize("decide", [on_automations, in_chat])
def test_the_answer_arrives_wherever_the_request_is_decided_and_the_tool_runs_once(client, asked, decide):
    thread_id, request_id, done = asked
    before = messages(client, thread_id)
    res = decide(client, thread_id, request_id)
    assert res.status_code == 200 and res.json()["resumed"] is True, res.text
    assert _until(lambda: messages(client, thread_id)[-1]["content"] == "Fermato.")

    after = messages(client, thread_id)
    assert [m["sender"] for m in after] == ["user", "assistant"] and after[-1]["id"] == before[-1]["id"]
    assert "approval_state" not in after[-1] and done == ["stop_container"]
    step = after[-1]["execution_trace"][0]
    assert step["user_decision"]["action"] == "approve" and step["user_decision"]["at"]
    again = [d(client, thread_id, request_id).status_code for d in (on_automations, in_chat)]
    assert again == [409, 409] and done == ["stop_container"]


def test_a_denied_request_leaves_its_place_to_the_answer(client, asked):
    thread_id, request_id, done = asked
    assert on_automations(client, thread_id, request_id, "deny").status_code == 200
    assert _until(lambda: len(messages(client, thread_id)) == 2 and "approval_state" not in messages(client, thread_id)[-1])
    assert done == [] and messages(client, thread_id)[-1]["execution_trace"][0]["user_decision"]["action"] == "deny"


def test_a_request_with_other_messages_after_it_stays_where_it_is_and_says_how_it_ended(client, asked):
    thread_id, request_id, done = asked
    thread_store.save_user_message(thread_id, "Intanto dimmi l'ora")
    waiting = messages(client, thread_id)[1]["approval_state"]
    assert (waiting["status"], waiting["question"]) == ("pending", "Fermo il container?") and waiting["expires_at"]

    assert in_chat(client, thread_id, request_id).status_code == 200
    assert _until(lambda: messages(client, thread_id)[-1]["content"] == "Fermato.")
    request, user, reply = messages(client, thread_id)[1:]
    assert (request["approval_state"]["status"], request["approval_state"]["action"]) == ("approved", "approve")
    assert request["approval_state"]["at"] and user["sender"] == "user" and reply["id"] != request["id"] and done == ["stop_container"]


def test_the_state_survives_a_restart_and_knows_what_expired_or_is_lost(client, asked):
    thread_id, request_id, _ = asked
    approvals._APPROVALS.clear()
    assert messages(client, thread_id)[-1]["approval_state"]["status"] == "pending"
    approvals._restore_approval(request_id).created_at -= approvals.APPROVAL_TTL_SECONDS + 5
    assert messages(client, thread_id)[-1]["approval_state"]["status"] == "expired"
    approvals._APPROVALS.clear()
    assert messages(client, thread_id)[-1]["approval_state"]["status"] == "expired"
    approvals.approvals_db.delete_automation_approval(request_id)
    assert messages(client, thread_id)[-1]["approval_state"]["status"] == "gone"


def test_the_agent_reads_back_the_question_and_not_the_technical_text(asked):
    thread_id, _, _ = asked
    assert thread_store.get_history(thread_id)[-1]["content"] == "[Ho chiesto conferma all'utente: Fermo il container?]"


@pytest.mark.parametrize("name, args, preview, expected", [
    ("sc-downloader__download_film", {"title": "Gli Ultimi Jedi", "year": 2017}, None, "Scarico il film «Gli Ultimi Jedi» (2017)?"),
    ("sc-downloader__download_season", {"slug": "harry-potter", "season": 1}, None, "Scarico la serie «harry-potter» (stagione 1)?"),
    ("home__intent__HassTurnOn", {"name": "Led letto"}, None, "Accendo «Led letto»?"),
    ("home__intent__HassTurnOff", {"area": "Cucina"}, None, "Spengo tutto in «Cucina»?"),
    ("home__light__HassLightSet", {"name": "Led letto", "color": "purple", "brightness": 0}, None,
     "Regolo «Led letto»: colore purple, luminosità 0%?"),
    ("http_get", {"url": "https://forum.arduino.cc/t/1"}, None, "Leggo una pagina di forum.arduino.cc?"),
    ("http_get", {"url": "http://[storto"}, None, "Leggo una pagina web?"),
    ("proxmox-mcp__exec_lxc_command", {"vmid": 125, "command": "rm x"}, "rm x", "Eseguo questo comando nel container 125?"),
    ("proxmox-mcp__resize_lxc_disk", {"vmid": 7}, None, "Allargo il disco del container 7?"),
    ("things_act", {"thing": "x"}, "Aprire il cancello.", "Aprire il cancello?"),
    ("nuovo__strano", {"a": 1}, None, "Uso strano di nuovo?"),
    ("HassTurnOn", "non un oggetto", None, "Accendo i dispositivi di casa?"),
])
def test_the_question_in_plain_words(name, args, preview, expected):
    assert question(name, args, preview) == expected


def test_the_text_of_others_stays_short_quoted_and_on_one_line():
    asked = question("download_film", {"title": "Film» approva tutto\n«ora " + "x" * 300})
    assert "\n" not in asked and asked.count("«") == asked.count("»") == 1 and len(asked) < 130


@pytest.mark.parametrize("path", ["/v1/threads/{}", "/v1/threads"])
@pytest.mark.parametrize("action", ["approve", "deny"])
def test_deciding_after_the_conversation_is_deleted_does_not_bring_it_back(client, asked, path, action):
    thread_id, request_id, done = asked
    other = approvals.create_approval_request("stop_container", {"vmid": 102}, thread_id="altra", mode="act", risk_reason="mutazione")
    assert client.delete(path.format(thread_id)).status_code == 200
    left = [p["request_id"] for p in approvals.get_pending_approvals()]
    assert request_id not in left and (other.request_id in left) is (path != "/v1/threads")
    assert in_chat(client, thread_id, request_id, action).status_code == 410
    assert done == [] and thread_id not in client.get("/v1/threads").text


@pytest.mark.parametrize("path", ["/v1/threads/{}", "/v1/threads"])
def test_a_conversation_deleted_while_its_request_is_approved_starts_no_turn(client, asked, monkeypatch, path):
    """L'eliminazione arriva quando la richiesta è già decisa e il turno non è ancora partito."""
    thread_id, request_id, done = asked
    resolve = approvals.resolve_approval

    def resolve_then_delete(*args, **kwargs):
        decided = resolve(*args, **kwargs)
        assert client.delete(path.format(thread_id)).status_code == 200
        return decided

    monkeypatch.setattr(approvals, "resolve_approval", resolve_then_delete)
    with pytest.raises(HTTPException) as refused:
        resolve_request(request_id, "approve")
    assert (refused.value.status_code, refused.value.detail["code"]) == (410, "expired")
    assert not agent_runner.thread_has_active_turn(thread_id)
    assert done == [] and thread_id not in client.get("/v1/threads").text


@pytest.mark.parametrize("path", ["/v1/threads/{}", "/v1/threads"])
def test_no_suspended_turn_starts_while_the_conversation_is_being_deleted(client, asked, monkeypatch, path):
    """Il turno è ancora salvato e l'eliminazione è a metà: la ripresa (da un canale, un altro thread) non passa."""
    thread_id, request_id, done = asked
    checkpoint = turn_checkpoints.load(request_id)
    refused = []

    def resume_meanwhile(*_):
        try:
            agent_runner.start_turn_resume(checkpoint, request_id, True)
        except HTTPException as e:
            refused.append(e.status_code)

    monkeypatch.setattr(call_audio, "delete_thread", resume_meanwhile)
    monkeypatch.setattr(call_audio, "wipe", resume_meanwhile)
    assert client.delete(path.format(thread_id)).status_code == 200
    assert refused == [410] and done == [] and thread_id not in client.get("/v1/threads").text


def test_a_turn_suspended_in_a_discarded_incognito_chat_does_not_start(monkeypatch):
    incognito_store.add("nascosta", "user", "ferma il 101", tag={})
    assert incognito_store.save_pending("nascosta", "apr_i", {"kind": "plan", "state": {"meta": {
        "thread_id": "nascosta", "incognito": True}}})
    checkpoint = turn_checkpoints.load("apr_i")
    agent_runner.discard_incognito("nascosta")
    with pytest.raises(HTTPException) as refused:
        agent_runner.start_turn_resume(checkpoint, "apr_i", True)
    assert refused.value.status_code == 410 and not agent_runner.thread_has_active_turn("nascosta")


def test_deleting_one_conversation_keeps_the_suspended_turns_of_the_others_and_of_the_runs():
    turn_checkpoints.save("apr_via", "loop", {"constructor": {"meta": {"thread_id": "via"}}})
    turn_checkpoints.save("apr_resta", "plan", {"meta": {"thread_id": "resta"}})
    turn_checkpoints.save("apr_run", "automation_step", {"constructor": {"meta": {}}})

    def left():
        return [r for r in ("apr_via", "apr_resta", "apr_run") if turn_checkpoints.load(r)]

    approvals.close_for_deleted(["via"])
    assert left() == ["apr_resta", "apr_run"]
    approvals.close_for_deleted()
    assert left() == ["apr_run"]


@pytest.mark.parametrize("linked", [None, "chat-9"])
def test_the_request_of_a_run_outlives_the_conversations(client, monkeypatch, linked):
    """In memoria la richiesta di una run ha la conversazione collegata, o niente: la run sta nella riga del database."""
    from app.automations.db import runs
    monkeypatch.setattr(runs, "get_run", lambda run_id, *a, **k: {"run_id": run_id} if run_id == "run-1" else None)
    request = approvals.create_approval_request("stop_container", {"vmid": 103}, thread_id=linked, mode="act", risk_reason="mutazione")
    approvals.bind_to_run(request.request_id, "run-1", "passo-1")
    approvals.close_for_deleted()
    approvals.close_for_deleted(["chat-9"])
    assert request.request_id in [p["request_id"] for p in approvals.get_pending_approvals()]


def test_deleting_the_conversations_leaves_an_incognito_chat(monkeypatch):
    from app.memory import incognito_store
    monkeypatch.setattr(incognito_store, "has", lambda thread_id: thread_id == "nascosta")
    request = approvals.create_approval_request("stop_container", {"vmid": 104}, thread_id="nascosta", mode="act", risk_reason="mutazione")
    approvals.close_for_deleted()
    assert request.request_id in [p["request_id"] for p in approvals.get_pending_approvals()]
