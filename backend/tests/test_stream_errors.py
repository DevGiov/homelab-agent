"""Il server che fallisce a metà di una risposta in streaming: l'evento di errore (o lo stream troncato) non è una
risposta, si riprova una volta solo se l'utente non ha visto testo, e il testo già mostrato resta. Nessuna rete:
httpx.MockTransport."""
import json
import logging
import queue
from unittest.mock import MagicMock, patch

import httpx
import pytest
from pydantic import BaseModel

from app.agent import llm_calls, mode_router
from app.agent.agent_loop import run_agent_loop
from app.agent.llm_calls import LLMCallFailed, agent_loop_llm_fns, stream_queue
from app.agent.nodes.chat import chat_graph_node
from app.agent.nodes.plan import plan_graph_node
from app.agent.stream_session import StreamSession, current_session_var
from app.llm import llm_errors, providers
from app.llm.providers import STOP_STREAM, OpenAICompatProvider, fallback_provider_name
from app.security.flows import PUBLIC_TAG

SECRET = "TESTO-DEL-SERVER"  # il messaggio d'errore del server può citare il testo generato
ERROR = {"error": {"message": f"internal error {SECRET}", "type": "server_error", "code": 500}}
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


class Heard(BaseModel):
    ok: bool


def delta(**fields):
    return {"choices": [{"delta": fields}]}


def finish(reason="stop"):
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def timings(prompt, predicted):
    return {"prompt_n": prompt, "predicted_n": predicted, "predicted_per_second": 10.0, "cache_n": 0}


def tool_delta(arguments):
    return delta(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "list_containers", "arguments": arguments}}])


class Body(httpx.SyncByteStream):
    """Lo stream riga per riga; `fail`: l'eccezione con cui si interrompe invece di chiudersi."""

    def __init__(self, chunks, done, fail=None, hook=None):
        self.chunks, self.done, self.fail, self.hook = chunks, done, fail, hook

    def __iter__(self):
        for chunk in self.chunks:
            if self.hook:
                self.hook(chunk)
            yield f"data: {json.dumps(chunk)}\n\n".encode()
        if self.fail:
            raise self.fail
        if self.done:
            yield b"data: [DONE]\n\n"


def sse(*chunks, done=True, fail=None, hook=None):
    return httpx.Response(200, stream=Body(chunks, done, fail, hook), headers={"content-type": "text/event-stream"})


def broken(*chunks):
    """Come llama.cpp: l'evento di errore, poi lo stream si chiude senza `[DONE]`."""
    return sse(*chunks, ERROR, done=False)


def good(text="bene"):
    return sse(delta(content=text), finish())


class Server:
    """Un server finto dietro un provider vero: a ogni richiesta la risposta successiva (l'ultima si ripete)."""

    def __init__(self, monkeypatch, *answers, **provider_args):
        self.bodies = []
        self.answers = list(answers)
        real_client = httpx.Client
        transport = httpx.MockTransport(self._handle)
        monkeypatch.setattr(providers.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
        # Il nome del provider di ripiego: nessun dirottamento per etichetta o tetto
        self.provider = OpenAICompatProvider("http://llm.invalid/v1", "model-a", name=fallback_provider_name(), **provider_args)
        monkeypatch.setattr(self.provider, "_prepare", lambda model: None)

    def _handle(self, request):
        self.bodies.append(json.loads(request.content))
        if len(self.answers) > 1:
            return self.answers.pop(0)
        last = self.answers[0]  # una risposta nuova sullo stesso stream, che si può rileggere
        return httpx.Response(last.status_code, stream=last.stream, headers=last.headers)

    def chat(self, **kwargs):
        kwargs.setdefault("role", "answer")
        return self.provider.chat([{"role": "user", "content": "DOMANDA-PRIVATA"}], tag=PUBLIC_TAG, **kwargs)


@pytest.fixture
def records(monkeypatch):
    calls = []
    monkeypatch.setattr(providers, "record_llm_call", lambda **kw: calls.append(kw))
    return calls


@pytest.fixture
def session():
    sess = StreamSession("t-stream-errors")
    stream_token = stream_queue.set(sess)
    session_token = current_session_var.set(sess)
    yield sess
    stream_queue.reset(stream_token)
    current_session_var.reset(session_token)


def events_of(sub):
    events = []
    while not sub.empty():
        events.append(sub.get_nowait())
    return events


def shown(events):
    return [e["delta"] for e in events if e["type"] == "content"]


# --- l'evento di errore è un fallimento ----------------------------------------------------------------

@pytest.mark.parametrize("chunks", [
    [ERROR],
    [{"error": f"boom {SECRET}"}],
    [{"error": {"message": "x"}, "choices": [{"delta": {"content": ""}, "finish_reason": "error"}]}],
    [{"error": {"message": "x", "code": "server_error"}, "choices": []}],
    [finish("error")],
], ids=["object", "string", "with-choices", "string-code", "finish-reason-only"])
def test_an_error_event_fails_the_call(monkeypatch, chunks):
    # Anche con `[DONE]` in fondo, e su un motore che non è llama.cpp
    server = Server(monkeypatch, sse(delta(content="mezza rispo"), *chunks, delta(content=" scartato")), llama_cpp=False)
    res = server.chat(stream_callback=lambda ev: None)
    assert res["error"].startswith("errore del server durante la risposta")
    assert res["error_kind"] == llm_errors.SERVER_ERROR
    assert res["content"] == "" and res["partial_content"] == "mezza rispo"
    assert SECRET not in res["error"]
    assert len(server.bodies) == 1  # testo già mostrato: nessun nuovo tentativo


def test_the_reason_keeps_only_the_labels_of_the_error():
    assert llm_errors.stream_error(ERROR["error"])[0] == "errore del server durante la risposta (server_error 500)"
    assert llm_errors.stream_error({"type": "testo libero con spazi", "code": None})[0] == "errore del server durante la risposta"


@pytest.mark.parametrize("code, kind", [(400, None), (429, llm_errors.OVERLOADED), ("429", llm_errors.OVERLOADED),
                                        (500, llm_errors.SERVER_ERROR), (None, llm_errors.SERVER_ERROR)])
def test_a_request_error_in_the_stream_is_not_repeated(monkeypatch, code, kind):
    server = Server(monkeypatch, sse({"error": {"message": "x", "code": code}}, done=False))
    res = server.chat()
    assert res["error_kind"] == kind
    assert len(server.bodies) == (2 if kind == llm_errors.SERVER_ERROR else 1)


# --- lo stream troncato ----------------------------------------------------------------------------------

def test_a_local_stream_closed_without_an_ending_is_not_an_answer(monkeypatch):
    server = Server(monkeypatch, sse(delta(content="mezza"), done=False))
    res = server.chat()
    assert res["error_kind"] == llm_errors.SERVER_ERROR and "prima della fine" in res["error"]
    assert res["content"] == "" and len(server.bodies) == 2


@pytest.mark.parametrize("answer", [
    lambda: sse(delta(content="intera"), finish(), done=False),
    lambda: sse(delta(content="intera"), finish("length"), {"choices": [], "usage": {"prompt_tokens": 1}}, done=False),
    lambda: sse(delta(content="intera")),
], ids=["finish-reason", "length-and-usage", "done-only"])
def test_either_ending_is_enough(monkeypatch, answer):
    res = Server(monkeypatch, answer()).chat()
    assert res["content"] == "intera" and "error" not in res


def test_another_engine_closing_without_an_ending_is_left_as_it_was(monkeypatch):
    res = Server(monkeypatch, sse(delta(content="intera"), done=False), llama_cpp=False).chat()
    assert res["content"] == "intera" and "error" not in res


# --- il nuovo tentativo ----------------------------------------------------------------------------------

@pytest.mark.parametrize("structured", [{"json_schema": SCHEMA}, {"json_mode": True}])
def test_a_structured_call_is_repeated_once_without_the_response_format(monkeypatch, structured):
    server = Server(monkeypatch, broken(delta(content='{"ok"')), good('{"ok": true}'))
    res = server.chat(**structured)
    assert res["content"] == '{"ok": true}' and "error" not in res and res["server_retry"] is True
    first, second = server.bodies
    assert "response_format" in first and "response_format" not in second
    assert {k: v for k, v in first.items() if k != "response_format"} == second


def test_an_answer_nobody_saw_is_repeated_as_it_was(monkeypatch):
    server = Server(monkeypatch, broken(delta(content="mezza")), good("intera"))
    res = server.chat()
    assert res["content"] == "intera" and "partial_content" not in res
    assert server.bodies[0] == server.bodies[1]


def test_reasoning_alone_is_repeated_and_the_two_are_kept_apart(monkeypatch):
    server = Server(monkeypatch, broken(delta(reasoning_content="penso")),
                    sse(delta(reasoning_content="ripenso"), delta(content="ok"), finish()))
    events = []
    res = server.chat(stream_callback=events.append)
    assert res["content"] == "ok" and res["reasoning_content"] == "ripenso"
    assert [e["delta"] for e in events if e["type"] == "reasoning"] == ["penso", "\n\n", "ripenso"]


def test_text_already_shown_is_not_repeated_and_the_cut_tool_call_is_dropped(monkeypatch):
    server = Server(monkeypatch, broken(delta(content="Controllo."), tool_delta('{"vm')), good())
    events = []
    res = server.chat(stream_callback=events.append, tools=[{"type": "function", "function": {"name": "list_containers"}}])
    assert len(server.bodies) == 1
    assert res["partial_content"] == "Controllo." and res["content"] == "" and "tool_calls" not in res
    assert shown(events) == ["Controllo."]


def test_a_cut_tool_call_with_nothing_shown_is_asked_again(monkeypatch):
    server = Server(monkeypatch, broken(tool_delta('{"vm')), sse(tool_delta("{}"), finish("tool_calls")))
    res = server.chat(tools=[{"type": "function", "function": {"name": "list_containers"}}], stream_callback=lambda ev: None)
    assert res["tool_calls"][0]["arguments"] == "{}" and len(server.bodies) == 2


def test_a_held_back_tag_start_is_not_shown_and_does_not_stop_the_retry(monkeypatch):
    server = Server(monkeypatch, broken(delta(content="<thi")), good())
    events = []
    res = server.chat(stream_callback=events.append)
    assert shown(events) == ["bene"] and res["content"] == "bene"


def test_blank_text_does_not_count_as_shown(monkeypatch):
    # Dopo un ragionamento anche le righe vuote passano alla callback
    server = Server(monkeypatch, broken(delta(reasoning_content="penso"), delta(content="\n\n")), good())
    assert server.chat(stream_callback=lambda ev: None)["content"] == "bene" and len(server.bodies) == 2


@pytest.mark.parametrize("structured", [{}, {"json_schema": SCHEMA}])
def test_never_more_than_one_extra_attempt(monkeypatch, structured):
    server = Server(monkeypatch, broken(), broken(), good())
    res = server.chat(**structured)
    assert len(server.bodies) == 2
    assert res["error_kind"] == llm_errors.SERVER_ERROR and res["content"] == "" and res["server_retry"] is True


@pytest.mark.parametrize("answer", [
    lambda: sse(delta(content="x"), done=False, fail=httpx.ReadTimeout("t")),
    lambda: sse(done=False, fail=httpx.ReadError("rotto")),
    lambda: sse(done=False, fail=httpx.RemoteProtocolError("chiuso")),
    lambda: httpx.Response(500, json=ERROR),
], ids=["timeout", "read-error", "connection-closed", "http-500"])
def test_timeouts_connection_problems_and_http_errors_are_not_repeated(monkeypatch, answer):
    server = Server(monkeypatch, answer())
    res = server.chat()
    assert res["error"] and res["error_kind"] != llm_errors.SERVER_ERROR and len(server.bodies) == 1


# --- metriche e log --------------------------------------------------------------------------------------

def test_both_attempts_are_counted(monkeypatch, records, session):
    server = Server(monkeypatch,
                    broken({**delta(reasoning_content="r"), "timings": timings(100, 3)}),
                    sse({**delta(content="ok"), "timings": timings(100, 5)}, finish()))
    server.chat(fallback="label", json_schema=SCHEMA)
    assert [(r["prompt_tokens"], r["completion_tokens"]) for r in records] == [(100, 3), (100, 5)]
    assert records[0]["error"].startswith("errore del server") and records[1]["error"] is None
    # Il ripiego scelto prima della chiamata vale per tutti e due
    assert [r["fallback"] for r in records] == ["label", "label"]
    assert session.completion_tokens == 8 and session.prompt_tokens == 200


def test_the_log_says_model_and_phase_without_any_text(monkeypatch, caplog):
    server = Server(monkeypatch, broken(delta(content="RISPOSTA-PRIVATA")), broken())
    with caplog.at_level(logging.INFO):
        server.chat(role="route", json_mode=True)
    lines = [r.getMessage() for r in caplog.records if "stream fallito" in r.getMessage()]
    assert len(lines) == 2 and all("'model-a'" in line and "'route'" in line for line in lines)
    assert "senza response_format" in lines[0]
    assert not any(secret in caplog.text for secret in (SECRET, "RISPOSTA-PRIVATA", "DOMANDA-PRIVATA"))


# --- lo stop ----------------------------------------------------------------------------------------------

def test_a_stop_between_the_attempts_is_honoured_and_is_not_an_error(monkeypatch, records, session):
    server = Server(monkeypatch, broken(), good())

    def stop_on_metrics(event):  # le metriche arrivano a stream già letto, prima del nuovo tentativo
        if event["type"] == "metrics":
            session.stop()

    res = server.chat(stream_callback=stop_on_metrics)
    assert len(server.bodies) == 1 and "error" not in res and res["content"] == ""
    assert len(records) == 1 and records[0]["error"]


def test_a_stop_during_the_second_attempt_is_not_an_error(monkeypatch, session):
    second = sse(delta(content="uno"), delta(content="due"), done=False,
                 hook=lambda c: c["choices"][0]["delta"]["content"] == "due" and session.stop())
    server = Server(monkeypatch, broken(), second)
    res = server.chat(stream_callback=lambda ev: None)
    assert len(server.bodies) == 2 and res["content"] == "uno" and "error" not in res


def test_an_error_event_after_a_stop_is_not_an_error(monkeypatch, session):
    def stop_at_the_error(chunk):
        if "error" in chunk:
            session.stop()

    server = Server(monkeypatch, sse(delta(content="uno"), ERROR, done=False, hook=stop_at_the_error))
    # La riga dell'errore arriva quando lo stop è già scattato: lo stream si lascia lì
    res = server.chat(stream_callback=lambda ev: None)
    assert res["content"] == "uno" and "error" not in res


def test_a_stop_while_the_error_is_being_read_is_not_an_error(monkeypatch, session):
    last = {"error": {"message": "x"}, "choices": [{"delta": {"content": "due"}, "finish_reason": "error"}]}
    server = Server(monkeypatch, sse(delta(content="uno "), last, done=False))
    res = server.chat(stream_callback=lambda ev: ev.get("delta") == "due" and session.stop())
    assert res["content"] == "uno due" and "error" not in res


def test_a_stop_while_the_callback_reads_the_last_text_is_not_a_truncation(monkeypatch, session):
    server = Server(monkeypatch, sse(delta(content="uno"), done=False))
    res = server.chat(stream_callback=lambda ev: ev["type"] == "content" and session.stop())
    assert res["content"] == "uno" and "error" not in res


def test_a_draft_cut_by_the_caller_is_not_a_truncation(monkeypatch):
    server = Server(monkeypatch, sse(delta(content="bozza"), ERROR, done=False))
    res = server.chat(stream_callback=lambda ev: STOP_STREAM if ev["type"] == "content" else None)
    assert res["cut"] is True and res["content"] == "bozza" and "error" not in res and len(server.bodies) == 1


# --- chi chiama -------------------------------------------------------------------------------------------

def use(server):
    return patch("app.agent.llm_calls.get_provider", return_value=server.provider)


@pytest.mark.parametrize("mode, repeated", [("reasoning_only", True), ("none", True), ("all", False), ("content_only", False)])
def test_only_text_that_reaches_the_user_counts_as_shown(monkeypatch, session, mode, repeated):
    server = Server(monkeypatch, broken(delta(content="mezza")), good())
    with use(server):
        res = llm_calls.call_llm("x", stream_mode=mode, tag=PUBLIC_TAG, role="answer")
    assert len(server.bodies) == (2 if repeated else 1)
    assert res.get("partial_content") == (None if repeated else "mezza")


def test_text_hidden_from_the_user_is_not_kept_after_two_failures(monkeypatch, session):
    server = Server(monkeypatch, broken(delta(content="bozza")))
    with use(server):
        res = llm_calls.call_llm("x", stream_mode="reasoning_only", tag=PUBLIC_TAG, role="answer")
    assert res["error"] and "partial_content" not in res


def test_text_shown_by_the_second_attempt_is_kept(monkeypatch, session, manager):
    server = Server(monkeypatch, broken(), broken(delta(content="Al secondo")))
    res = turn(server)
    assert res["final_response"].startswith("Al secondo\n\nIl modello") and len(server.bodies) == 2


def test_the_draft_limit_counts_the_new_attempt_alone(monkeypatch, session):
    server = Server(monkeypatch, broken(delta(content="quindici caratt")), good("dieci car."))
    with use(server):
        res = llm_calls.call_llm("x", stream_mode="reasoning_only", draft_limit=20, tag=PUBLIC_TAG, role="answer")
    assert res["content"] == "dieci car." and "cut" not in res


def structured(server, **kwargs):
    with use(server):
        return llm_calls.call_llm_structured("x", "y", Heard, tag=PUBLIC_TAG, role="hearing", reasoning_phase=None, **kwargs)


def test_a_structured_output_survives_one_server_error(monkeypatch):
    server = Server(monkeypatch, broken(), good('{"ok": true}'))
    assert structured(server, max_retries=1).ok is True
    assert ["response_format" in b for b in server.bodies] == [True, False]


def test_a_structured_output_fails_after_the_second_server_error(monkeypatch):
    server = Server(monkeypatch, broken())
    with pytest.raises(LLMCallFailed) as failed:
        structured(server, max_retries=3)
    assert failed.value.kind == llm_errors.SERVER_ERROR and len(server.bodies) == 2


def test_the_next_validation_attempts_do_without_the_grammar_that_failed(monkeypatch):
    server = Server(monkeypatch, broken(), good("non è JSON"), good('{"ok": true}'))
    assert structured(server, max_retries=2).ok is True
    assert ["response_format" in b for b in server.bodies] == [True, False, False]


def test_the_router_falls_back_after_the_second_failure(monkeypatch):
    # Senza il fallimento, il JSON a metà verrebbe recuperato come decisione
    server = Server(monkeypatch, broken(delta(content='{"mode": "plan", ')))
    with patch.object(mode_router, "get_provider", return_value=server.provider):
        assert mode_router._ask_router_model("s", "u", None, PUBLIC_TAG) is None
    assert len(server.bodies) == 2


TOOLS = [{"name": "list_containers", "description": "elenco", "parameters": {"type": "object", "properties": {}}}]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    mgr.execute_tool.return_value = {"containers": [101]}
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def turn(server, **kwargs):
    with use(server):
        return run_agent_loop("elenca", "act", meta={"reasoning": {"choice": "off"}}, **agent_loop_llm_fns("model-a", None), **kwargs)


def test_a_native_step_that_showed_text_keeps_it_and_does_not_run_the_cut_call(monkeypatch, session, manager):
    server = Server(monkeypatch, broken(delta(content="Controllo subito."), tool_delta("{}")), good())
    sub, _ = session.attach(always=True)
    res = turn(server)
    assert res["final_response"].startswith("Controllo subito.\n\nIl modello non ha completato la richiesta")
    assert res["llm_unavailable"] is True and res["error"].startswith("errore del server")
    manager.execute_tool.assert_not_called()
    assert len(server.bodies) == 1 and shown(events_of(sub)) == ["Controllo subito."]


def test_a_native_step_with_nothing_shown_goes_on_with_the_second_attempt(monkeypatch, session, manager):
    server = Server(monkeypatch, broken(tool_delta("{")), sse(tool_delta("{}"), finish("tool_calls")), good("C'è il 101."))
    res = turn(server)
    assert res["final_response"] == "C'è il 101." and "error" not in res
    manager.execute_tool.assert_called_once()


@pytest.mark.parametrize("catalog", [[], TOOLS], ids=["no-tools", "no-native"])
def test_a_free_text_answer_keeps_what_was_shown(monkeypatch, session, manager, catalog):
    manager.get_tools_for_mode.return_value = catalog
    server = Server(monkeypatch, broken(delta(content="La risposta è")))
    with use(server):
        fns = agent_loop_llm_fns("model-a", None)
        res = run_agent_loop("spiega", "act", call_llm_fn=fns["call_llm_fn"])
    assert res["final_response"].startswith("La risposta è\n\nIl modello") and res["error"]


def test_the_synthesis_keeps_what_was_shown(monkeypatch, session, manager):
    server = Server(monkeypatch, sse(delta(content='{"tool_needed": false}'), finish()), broken(delta(content="In sintesi")))
    with use(server):
        fns = agent_loop_llm_fns("model-a", None)
        res = run_agent_loop("spiega", "act", call_llm_fn=fns["call_llm_fn"], call_llm_structured_fn=fns["call_llm_structured_fn"])
    assert res["final_response"].startswith("In sintesi\n\nIl modello") and res["error"]


@pytest.mark.parametrize("partial, expected", [("", "bozza del passo"), ("Nuova risposta", "Nuova risposta\n\nIl modello")])
def test_a_new_answer_cut_after_being_shown_is_not_replaced_by_the_draft(manager, partial, expected):
    """La risposta richiesta a un livello più alto (`reask`): se fallisce senza testo resta la bozza del passo, se
    l'utente ne ha visto una parte resta quella, interrotta."""
    step = {"content": "", "tool_calls": [{"id": "c1", "name": "list_containers", "arguments": "{}"}]}
    native = MagicMock(side_effect=[step, {"content": "bozza del passo"}])
    llm = MagicMock(return_value=failed_call(**({"partial_content": partial} if partial else {})))
    with patch("app.agent.agent_loop.above", return_value=True):
        res = run_agent_loop("elenca", "act", call_llm_fn=llm, call_llm_structured_fn=MagicMock(), call_llm_native_fn=native)
    assert res["final_response"].startswith(expected)


def failed_call(**extra):
    return {"content": "", "reasoning_content": "", "error": "errore del server", "error_kind": llm_errors.SERVER_ERROR, **extra}


def test_the_chat_node_keeps_what_was_shown():
    with patch.object(llm_calls, "call_llm", return_value=failed_call(partial_content="Ciao, ecco")):
        res = chat_graph_node({"task": "ciao"})
    assert res["final_response"].startswith("Ciao, ecco\n\nIl modello") and res["error"] == "errore del server"


def test_the_plan_node_keeps_what_was_shown():
    with patch.object(llm_calls, "call_llm", return_value=failed_call(partial_content="1. Primo passo")):
        res = plan_graph_node({"task": "pianifica", "route_decision": {"intent": "plan"}})
    assert res["final_response"].startswith("1. Primo passo\n\nIl modello") and res["error"] == "errore del server"


def test_a_queue_that_is_not_a_session_gets_the_same_events(monkeypatch):
    events = queue.Queue()
    server = Server(monkeypatch, broken(delta(content="mezza")), good())
    token = stream_queue.set(events)
    try:
        with use(server):
            res = llm_calls.call_llm("x", stream_mode="all", tag=PUBLIC_TAG, role="answer")
    finally:
        stream_queue.reset(token)
    assert res["partial_content"] == "mezza" and res["error_kind"] == llm_errors.SERVER_ERROR
