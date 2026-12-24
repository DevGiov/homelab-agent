"""ISS-42: dopo lo stop il grafo va alla chiusura, senza altre chiamate al modello, ricerche o tool."""
import json
import time
from unittest.mock import patch

import pytest

from app.agent import llm_calls, mode_router
from app.agent.agent_loop import AgentLoop
from app.agent.graph import build_graph
from app.agent.nodes import web_prefetch
from app.agent.stream_session import StreamSession, create_session, current_session_var, remove_session, turn_stopped
from app.agent.tool_schemas import ToolSelection
from app.api import agent_runner
from app.llm import roles
from app.memory import thread_store
from app.registry.manager import get_registry_manager
from app.security.flows import PUBLIC_TAG, Label, tag_of

NOTE = "[Esecuzione interrotta dall'utente]"
PLAN_JSON = json.dumps({"steps": [{"id": 1, "tool": "proxmox-mcp__list_containers", "args": {}, "description": "Elenco",
                                   "depends_on": None, "output_var": None}]})


class Turn:
    """Un turno sul grafo vero con modello, router e tool finti. `stop_at`: la chiamata durante cui l'utente ferma
    (`route`, `intent`, `search`, `tool`, o il numero d'ordine della chiamata al modello). `after`: le chiamate fatte dopo."""

    def __init__(self, monkeypatch, mode, stop_at, *, web=False, replies=(), intent="plan"):
        self.sess = StreamSession(f"t-stop-{time.time_ns()}")
        self.mode, self.stop_at, self.web, self.intent = mode, stop_at, web, intent
        self.replies = list(replies)
        self.calls, self.after = [], []
        monkeypatch.setattr(llm_calls, "call_llm", self.call_llm)
        monkeypatch.setattr(mode_router, "_ask_router_model", self.ask_router)
        monkeypatch.setattr(get_registry_manager(), "execute_tool", self.execute_tool)

    def _record(self, what, stops):
        if self.sess.is_stopped():
            self.after.append(what)
        self.calls.append(what)
        if stops:
            self.sess.stop()

    def ask_router(self, system_prompt, user_prompt, model, tag):
        second = "route" in self.calls  # la seconda è quella che classifica l'intento del piano
        self._record("route", self.stop_at == ("intent" if second else "route"))
        return {"mode": self.mode, "web_search_needed": self.web, "web_search_query": "query" if self.web else None,
                "intent": self.intent}

    def call_llm(self, prompt, **kw):
        number = 1 + sum(1 for c in self.calls if c.startswith("llm"))
        self._record(f"llm:{kw.get('role')}", self.stop_at == number)
        reply = self.replies.pop(0) if self.replies else {"content": "testo parziale"}
        return {"reasoning_content": "", "metrics": {}, **reply}

    def execute_tool(self, tool_name, arguments, allowed_registries, **kw):
        search = tool_name == "web_search"
        self._record(f"tool:{tool_name}", self.stop_at == ("search" if search else "tool"))
        if search:
            return {"success": True, "sources": [{"title": "t", "url": "https://example.test", "snippet": "s"}],
                    "summary_text": "s"}
        return {"containers": []}

    def run(self, **extra):
        state = {"task": "fai la cosa", "thread_id": self.sess.thread_id, "tag": PUBLIC_TAG.to_dict(), "mode": "",
                 "plan": {}, "final_response": "", "web_search": "auto", "security_mode": "dangerous", **extra}
        token = current_session_var.set(self.sess)
        try:
            return build_graph().invoke(state, config={"configurable": {"thread_id": self.sess.thread_id}})
        finally:
            current_session_var.reset(token)


@pytest.mark.parametrize("mode", ["chat", "ask", "act", "plan"])
def test_a_stop_while_routing_goes_straight_to_the_closing(monkeypatch, mode):
    turn = Turn(monkeypatch, mode, "route", web=True)
    out = turn.run()

    assert turn.after == []
    assert out["final_response"] == NOTE


def test_a_stop_during_the_prefetch_search_skips_the_subgraph(monkeypatch):
    turn = Turn(monkeypatch, "chat", "search", web=True)
    out = turn.run()

    assert turn.calls[-1] == "tool:web_search"
    assert turn.after == []
    assert out["final_response"] == NOTE


@pytest.mark.parametrize("mode", ["chat", "ask", "act"])
def test_a_stop_while_the_model_answers_keeps_the_partial_text(monkeypatch, mode):
    turn = Turn(monkeypatch, mode, 1, replies=[{"content": "risposta a metà"}])
    out = turn.run()

    assert turn.after == []
    assert out["final_response"] == "risposta a metà"


def test_a_stop_while_the_plan_is_drafted_writes_no_structured_plan(monkeypatch):
    turn = Turn(monkeypatch, "plan", 1, replies=[{"content": "1. Elencare i container"}])
    out = turn.run(execute=True)

    assert turn.after == []
    assert out["final_response"] == "1. Elencare i container"


def test_a_stop_while_the_plan_intent_is_classified_drafts_nothing(monkeypatch):
    turn = Turn(monkeypatch, "plan", "intent", intent=None)
    out = turn.run(execute=True)

    assert turn.after == []
    assert out["final_response"] == NOTE


@pytest.mark.parametrize("during", ["grounding", "disclosure"])
def test_a_stop_while_the_prefetch_query_is_prepared_searches_nothing(monkeypatch, during):
    sess = StreamSession("t-stop-prefetch")
    after = []

    def grounding(*args, **kw):
        if during == "grounding":
            sess.stop()
        return "query"

    def disclosure(*args):
        if sess.is_stopped():
            after.append("disclosure")
        sess.stop()
        return True

    monkeypatch.setattr(web_prefetch, "formulate_visual_search_query", grounding)
    monkeypatch.setattr(web_prefetch, "_memory_only_and_not_disclosed", disclosure)
    monkeypatch.setattr(get_registry_manager(), "execute_tool", lambda *a, **k: after.append("search") or {})
    state = {"task": "che cos'è?", "images": ["data:image/png;base64,AA=="], "web_search": "auto",
             "route_decision": {"web_search_needed": True}, "tag": tag_of(Label.PRIVATE, "prova").to_dict()}
    token = current_session_var.set(sess)
    try:
        assert web_prefetch.web_prefetch_node(state) == {}
    finally:
        current_session_var.reset(token)
    assert after == []


def test_a_stop_while_the_plan_is_structured_executes_nothing(monkeypatch):
    turn = Turn(monkeypatch, "plan", 2, replies=[{"content": "1. Elencare i container"}, {"content": PLAN_JSON}])
    out = turn.run(execute=True)

    assert turn.after == []
    assert [c for c in turn.calls if c.startswith("tool")] == []
    assert out["final_response"] == "1. Elencare i container"


def test_a_stop_during_a_tool_ends_the_loop_without_a_synthesis(monkeypatch):
    call = {"content": "", "tool_calls": [{"id": "c1", "name": "web_search", "arguments": '{"query": "x"}'}]}
    turn = Turn(monkeypatch, "ask", "search", replies=[call])
    out = turn.run()

    assert turn.calls == ["route", f"llm:{roles.ANSWER}", "tool:web_search"]
    assert [step["tool_name"] for step in out["execution_trace"]] == ["web_search"]
    assert out["final_response"] == NOTE


def test_a_stop_while_the_model_has_written_nothing_leaves_the_note(monkeypatch):
    turn = Turn(monkeypatch, "ask", 1, replies=[{"content": ""}])
    out = turn.run()

    assert turn.after == []
    assert out["final_response"] == NOTE


def test_a_stop_while_the_arguments_are_rewritten_runs_no_tool(monkeypatch):
    call = {"content": "", "tool_calls": [{"id": "c1", "name": "web_search", "arguments": '{"query": "x"}'}]}
    turn = Turn(monkeypatch, "ask", None, replies=[call])
    monkeypatch.setattr(AgentLoop, "_clean_call", lambda self, tool, arguments: turn.sess.stop())
    out = turn.run()

    assert [c for c in turn.calls if c.startswith("tool")] == []
    assert turn.after == []
    assert out["final_response"] == NOTE


def test_a_stop_during_a_structured_selection_asks_for_no_answer():
    # Il provider senza tool calling nativo: la scelta è una chiamata strutturata
    sess = StreamSession("t-stop-selection")
    answers = []

    def select(**kw):
        sess.stop()
        return ToolSelection(tool_needed=False, tool_name=None, arguments={}, reasoning="")

    loop = AgentLoop("fai la cosa", "ask", None, lambda *a, **k: answers.append(a) or {"content": "no"}, select,
                     sess.thread_id, None, None, "auto")
    token = current_session_var.set(sess)
    try:
        out = loop.run()
    finally:
        current_session_var.reset(token)

    assert answers == []
    assert out["final_response"] == ""


def test_a_stopped_turn_learns_no_procedure(monkeypatch):
    call = {"content": "", "tool_calls": [{"id": "c1", "name": "web_search", "arguments": '{"query": "x"}'}]}
    turn = Turn(monkeypatch, "act", "search", replies=[call])
    with patch("app.agent.nodes.respond.remember_episode", return_value=1) as episode, \
            patch("app.agent.nodes.respond.distill") as distill, \
            patch("app.agent.nodes.respond.background_gate.run_when_idle", side_effect=lambda work, name: work()):
        turn.run()
        turn.sess.delivered.set()
        deadline = time.monotonic() + 5
        while not episode.called and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)

    assert episode.called
    assert not distill.called


def test_a_stopped_turn_does_not_carry_the_previous_turn(monkeypatch):
    """Lo stato del grafo resta salvato tra un turno e l'altro: la chiusura non lo deve ripresentare."""
    call = {"content": "", "tool_calls": [{"id": "c1", "name": "web_search", "arguments": '{"query": "x"}'}]}
    first = Turn(monkeypatch, "ask", None, replies=[call, {"content": "fatto", "reasoning_content": "penso"}])
    assert first.run()["execution_trace"]

    second = Turn(monkeypatch, "chat", "route")
    second.sess = StreamSession(first.sess.thread_id)
    out = second.run()

    assert out["final_response"] == NOTE
    assert not out.get("execution_trace") and not out.get("reasoning_content")


def test_a_stop_during_a_compaction_saves_no_cut_summary_and_asks_nothing_else(monkeypatch):
    from app.agent.nodes.retrieve_memory import compact_thread

    turn = Turn(monkeypatch, "chat", 1, replies=[{"content": "riassunto a met"}])
    thread_id = turn.sess.thread_id
    for i in range(6):
        thread_store.save_user_message(thread_id, f"domanda {i}")
        thread_store.save_assistant_message(thread_id, {"response": f"risposta {i}"})
    token = current_session_var.set(turn.sess)
    try:
        compact_thread(thread_id, None, keep=2, window=100)
    finally:
        current_session_var.reset(token)

    assert len(turn.calls) == 1
    assert thread_store.get_summary(thread_id) == ("", 0)

    # Già fermato: nessun riassunto nemmeno da cominciare
    token = current_session_var.set(turn.sess)
    try:
        compact_thread(thread_id, None, keep=2, window=100)
    finally:
        current_session_var.reset(token)
    assert len(turn.calls) == 1


def test_the_recall_judge_is_not_asked_after_a_stop():
    from app.memory.recall_relevance import RecallJudge

    sess = StreamSession("t-stop-recall")
    sess.stop()
    token = current_session_var.set(sess)
    try:
        with patch("app.memory.recall_relevance.judge_provider", return_value="local"), \
                patch("app.memory.recall_relevance._ask_model") as ask:
            assert RecallJudge("richiesta").keep([{"id": 1}], ["ricordo"]) == [{"id": 1}]
    finally:
        current_session_var.reset(token)
    assert not ask.called


def test_a_structured_call_is_not_retried_after_a_stop(monkeypatch):
    from pydantic import BaseModel

    class Out(BaseModel):
        ok: bool

    turn = Turn(monkeypatch, "chat", 1, replies=[{"content": ""}])
    token = current_session_var.set(turn.sess)
    try:
        assert llm_calls.call_llm_structured("p", "s", Out, tag=PUBLIC_TAG, role=roles.PLAN) is None
    finally:
        current_session_var.reset(token)
    assert len(turn.calls) == 1


def test_a_stopped_plan_neither_rolls_back_nor_asks_for_a_rollback_plan():
    from app.agent.execution_log import _PlanRun

    plan = {"steps": [{"id": 1, "tool": "proxmox-mcp__allocate_ip", "args": {"vmid": 1}, "description": "IP"},
                      {"id": 2, "tool": "proxmox-mcp__create_lxc_from_template", "args": {}, "description": "CT"}]}
    sess = StreamSession("t-stop-plan-failed")
    executed = []

    def execute(tool_name, arguments, allowed_registries, **kw):
        executed.append(tool_name)
        if len(executed) == 2:
            sess.stop()
            return {"error": "interrotto"}
        return {"ip": "10.0.0.8"}

    token = current_session_var.set(sess)
    try:
        with patch("app.agent.execution_log.get_registry_manager") as get_manager, \
                patch("app.agent.execution_log.generate_rollback_plan_with_llm") as ask:
            get_manager.return_value.execute_tool.side_effect = execute
            out = _PlanRun(plan, "t", sess.thread_id, "dangerous", None, tag=PUBLIC_TAG).advance()
    finally:
        current_session_var.reset(token)

    assert executed == ["proxmox-mcp__allocate_ip", "proxmox-mcp__create_lxc_from_template"]
    assert not ask.called
    assert "Rollback" not in out["final_response"]
    assert "Il passo già eseguito resta com'è." in out["final_response"]


def test_a_stopped_turn_does_not_stop_what_its_caller_does_next():
    # Chi avvia un turno (un canale, con il suo thread) non resta legato alla sessione: dopo lo stop continua a lavorare
    sess = create_session(f"t-stop-caller-{time.time_ns()}", task="ciao")
    try:
        sess.stop()
        assert not turn_stopped()
    finally:
        remove_session(sess.thread_id)


def test_a_stopped_synchronous_turn_keeps_a_single_note():
    thread = f"t-stop-sync-{time.time_ns()}"

    class Graph:
        def invoke(self, state, config=None):
            agent_runner.stop_turn(thread)
            return {"final_response": NOTE, "mode": "chat"}

    with patch.object(agent_runner, "get_app_graph", return_value=Graph()):
        agent_runner.run_agent_flow("ciao", thread)

    notes = [m for m in thread_store.get_thread_messages(thread) if m.get("sender") == "assistant"]
    assert len(notes) == 1
    assert not turn_stopped()  # il turno sincrono non lascia la sua sessione a chi l'ha chiamato
