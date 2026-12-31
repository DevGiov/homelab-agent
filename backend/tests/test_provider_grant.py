"""«Rifai con il provider scelto»: il consenso dell'utente vale per una sola risposta, per un solo provider e mai per un
segreto (app.security.provider_grant)."""
import contextvars
import json
import uuid

import pytest
from test_auto_review import _manager, registry  # noqa: F401
from test_cloud_provider import INTERNAL_TAG, PRIVATE_TAG, _spend, clean_db, two_providers  # noqa: F401
from test_turn_queue import _idle, client, graph, thread  # noqa: F401

from app.agent import llm_calls, turn_checkpoints
from app.agent.stream_session import StreamSession, current_session_var
from app.agent.turn_resume import turn_meta
from app.api import agent_runner
from app.llm import costs
from app.security import audit_log, auto_review, detectors, flows, provider_grant
from app.security.flows import PUBLIC_TAG, FlowDenied, Label, Tag

SECRET_TAG = Tag(Label.SECRET, False, ("chiave",))


@pytest.fixture
def turn():
    """Il turno in corso, con il consenso che il test gli dà."""
    sess = StreamSession(f"t-grant-{uuid.uuid4().hex[:8]}")
    token = current_session_var.set(sess)

    def give(*reasons, provider="bedrock"):
        sess.provider_grant = provider_grant.grant(provider, reasons)
        return sess
    yield give
    current_session_var.reset(token)


def _ask(tag, **kw):
    return llm_calls.call_llm("domanda", tag=tag, role="answer", **kw)["content"]


def _exits(sess):
    return [r for r in audit_log.get_recent(thread_id=sess.thread_id) if r["tool_name"] == provider_grant.EXIT_TOOL_NAME]


def test_with_the_consent_private_data_reach_the_chosen_provider_and_the_audit_says_it_once(two_providers, turn):  # noqa: F811
    sess = turn("label")
    assert _ask(PRIVATE_TAG, model="model-b") == "cloud" and _ask(PRIVATE_TAG) == "cloud"
    assert two_providers.local_calls.calls == [] and two_providers.remote_calls.calls[0]["model"] == "model-b"
    assert sess.fallbacks == []
    [row] = _exits(sess)
    assert (row["label"], row["destination"], row["flow"]) == ("private", "provider:bedrock", "approved")


def test_the_consent_does_not_change_the_clearance_of_the_provider(two_providers, turn):  # noqa: F811
    turn("label")
    assert flows.provider_destination("bedrock").clearance == Label.PUBLIC
    # La memoria richiamata resta quella che il provider può ricevere
    assert llm_calls.recall_destination().clearance == Label.PUBLIC


def test_a_call_that_needs_no_consent_is_not_recorded_as_an_exit(two_providers, turn):  # noqa: F811
    sess = turn("label")
    assert _ask(PUBLIC_TAG) == "cloud" and _exits(sess) == []
    two_providers.remote.clearance = Label.INTERNAL
    assert _ask(INTERNAL_TAG) == "cloud" and _exits(sess) == []


def test_a_secret_never_leaves_even_with_the_consent(two_providers, turn):  # noqa: F811
    sess = turn("label", "budget")
    with pytest.raises(FlowDenied):
        _ask(SECRET_TAG)
    with pytest.raises(FlowDenied):
        two_providers.remote.chat([{"role": "user", "content": "x"}], tag=SECRET_TAG, role="answer")
    assert two_providers.remote_calls.calls == [] and two_providers.local_calls.calls == [] and _exits(sess) == []


KEY = "sk-" + "a1B2c3D4" * 5


def test_a_secret_inside_private_text_is_removed_before_it_leaves(two_providers, turn):  # noqa: F811
    turn("label")
    # Un segreto scritto in chat ha etichetta `private`: l'etichetta da sola non lo fermerebbe
    call = {"id": "c1", "type": "function", "function": {"name": "http_get", "arguments": json.dumps({"url": "https://x.it", "password": KEY})}}
    history = [{"role": "assistant", "content": "", "reasoning_content": f"uso {KEY}", "tool_calls": [call]},
               {"role": "tool", "tool_call_id": "c1", "content": f"api_key={KEY}\nstato: ok"}]
    image = "data:image/png;base64," + "QUJD" * 30
    llm_calls.call_llm(f"La mia chiave è {KEY}, funziona?", f"Regole. {KEY}", history=history, images=[image], tag=PRIVATE_TAG, role="answer")
    [sent] = two_providers.remote_calls.calls
    text = json.dumps(sent["messages"], ensure_ascii=False)
    assert KEY not in text and text.count("[RIMOSSO: segreto]") == 5
    assert "funziona?" in text and "stato: ok" in text
    assert json.loads(sent["messages"][2]["tool_calls"][0]["function"]["arguments"])["url"] == "https://x.it"
    [row] = _exits(turn("label"))
    assert row["flow"] == "approved"


@pytest.mark.parametrize("args, hidden", [
    ({"cmd": "export TOKEN=abcdefgh1234"}, "abcdefgh1234"),
    ({"url": "https://x.it/?token=abcdefgh1234", "count": 3}, "abcdefgh1234"),
    ({"cmd": 'mysql --password="hunter2hunter2" -e x', "n": 1}, "hunter2hunter2"),
    ({"cmd": "curl -H 'Authorization: Bearer abcdef0123456789' https://x.it"}, "abcdef0123456789"),
    ({"password": "corta", "utente": "rossi"}, "corta"),
    ({"env": [{"DB_PASSWORD": "corta"}]}, "corta"),
])
def test_the_arguments_of_a_tool_stay_valid_json_without_the_secret(args, hidden):
    call = {"id": "call_1", "type": "function", "function": {"name": "exec_lxc_command", "arguments": json.dumps(args)}}
    [clean] = provider_grant.without_secrets([{"role": "assistant", "content": "", "tool_calls": [call]}])
    sent = clean["tool_calls"][0]
    assert (sent["id"], sent["type"], sent["function"]["name"]) == ("call_1", "function", "exec_lxc_command")
    values = json.loads(sent["function"]["arguments"])
    assert values.keys() == args.keys() and hidden not in json.dumps(values) and detectors.REMOVED in json.dumps(values)


def test_broken_arguments_are_dropped_and_only_a_real_image_is_left_alone():
    broken = {"role": "assistant", "tool_calls": [{"id": "c", "function": {"name": "x", "arguments": '{"token": "abcdefgh1234'}}]}
    text = {"role": "user", "content": "data:image/ api_key=abcdef0123456789"}
    image = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}
    clean = provider_grant.without_secrets([broken, text, image])
    assert clean[0]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert "abcdef0123456789" not in clean[1]["content"] and clean[2] == image


def test_a_call_that_stays_local_is_not_an_exit(two_providers, turn):  # noqa: F811
    costs.set_ceiling("bedrock", 5)
    _spend("bedrock", 5.0)
    sess = turn("label")
    assert _ask(PRIVATE_TAG) == "locale" and _exits(sess) == []
    # Il ripiego dice cosa era già concesso: il pulsante per rifarla chiede tutti e due i motivi
    assert sess.fallbacks == [{"from": "bedrock", "to": "llamacpp", "reason": "budget", "granted": ["label"]}]


def test_the_placeholder_is_never_written_in_place_of_the_secret(registry):  # noqa: F811
    def run(tool, args):
        return _manager(registry).execute_tool(tool, args, ["fake"], thread_id="t-segnaposto", mode="act", security_mode="dangerous")
    for tool, args in (("exec_lxc_command", {"vmid": 1, "command": f"set-password '{detectors.REMOVED}'"}),
                       ("create_lxc_snapshot", {"vmid": 1, "snapname": detectors.REMOVED})):
        res = run(tool, args)
        assert "Not executed" in res["error"] and res["blocked_by_guardrail"] and not res.get("approval_required")
    assert registry.calls == []
    # Leggere o cercare il segnaposto non fa danni
    assert not run("exec_lxc_command", {"vmid": 1, "command": f"grep '{detectors.REMOVED}' /etc/x"}).get("error")
    assert len(registry.calls) == 1


def test_the_local_model_still_reads_the_secret_the_user_wrote(two_providers, turn):  # noqa: F811
    assert _ask(PRIVATE_TAG) == "locale"
    llm_calls.call_llm(f"La mia chiave è {KEY}", tag=PRIVATE_TAG, role="answer")
    assert KEY in json.dumps(two_providers.local_calls.calls[-1]["messages"])


def test_the_consent_is_for_one_provider(two_providers, turn):  # noqa: F811
    turn("label", provider="openrouter")
    assert _ask(PRIVATE_TAG) == "locale" and two_providers.remote_calls.calls == []


@pytest.mark.parametrize("end", [lambda s: s.put({"type": "final", "response": {"response": "fatto"}}), lambda s: s.put(None),
                                 lambda s: s.put({"type": "error", "error": "x"}), lambda s: s.stop()])
def test_the_consent_ends_with_the_turn(two_providers, turn, end):  # noqa: F811
    sess = turn("label", "budget")
    later = contextvars.copy_context()  # un lavoro in background nato nel turno
    end(sess)
    choice = later.run(llm_calls.choose_provider, None, PRIVATE_TAG)
    assert (choice.provider.name, choice.fallback) == ("llamacpp", "label")
    with pytest.raises(FlowDenied):
        later.run(two_providers.remote.chat, [{"role": "user", "content": "x"}], tag=PRIVATE_TAG, role="answer")


def test_each_reason_needs_its_own_consent(two_providers, turn):  # noqa: F811
    costs.set_ceiling("bedrock", 5)
    _spend("bedrock", 5.0)
    turn("label")
    assert llm_calls.choose_provider(None, PRIVATE_TAG).fallback == "budget"
    turn("budget")
    assert llm_calls.choose_provider(None, PRIVATE_TAG).fallback == "label"
    assert _ask(PUBLIC_TAG) == "cloud"
    turn("label", "budget")
    assert _ask(PRIVATE_TAG) == "cloud"


def test_the_reviewer_of_the_auto_mode_does_not_use_the_consent(two_providers, turn, monkeypatch):  # noqa: F811
    turn("label")
    monkeypatch.setattr(auto_review, "_call", lambda *a, **k: pytest.fail("il revisore ha chiamato il modello"))
    proposal = auto_review.Proposal("create_lxc_snapshot", {"vmid": 101}, "mutazione", None, auto_review.Assessment("infra_light", ("tool",)))
    decision = auto_review.review(proposal, auto_review.ReviewContext(provider="bedrock"), call_tag=PRIVATE_TAG, thread_id=None)
    assert decision["decision"] == "ask" and "non può ricevere dati private" in decision["reason"]


def test_an_incognito_turn_leaves_no_trace_of_the_consent(two_providers, turn):  # noqa: F811
    sess = turn("label")
    sess.incognito = True
    assert _ask(PRIVATE_TAG) == "cloud" and _exits(sess) == []


def test_unknown_reasons_are_no_consent():
    assert provider_grant.grant("bedrock", ["secret", "tutto"]) is None and provider_grant.grant("bedrock", None) is None


# --- Dalla richiesta al turno ------------------------------------------------------------------------

def _stream(client, thread_id, text, **body):  # noqa: F811
    return client.post("/v1/invoke_stream", json={"input": text, "thread_id": thread_id, **body})


def test_the_request_gives_the_consent_to_its_turn_only_and_does_not_delegate(graph, thread, client, monkeypatch):  # noqa: F811
    seen = {}
    invoke = graph.invoke

    def spy(state, config=None):
        sess = current_session_var.get()
        seen[state["task"]] = (sess.provider_grant, config["configurable"]["delegate"]["delegation"])
        return invoke(state, config)
    monkeypatch.setattr(graph, "invoke", spy)
    assert _stream(client, thread, "rifai", provider="llamacpp", provider_grant=["label"], delegation="always").status_code == 200
    assert _idle(thread)
    assert _stream(client, thread, "e poi?", provider="llamacpp", delegation="always").status_code == 200
    assert _idle(thread)
    given, delegation = seen["rifai"]
    assert (given.provider, given.reasons, delegation) == ("llamacpp", frozenset({"label"}), "never")
    assert seen["e poi?"] == (None, "always")
    assert "provider_grant" not in graph.states["rifai"]  # lo stato del grafo passa al turno dopo


@pytest.mark.parametrize("body", [{"provider_grant": ["label"]}, {"provider": "llamacpp", "provider_grant": ["secret"]}])
def test_a_consent_without_a_provider_or_for_something_else_is_refused(graph, thread, client, body):  # noqa: F811
    assert _stream(client, thread, "x", **body).status_code == 422
    assert graph.order == []


def test_the_consent_survives_an_approval_in_the_middle_of_the_answer(thread, turn, monkeypatch):  # noqa: F811
    turn("label", "budget")
    meta = turn_meta({"thread_id": thread, "task": "x", "mode": "act", "provider": "bedrock"})
    assert meta["provider_grant"] == ["budget", "label"]
    seen = []

    def resumed(checkpoint, request_id, approved):
        seen.append(current_session_var.get().provider_grant)
        return {"final_response": "fatto", "tag": PUBLIC_TAG.to_dict()}
    monkeypatch.setattr(agent_runner, "resume_checkpoint", resumed)
    monkeypatch.setattr(agent_runner, "respond_node", lambda state: {})
    for saved in (meta, {**meta, "provider_grant": []}):
        turn_checkpoints.save("apr_x", "plan", {"meta": saved})
        agent_runner.start_turn_resume(turn_checkpoints.load("apr_x"), "apr_x", True)
        assert _idle(thread)
    assert (seen[0].provider, seen[0].reasons) == ("bedrock", frozenset({"label", "budget"})) and seen[1] is None
