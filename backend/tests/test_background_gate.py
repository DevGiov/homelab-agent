"""Il lavoro in background aspetta che nessun turno stia streamando, poi gira uno alla volta."""
import contextvars
import threading
import time

import pytest

from app.agent import background_gate


@pytest.fixture(autouse=True)
def _fast_gate():
    background_gate.set_poll_interval(0.01)
    assert background_gate.active_turns() == 0
    yield
    assert background_gate.active_turns() == 0
    background_gate.set_poll_interval(0.05)
    background_gate.set_max_wait(180.0)


def test_job_waits_while_a_turn_is_active_and_runs_after_turn_finished():
    ran = threading.Event()
    with background_gate.active_turn():
        assert background_gate.active_turns() == 1
        background_gate.run_when_idle(ran.set, name="in-attesa", max_wait=30)
        assert not ran.wait(0.12)
    assert ran.wait(1)


def test_jobs_run_fifo_one_at_a_time():
    started = []
    release_first = threading.Event()
    second_done = threading.Event()

    def first():
        started.append("first")
        assert release_first.wait(1)
        started.append("first-done")

    def second():
        started.append("second")
        second_done.set()

    background_gate.run_when_idle(first, name="primo")
    background_gate.run_when_idle(second, name="secondo")
    try:
        assert _until(lambda: "first" in started, 1)
        assert started == ["first"]
        time.sleep(0.05)
        assert started == ["first"]
        release_first.set()
        assert second_done.wait(1)
        assert started == ["first", "first-done", "second"]
    finally:
        release_first.set()


def test_job_runs_when_max_wait_elapses():
    background_gate.set_max_wait(0.2)
    ran = threading.Event()
    background_gate.turn_started()
    try:
        background_gate.run_when_idle(ran.set, name="scaduto")
        assert not ran.wait(0.05)
        assert ran.wait(1)
    finally:
        background_gate.turn_finished()


def test_a_failing_job_does_not_stop_the_worker():
    done = threading.Event()

    def boom():
        raise RuntimeError("rotto")

    background_gate.run_when_idle(boom, name="rotto")
    background_gate.run_when_idle(done.set, name="dopo")
    assert done.wait(1)


def test_job_sees_the_contextvar_captured_at_enqueue():
    var = contextvars.ContextVar("background_gate_test", default="vuoto")
    var.set("visto")
    seen = []
    done = threading.Event()

    def job():
        seen.append(var.get())
        done.set()

    background_gate.run_when_idle(job, name="contesto")
    var.set("dopo")
    assert done.wait(1)
    assert seen == ["visto"]


def _until(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_stream_sessions_count_as_active_turns_once():
    """Una sessione di streaming conta come turno attivo dalla creazione alla prima chiusura (final o sentinella, stop,
    sostituzione, rimozione), una volta sola; la sessione che ne sostituisce un'altra tiene il contatore sopra zero."""
    from app.agent.stream_session import create_session, remove_session

    first = create_session("gate-thread-a")
    assert background_gate.active_turns() == 1
    first.put({"type": "final", "response": {}})
    first.put(None)
    assert background_gate.active_turns() == 0
    remove_session("gate-thread-a")
    assert background_gate.active_turns() == 0

    old = create_session("gate-thread-b")
    new = create_session("gate-thread-b")
    assert background_gate.active_turns() == 1
    old.stop()
    assert background_gate.active_turns() == 1
    remove_session("gate-thread-b")
    assert background_gate.active_turns() == 0
    new.stop()
    assert background_gate.active_turns() == 0
