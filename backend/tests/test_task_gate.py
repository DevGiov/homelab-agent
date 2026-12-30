"""T1, punto 4: la conversazione passa davanti ai task sul provider locale (app.tasks.gate). Nessun modello vero: il
provider finto aspetta un evento che il test apre."""
import threading
import time

import httpx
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


# --- Più posti ----------------------------------------------------------------------------------------------

def _enter(g, kind, slots):
    return Holder(lambda: getattr(g, kind)(lambda: False, slots))


@pytest.mark.parametrize("kind", ["task", "background"])
def test_with_two_places_a_job_goes_on_next_to_a_conversation_but_never_two(kind):
    g = PriorityGate(grace_seconds=5)  # la pausa vale solo con un posto
    chat = Holder(g.interactive)
    assert chat.inside.wait(2)
    job = _enter(g, kind, 2)
    assert job.inside.wait(2)
    other = _enter(g, "task", 2)
    time.sleep(0.3)
    assert not other.inside.is_set()
    job.done()
    assert other.inside.wait(2)
    other.done()
    chat.done()


def test_with_two_places_two_conversations_leave_none_and_one_place_stays_free():
    g = PriorityGate(grace_seconds=0)
    chats = [Holder(g.interactive) for _ in range(2)]
    assert all(c.inside.wait(2) for c in chats)
    task = _enter(g, "task", 2)
    time.sleep(0.3)
    assert not task.inside.is_set()
    chats[0].done()
    assert task.inside.wait(2)
    chats[1].done()
    second = _enter(g, "background", 2)  # nessuna conversazione, ma il suo posto resta libero
    time.sleep(0.3)
    assert not second.inside.is_set()
    task.done()
    assert second.inside.wait(2)
    second.done()


@pytest.mark.parametrize("in_call", [False, True])
def test_the_provider_says_how_many_places_and_a_voice_call_keeps_them_all(local, monkeypatch, in_call):
    monkeypatch.setattr(gate, "_in_voice_call", lambda: in_call)
    local.parallel_slots = lambda model=None: 2
    chat = _call(local, "domanda")
    assert local.in_flight.wait(2)
    task = _call(local, "passo del task", task_id="tsk_aaaaaaaaaaaa")
    assert _until(lambda: len(local.calls) == 2, 0.5) is not in_call
    local.release.set()
    chat.join(2)
    task.join(2)
    assert len(local.calls) == 2


@pytest.mark.parametrize("running,props,slots", [
    ([{"model": "m", "state": "ready"}], {"total_slots": 2}, 2), ([{"model": "m", "state": "ready"}], {}, 1),
    ([{"model": "m", "state": "starting"}], {"total_slots": 2}, 1), ([{"model": "altro", "state": "ready"}], {"total_slots": 2}, 1),
])
def test_the_places_are_read_only_from_a_loaded_model(monkeypatch, running, props, slots):
    asked = []

    def answer(request):
        asked.append(request.url.path)
        return httpx.Response(200, json={"running": running} if request.url.path == "/running" else props)
    client = httpx.Client
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(answer)))
    provider = providers.OpenAICompatProvider("http://server/v1", "m")
    assert provider.parallel_slots() == slots
    loaded = running[0] == {"model": "m", "state": "ready"}
    assert asked == ["/running"] + (["/upstream/m/props"] if loaded else [])  # `/upstream` caricherebbe un modello fermo
