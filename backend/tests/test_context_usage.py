"""`context_usage = {window, used, parts}` di un turno (W23): il prompt più grande, i blocchi stimati, la finestra
(null se non si sa), e il percorso fino alle metriche dello stream e a quelle salvate con il messaggio."""
import asyncio
import json
import time
from unittest.mock import patch

from app.agent import context_usage
from app.agent.context_usage import ContextUsage, estimate_tokens
from app.agent.stream_session import create_session, current_session_var, remove_session
from app.api import agent_runner
from app.llm import providers, roles
from app.llm.providers import LLMProvider
from app.memory import thread_store
from app.security import flows

TAG = flows.tag_of(flows.Label.PUBLIC, "test")


class FakeProvider(LLMProvider):
    """Risponde con i `prompt_tokens` che gli si dicono, uno per chiamata."""
    name = "ctx-fake"
    default_model = "fake-model"

    def __init__(self, prompts):
        self.prompts = list(prompts)

    def _chat(self, messages, **kw):
        sess = current_session_var.get()
        metrics = {"prompt_tokens": self.prompts.pop(0), "completion_tokens": 10, "duration_s": 0.1}
        if sess is not None:
            sess.put({"type": "metrics", "metrics": metrics})  # come _consume_stream, dalla callback dello stream
        return {"content": "ok", "reasoning_content": "", "metrics": metrics}

    def health(self):
        return True

    def list_models(self):
        return ["fake-model"]


def _msgs(system="S" * 400, user="U" * 800, extra=None):
    return [{"role": "system", "content": system}, {"role": "user", "content": user}, *(extra or [])]


# --- ContextUsage da solo --------------------------------------------------------------------------------

def test_nothing_known_means_no_usage():
    assert ContextUsage().snapshot() is None


def test_used_is_the_largest_prompt_not_the_sum_and_the_summary_call_does_not_count():
    usage = ContextUsage()
    for tokens, role in ((1200, roles.ROUTE), (5400, roles.ANSWER), (3000, roles.SELECT_TOOL), (20000, roles.SUMMARIZE)):
        usage.note_prompt_tokens(tokens, role)
    snapshot = usage.snapshot()
    assert snapshot["used"] == 5400 and snapshot["estimated"] is False
    assert snapshot["window"] is None  # finestra sconosciuta: null, non zero


def test_the_window_is_reported_when_known():
    usage = ContextUsage()
    usage.set_window(57344)
    usage.note_prompt_tokens(18000, roles.ANSWER)
    assert usage.snapshot()["window"] == 57344


def test_parts_are_estimated_from_the_blocks_of_the_last_answer_prompt():
    usage = ContextUsage()
    usage.set_request("r" * 200)
    usage.set_memory_parts(profile="p" * 100, summary="s" * 400, recent="m" * 800, memory="f" * 200)
    tools = [{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object"}}}]
    history = [{"role": "assistant", "content": "", "tool_calls": [{"id": "1", "function": {"name": "x", "arguments": "{}"}}]},
               {"role": "tool", "content": "R" * 4000}]
    # Il prompt dell'utente: memoria (1500 caratteri) + richiesta (200) + 300 caratteri d'altro (data, ricerca web)
    usage.note_prompt(roles.ANSWER, _msgs(user="u" * 2000, extra=history), tools)
    parts = usage.snapshot()["parts"]
    assert parts["profile"] == 25 and parts["summary"] == 100 and parts["recent"] == 200 and parts["memory"] == 50
    assert parts["request"] == 50
    assert parts["system_tools"] == (400 + len(json.dumps(tools))) // 4
    # risultati dei tool: la storia dei passi (4000 caratteri e la chiamata) più ciò che il prompt ha oltre ai blocchi noti
    assert parts["tool_results"] >= 1000 + (500 - (25 + 100 + 200 + 50 + 50))


def test_a_call_that_is_not_an_answer_or_a_tool_choice_does_not_change_the_shape():
    usage = ContextUsage()
    usage.note_prompt(roles.ANSWER, _msgs(system="S" * 40), None)
    usage.note_prompt(roles.ROUTE, _msgs(system="S" * 4000), None)
    assert usage.snapshot()["parts"]["system_tools"] == 10


def test_without_prompt_tokens_from_the_provider_used_is_the_estimate_of_the_parts():
    usage = ContextUsage()
    usage.set_request("r" * 400)
    usage.note_prompt(roles.ANSWER, _msgs(system="S" * 400, user="u" * 400), None)
    snapshot = usage.snapshot()
    assert snapshot["estimated"] is True and snapshot["used"] == sum(snapshot["parts"].values()) > 0


def test_history_of_the_prompt_is_reported():
    usage = ContextUsage()
    usage.set_history(in_prompt=6, unsummarized=14, autocompact=False)
    assert usage.snapshot()["history"] == {"in_prompt": 6, "unsummarized": 14, "autocompact": False}


def test_estimate_tokens():
    assert estimate_tokens("a" * 40) == 10 and estimate_tokens("") == 0 and estimate_tokens(None) == 0


# --- Dalla chiamata al modello alle metriche della sessione ----------------------------------------------

def test_provider_calls_feed_the_session_metrics():
    thread = f"t-ctx-{time.time_ns()}"
    sess = create_session(thread, task="ciao")
    sess.context.set_window(57344)
    sess.context.set_request("ciao")
    provider = FakeProvider([1200, 4800, 30000, 3100])
    token = current_session_var.set(sess)
    try:
        provider.chat(_msgs(), tag=TAG, role=roles.ROUTE, model="m")
        provider.chat(_msgs(), tag=TAG, role=roles.ANSWER, model="m")
        provider.chat(_msgs(), tag=TAG, role=roles.SUMMARIZE, model="m")  # il riassunto della conversazione non conta
        provider.chat(_msgs(), tag=TAG, role=roles.SELECT_TOOL, model="m")
        metrics = sess.get_metrics()
        # La somma dei token resta quella di prima; il contesto è il prompt più grande
        assert metrics["prompt_tokens"] == 1200 + 4800 + 30000 + 3100
        usage = metrics["context_usage"]
        assert usage["used"] == 4800 and usage["window"] == 57344
        assert {"system_tools", "tool_results", "request"} <= set(usage["parts"])
    finally:
        current_session_var.reset(token)
        remove_session(thread)


def test_a_session_without_anything_to_say_has_the_same_metrics_as_before():
    thread = f"t-ctx-none-{time.time_ns()}"
    sess = create_session(thread, task="x")
    try:
        assert "context_usage" not in sess.get_metrics()
    finally:
        remove_session(thread)


def test_a_provider_that_reports_the_prompt_only_in_the_result_is_counted_too():
    class QuietProvider(FakeProvider):
        def _chat(self, messages, **kw):
            return {"content": "ok", "reasoning_content": "", "metrics": {"prompt_tokens": self.prompts.pop(0)}}

    thread = f"t-ctx-quiet-{time.time_ns()}"
    sess = create_session(thread, task="x")
    try:
        token = current_session_var.set(sess)
        QuietProvider([777]).chat(_msgs(), tag=TAG, role=roles.ANSWER, model="m")
        current_session_var.reset(token)
        assert sess.get_metrics()["context_usage"]["used"] == 777
    finally:
        remove_session(thread)


def test_begin_turn_reads_the_window_of_the_turn_model_without_loading_anything():
    thread = f"t-ctx-begin-{time.time_ns()}"
    sess = create_session(thread, task="x")
    try:
        with patch.object(providers, "get_provider", return_value=FakeProvider([])), \
                patch.object(providers, "context_window", return_value=57344) as window:
            context_usage.begin_turn(sess, "fake-model", "ciao a tutti")
        window.assert_called_once()
        assert window.call_args.args[1] == "fake-model"
        usage = sess.context.snapshot()
        assert usage["window"] == 57344 and usage["parts"]["request"] == estimate_tokens("ciao a tutti")
    finally:
        remove_session(thread)


def test_begin_turn_with_an_unknown_window_leaves_it_null_and_never_raises():
    thread = f"t-ctx-unknown-{time.time_ns()}"
    sess = create_session(thread, task="x")
    try:
        with patch.object(providers, "get_provider", side_effect=providers.ProviderUnavailableError("p", "spento")):
            context_usage.begin_turn(sess, None, "ciao")
        assert sess.context.window is None
    finally:
        remove_session(thread)


# --- Fino alle metriche dello stream e a quelle salvate ----------------------------------------------------

class _TurnGraph:
    """Un turno con due chiamate al modello e la memoria già composta, come farebbe il grafo."""

    def __init__(self, provider):
        self.provider = provider

    def invoke(self, state, config=None):
        sess = current_session_var.get()
        # Il turno parte prima che il client si iscriva: ciò che esce prima non gli arriva come evento
        deadline = time.monotonic() + 10
        while not sess.subscribers and time.monotonic() < deadline:
            time.sleep(0.005)
        sess.context.set_memory_parts(profile="", summary="s" * 800, recent="m" * 1600, memory="")
        self.provider.chat(_msgs(), tag=TAG, role=roles.SELECT_TOOL, model="m")
        self.provider.chat(_msgs(), tag=TAG, role=roles.ANSWER, model="m")
        return {"final_response": "fatto", "mode": "ask", "tag": {"label": "public", "untrusted": False, "reasons": []}}


def _stream(graph, thread):
    with patch.object(agent_runner, "get_app_graph", return_value=graph), \
            patch.object(thread_store, "generate_and_save_title"), \
            patch.object(context_usage, "window_for_turn", return_value=57344):
        response = agent_runner.run_agent_flow_stream("ciao", thread, model="m")

        async def run():
            return [chunk async for chunk in response.body_iterator]
        raw = asyncio.run(run())
    return [c if (c := r.strip()[len("data: "):]) == "[DONE]" else json.loads(c) for r in raw]


def test_the_stream_and_the_saved_message_carry_the_context_usage():
    thread = f"t-ctx-e2e-{time.time_ns()}"
    events = _stream(_TurnGraph(FakeProvider([2500, 4100])), thread)
    live = [e["metrics"]["context_usage"] for e in events if isinstance(e, dict) and e["type"] == "metrics"]
    assert [u["used"] for u in live] == [2500, 4100]  # sale con le chiamate: la UI si aggiorna durante il turno
    final = next(e for e in events if isinstance(e, dict) and e["type"] == "final")
    usage = final["response"]["metrics"]["context_usage"]
    assert usage["used"] == 4100 and usage["window"] == 57344
    assert usage["parts"]["summary"] == 200 and usage["parts"]["recent"] == 400
    saved = thread_store.get_thread_messages(thread)[-1]["metrics"]["context_usage"]
    assert saved == usage
    remove_session(thread)


def test_an_unknown_window_is_null_in_the_metrics():
    thread = f"t-ctx-e2e-null-{time.time_ns()}"
    graph = _TurnGraph(FakeProvider([2500, 4100]))
    with patch.object(agent_runner, "get_app_graph", return_value=graph), \
            patch.object(thread_store, "generate_and_save_title"), \
            patch.object(context_usage, "window_for_turn", return_value=None):
        response = agent_runner.run_agent_flow_stream("ciao", thread, model="m")

        async def run():
            return [chunk async for chunk in response.body_iterator]
        raw = asyncio.run(run())
    final = next(json.loads(r.strip()[6:]) for r in raw if '"type": "final"' in r)
    assert final["response"]["metrics"]["context_usage"]["window"] is None
    assert final["response"]["metrics"]["context_usage"]["used"] == 4100
    remove_session(thread)
