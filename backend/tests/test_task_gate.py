"""T1, punto 4: la conversazione passa davanti ai task sul provider locale (app.tasks.gate). Nessun modello vero: il
provider finto aspetta un evento che il test apre."""
import threading
import time

import pytest

from app.agent.stream_session import StreamSession, current_session_var
from app.llm import providers
from app.llm.reasoning import Reasoning
from app.security import flows
from app.tasks import gate
from app.tasks.gate import GateAborted, PriorityGate


def _until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


class Holder:
    """Un thread che entra in una classe del semaforo, lo segnala e resta dentro finché il test non lo libera."""

    def __init__(self, enter):
        self.inside = threading.Event()
        self.release = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, args=(enter,), daemon=True)
        self.thread.start()

    def _run(self, enter):
        try:
            with enter():
                self.inside.set()
                self.release.wait(5)
        except Exception as e:
            self.error = e

    def done(self):
        self.release.set()
        self.thread.join(5)


def test_a_task_call_waits_while_an_interactive_call_is_in_flight():
    g = PriorityGate(grace_seconds=0)
    chat = Holder(g.interactive)
    assert chat.inside.wait(2)
    task = Holder(g.task)
    time.sleep(0.3)
    assert not task.inside.is_set()
    chat.done()
    assert task.inside.wait(2)
    task.done()


def test_an_interactive_call_never_waits_for_task_calls_in_flight_or_queued():
    g = PriorityGate(grace_seconds=0)
    running = Holder(g.task)
    assert running.inside.wait(2)
    queued = Holder(g.task)
    time.sleep(0.2)
    assert not queued.inside.is_set()  # le chiamate dei task passano una alla volta
    chat = Holder(g.interactive)
    assert chat.inside.wait(0.5)
    running.done()
    time.sleep(0.2)
    # La chiamata del task in coda aspetta ancora: la conversazione sta usando il modello
    assert not queued.inside.is_set()
    chat.done()
    assert queued.inside.wait(2)
    queued.done()


def test_a_task_call_waits_a_little_after_the_last_interactive_call():
    g = PriorityGate(grace_seconds=0.4)
    with g.interactive():
        pass
    started = time.monotonic()
    with g.task():
        waited = time.monotonic() - started
    assert waited >= 0.3


def test_a_waiting_task_call_gives_up_when_the_task_is_stopped():
    g = PriorityGate(grace_seconds=0)
    stopped = threading.Event()
    chat = Holder(g.interactive)
    assert chat.inside.wait(2)
    task = Holder(lambda: g.task(stopped.is_set))
    time.sleep(0.2)
    stopped.set()
    task.thread.join(2)
    assert isinstance(task.error, GateAborted) and not task.inside.is_set()
    chat.done()
    assert g.busy() == {"interactive": 0, "task": 0}


# --- Il punto unico: LLMProvider.chat ---------------------------------------------------------------------

class SlowProvider(providers.LLMProvider):
    """Provider finto: ogni chiamata aspetta `release`; `calls` registra l'ordine di partenza."""
    default_model = "m"

    def __init__(self, name):
        self.name = name
        self.clearance = flows.Label.PRIVATE
        self.release = threading.Event()
        self.calls = []
        self.in_flight = threading.Event()

    def _chat(self, messages, *, model, max_tokens, reasoning: Reasoning, stream_callback, json_mode, json_schema):
        self.calls.append(messages[0]["content"])
        self.in_flight.set()
        assert self.release.wait(5)
        return {"content": "ok", "reasoning_content": "", "metrics": {}}

    def health(self):
        return True

    def list_models(self):
        return ["m"]


def _call(provider, text, task_id=None, session=None):
    def run():
        if task_id:
            gate.task_id_var.set(task_id)
        if session is not None:
            current_session_var.set(session)
        provider.results.append(provider.chat([{"role": "user", "content": text}], tag=flows.PUBLIC_TAG, role="answer"))
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(gate, "GATE", PriorityGate(grace_seconds=0))
    provider = SlowProvider(providers.fallback_provider_name())
    provider.results = []
    return provider


def test_the_local_provider_serves_the_conversation_first(local):
    chat = _call(local, "domanda")
    assert local.in_flight.wait(2)
    task = _call(local, "passo del task", task_id="tsk_aaaaaaaaaaaa")
    time.sleep(0.3)
    assert local.calls == ["domanda"]
    local.release.set()
    chat.join(2)
    task.join(2)
    assert local.calls == ["domanda", "passo del task"]


def test_a_cloud_provider_does_not_pass_from_the_gate(local):
    cloud = SlowProvider("cloud-test")
    cloud.results = []
    cloud.release.set()
    local_chat = _call(local, "domanda")
    assert local.in_flight.wait(2)
    task = _call(cloud, "passo del task", task_id="tsk_aaaaaaaaaaaa")
    task.join(2)
    assert cloud.calls == ["passo del task"] and not task.is_alive()
    local.release.set()
    local_chat.join(2)


def test_a_stopped_task_does_not_call_the_model_and_gets_an_error(local):
    chat = _call(local, "domanda")
    assert local.in_flight.wait(2)
    sess = StreamSession("task:tsk_aaaaaaaaaaaa")
    task = _call(local, "passo del task", task_id="tsk_aaaaaaaaaaaa", session=sess)
    time.sleep(0.2)
    sess.stop()
    task.join(2)
    assert local.calls == ["domanda"] and local.results[0]["error"] and local.results[0]["content"] == ""
    local.release.set()
    chat.join(2)
    assert _until(lambda: len(local.results) == 2)


def test_a_background_call_yields_to_conversations_and_to_running_or_waiting_tasks():
    g = PriorityGate(grace_seconds=0)
    chat = Holder(g.interactive)
    assert chat.inside.wait(2)
    background = Holder(g.background)
    time.sleep(0.2)
    assert not background.inside.is_set()
    task = Holder(g.task)
    time.sleep(0.2)
    chat.done()
    # Il task, arrivato dopo, passa prima del lavoro di fondo
    assert task.inside.wait(2)
    time.sleep(0.2)
    assert not background.inside.is_set()
    task.done()
    assert background.inside.wait(2)
    background.done()


def test_background_calls_pass_one_at_a_time_and_hold_back_tasks_but_not_conversations():
    g = PriorityGate(grace_seconds=0)
    first = Holder(g.background)
    assert first.inside.wait(2)
    second = Holder(g.background)
    task = Holder(g.task)
    time.sleep(0.3)
    assert not second.inside.is_set() and not task.inside.is_set()
    chat = Holder(g.interactive)
    assert chat.inside.wait(0.5)
    chat.done()
    first.done()
    assert task.inside.wait(2)
    assert not second.inside.is_set()
    task.done()
    assert second.inside.wait(2)
    second.done()


@pytest.mark.parametrize("earlier", ["interactive", "task"])
def test_a_background_call_waits_a_little_after_the_others(earlier):
    g = PriorityGate(grace_seconds=0.4)
    with getattr(g, earlier)():
        pass
    start = time.monotonic()
    with g.background():
        assert time.monotonic() - start >= 0.3


def test_a_stopped_background_work_gives_up_waiting():
    g = PriorityGate(grace_seconds=0)
    chat = Holder(g.interactive)
    assert chat.inside.wait(2)
    with pytest.raises(GateAborted):
        with g.background(lambda: True):
            pass
    chat.done()
    with g.background():
        pass


def test_the_background_context_picks_the_lowest_class(monkeypatch):
    seen = []
    monkeypatch.setattr(gate, "GATE", PriorityGate(grace_seconds=0))
    token = gate.background_var.set(lambda: False)
    try:
        with gate.provider_call(local=True):
            seen.append((gate.GATE._background_calls, gate.GATE._interactive))
        with gate.provider_call(local=False):
            seen.append((gate.GATE._background_calls, gate.GATE._interactive))
    finally:
        gate.background_var.reset(token)
    assert seen == [(1, 0), (0, 0)]
