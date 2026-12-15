"""save_artifact: tipo del contenuto dall'estensione, nomi di file che non si sovrascrivono, legame con la chat (W24)."""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.automations.db import artifacts as artifacts_db
from app.core.config import settings
from app.memory import thread_store
from app.registry import automations_tool
from app.registry.automations_tool import artifact_mime_type
from app.registry.base import current_thread_var
from app.tasks import store as task_store


def test_mime_type_follows_the_extension():
    assert artifact_mime_type("art_1_gioco.html") == "text/html"
    assert artifact_mime_type("art_1_dati.JSON") == "application/json"
    assert artifact_mime_type("art_1_report.md") == "text/markdown"
    assert artifact_mime_type("art_1") == "text/markdown"


def test_two_artifacts_with_the_same_name_do_not_overwrite_each_other(tmp_path, monkeypatch):
    monkeypatch.setattr(automations_tool.settings, "data_dir", str(tmp_path))
    saved = []
    monkeypatch.setattr(automations_tool.artifacts_db, "save_artifact", lambda data, db_path=None: saved.append(data))
    reg = automations_tool.AutomationRegistry.__new__(automations_tool.AutomationRegistry)
    a = reg._save_artifact({"title": "Gioco", "content": "<html>1</html>", "path": "/workspace/gioco.html", "type": "game"})
    b = reg._save_artifact({"title": "Gioco", "content": "<html>2</html>", "path": "/workspace/gioco.html", "type": "game"})
    # Il percorso non va al modello: sta nei metadati salvati
    assert "storage_uri" not in a
    assert saved[0]["storage_uri"] != saved[1]["storage_uri"]
    assert a["mime_type"] == b["mime_type"] == "text/html"
    assert [d["mime_type"] for d in saved] == ["text/html", "text/html"]
    assert (tmp_path / "artifacts" / saved[0]["storage_uri"].rsplit("/", 1)[1]).read_text() == "<html>1</html>"


# --- W24: gli artefatti salvati in una chat o in un task sono legati alla conversazione --------------------------------

HTML = "<!doctype html><html><body><canvas></canvas><script>1</script></body></html>"


def _registry():
    return automations_tool.AutomationRegistry.__new__(automations_tool.AutomationRegistry)


def _save_in(thread_key, **args):
    token = current_thread_var.set(thread_key)
    try:
        return _registry().execute_tool("save_artifact", {"title": "Gioco", "content": HTML, "path": "/workspace/gioco.html",
                                                          "type": "game", **args})
    finally:
        current_thread_var.reset(token)


def _stored(art_id):
    return artifacts_db.get_artifact(art_id, db_path=settings.automations_db_path)


@pytest.fixture
def client():
    return TestClient(api)


def test_a_chat_artifact_records_the_thread_and_has_no_task():
    thread = f"t_{uuid.uuid4().hex[:8]}"
    res = _save_in(thread)
    art = _stored(res["artifact_id"])
    assert art["thread_id"] == thread and art["task_id"] is None and art["message_id"] is None
    assert art["run_id"] == artifacts_db.DIRECT_RUN_ID
    assert art["source"] == "chat"
    assert art["content"] == HTML and art["mime_type"] == "text/html"
    assert art["size"] == len(HTML.encode())


def test_an_artifact_saved_inside_a_task_records_the_task_and_the_conversation_of_the_task():
    thread = f"t_{uuid.uuid4().hex[:8]}"
    task = task_store.create(thread, "fai un gioco", "act", {}, None, None)
    res = _save_in(f"task:{task['task_id']}")
    art = _stored(res["artifact_id"])
    assert art["thread_id"] == thread
    assert art["task_id"] == task["task_id"]


def test_an_automation_run_keeps_its_run_and_is_not_linked_to_a_conversation():
    run_id = f"run_{uuid.uuid4().hex[:8]}"
    conn = artifacts_db.get_db_connection(settings.automations_db_path)
    conn.execute("INSERT OR IGNORE INTO automation_definitions (id, name, enabled, spec_json) VALUES ('auto_w24', 'Briefing', 1, '{}')")
    conn.execute("INSERT INTO automation_runs (run_id, automation_id, version_applied, trigger_type, status, started_at) "
                 "VALUES (?, 'auto_w24', 1, 'manual', 'completed', '2026-12-15T00:00:00+00:00')", (run_id,))
    conn.commit()
    conn.close()
    res = _save_in("un_thread_associato", run_id=run_id)
    art = _stored(res["artifact_id"])
    assert art["run_id"] == run_id
    assert art["thread_id"] is None and art["task_id"] is None
    assert art["source"] == "automation"
    assert art["automation_id"] == "auto_w24"
    # Ai passi seguenti dell'automazione il risultato resta quello di prima
    assert res["content"] == HTML and res["storage_uri"] == art["storage_uri"]


def test_the_result_for_the_model_has_the_id_and_no_path_or_content():
    res = _save_in(f"t_{uuid.uuid4().hex[:8]}")
    assert set(res) == {"artifact_id", "title", "type", "mime_type", "size", "status", "message"}
    assert res["title"] == "Gioco" and res["type"] == "game" and res["status"] == "saved"
    blob = json.dumps(res)
    assert settings.artifacts_dir not in blob and "gioco.html" not in blob and "<html" not in blob
    assert "scheda" in res["message"]


def test_the_tool_description_tells_the_model_not_to_give_file_paths():
    tool = next(t for t in _registry().get_tools() if t["name"] == "save_artifact")
    assert "scheda" in tool["description"] and "percorsi" in tool["description"]


def test_the_message_id_is_written_when_the_assistant_message_is_saved():
    thread = f"t_{uuid.uuid4().hex[:8]}"
    res = _save_in(thread)
    other = _save_in(f"t_{uuid.uuid4().hex[:8]}")  # di un'altra conversazione: non si tocca
    trace = [{"tool_name": "save_artifact", "args": {}, "result": res},
             {"tool_name": "save_artifact", "args": {}, "result": other},
             {"tool_name": "web_search", "result": {"artifact_id": "art_estraneo"}}]
    msg_id = thread_store.save_assistant_message(thread, {"response": "Fatto", "execution_trace": trace}, ast_msg_id="msg_w24")
    assert msg_id == "msg_w24"
    assert _stored(res["artifact_id"])["message_id"] == "msg_w24"
    assert _stored(other["artifact_id"])["message_id"] is None


def test_the_list_filters_by_thread_and_by_source(client):
    thread = f"t_{uuid.uuid4().hex[:8]}"
    mine = _save_in(thread)["artifact_id"]
    _save_in(f"t_{uuid.uuid4().hex[:8]}")
    in_thread = client.get("/v1/automations/artifacts", params={"thread_id": thread}).json()
    assert [a["artifact_id"] for a in in_thread] == [mine]
    assert in_thread[0]["thread_id"] == thread and in_thread[0]["source"] == "chat"

    chat = {a["artifact_id"] for a in client.get("/v1/automations/artifacts", params={"source": "chat", "limit": 500}).json()}
    auto = {a["artifact_id"] for a in client.get("/v1/automations/artifacts", params={"source": "automation", "limit": 500}).json()}
    assert mine in chat and mine not in auto
    assert not chat & auto
    assert client.get("/v1/automations/artifacts", params={"source": "boh"}).status_code == 422


def test_a_legacy_artifact_without_a_thread_counts_as_from_chat():
    art_id = f"art_{uuid.uuid4().hex[:8]}"
    artifacts_db.save_artifact({"artifact_id": art_id, "run_id": artifacts_db.DIRECT_RUN_ID, "name": "vecchio",
                                "storage_uri": "db://artifacts/x"}, db_path=settings.automations_db_path)
    assert _stored(art_id)["source"] == "chat"
    assert art_id in {a["artifact_id"] for a in artifacts_db.list_all_artifacts(source="chat", limit=500, db_path=settings.automations_db_path)}


def test_the_artifact_endpoint_returns_content_mime_type_thread_and_task_and_can_skip_the_content(client):
    thread = f"t_{uuid.uuid4().hex[:8]}"
    task = task_store.create(thread, "fai un gioco", "act", {}, None, None)
    art_id = _save_in(f"task:{task['task_id']}")["artifact_id"]
    full = client.get(f"/v1/automations/artifacts/{art_id}").json()
    assert full["content"] == HTML and full["mime_type"] == "text/html"
    assert full["thread_id"] == thread and full["task_id"] == task["task_id"]
    light = client.get(f"/v1/automations/artifacts/{art_id}", params={"include_content": "false"}).json()
    assert light["content"] == "" and light["size"] == len(HTML.encode()) and light["title"] == "Gioco"


def test_existing_databases_get_the_new_columns(tmp_path):
    import sqlite3

    from app.automations.db import schema as schema_db
    db = str(tmp_path / "old.db")
    schema_db.init_automations_db(db)
    conn = sqlite3.connect(db)
    conn.execute("DROP INDEX IF EXISTS idx_artifacts_thread")
    conn.execute("ALTER TABLE artifacts DROP COLUMN thread_id")
    conn.execute("ALTER TABLE artifacts DROP COLUMN message_id")
    conn.execute("ALTER TABLE artifacts DROP COLUMN task_id")
    conn.commit()
    conn.close()
    schema_db.init_automations_db(db)
    conn = sqlite3.connect(db)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(artifacts)")}
    conn.close()
    assert {"thread_id", "message_id", "task_id"} <= columns
