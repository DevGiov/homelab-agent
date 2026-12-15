import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import startup
from app.agent.graph import get_checkpointer
from app.api.main import api
from app.core.config import settings
from app.memory import thread_store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    get_checkpointer.cache_clear()
    startup.init_storage()
    yield TestClient(api)
    get_checkpointer.cache_clear()


def _add_checkpoint(thread_id):
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        conn.execute(
            "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id) VALUES (?, '', ?)",
            (thread_id, f"cp_{thread_id}"),
        )


def test_thread_list_comes_from_message_store(client):
    thread_store.save_user_message("t_saved", "ciao")
    thread_store.save_assistant_message("t_saved", {"response": "ciao a te", "mode": "chat"})
    _add_checkpoint("t_saved")
    _add_checkpoint("t_incognito")  # turno incognito: checkpoint LangGraph ma nessun messaggio salvato

    threads = client.get("/v1/threads").json()

    assert [t["thread_id"] for t in threads] == ["t_saved"]
    assert threads[0]["checkpoint_count"] == 1
    assert threads[0]["last_message"] == "ciao a te"


def test_thread_without_messages_is_not_rebuilt_from_checkpoints(client):
    _add_checkpoint("t_incognito")

    body = client.get("/v1/threads/t_incognito").json()

    assert body["messages"] == []
    assert thread_store.get_thread_messages("t_incognito") == []


def _add_write(thread_id):
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        conn.execute(
            "INSERT INTO writes (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value) "
            "VALUES (?, '', ?, 'step', 0, 'messages', 'json', '{}')",
            (thread_id, f"cp_{thread_id}"),
        )


def _rows(table, thread_id):
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE thread_id = ?", (thread_id,)).fetchone()[0]


def test_deleting_a_thread_removes_its_pending_writes_and_its_tasks_history(client):
    from app.tasks import store as task_store

    task = task_store.create("t_gone", "fai una cosa", "act", {}, None, None)
    task_store.set_status(task["task_id"], "completed")
    other = task_store.create("t_kept", "un'altra", "act", {}, None, None)
    task_store.set_status(other["task_id"], "completed")
    for tid in ("t_gone", f"task:{task['task_id']}", "t_kept", f"task:{other['task_id']}"):
        _add_checkpoint(tid)
        _add_write(tid)
    thread_store.save_user_message("t_gone", "ciao")

    res = client.delete("/v1/threads/t_gone")

    assert res.status_code == 200 and res.json()["deleted_checkpoints"] == 1
    for tid in ("t_gone", f"task:{task['task_id']}"):
        assert _rows("checkpoints", tid) == 0 and _rows("writes", tid) == 0
    for tid in ("t_kept", f"task:{other['task_id']}"):
        assert _rows("checkpoints", tid) == 1 and _rows("writes", tid) == 1


def test_deleting_every_thread_also_empties_the_pending_writes(client):
    _add_checkpoint("t_a")
    _add_write("t_a")
    _add_write("t_orphan")  # una scrittura rimasta senza checkpoint

    assert client.delete("/v1/threads").status_code == 200

    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writes").fetchone()[0] == 0
