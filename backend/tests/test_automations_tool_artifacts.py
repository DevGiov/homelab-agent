"""save_artifact: tipo del contenuto dall'estensione e nomi di file che non si sovrascrivono."""
from app.registry import automations_tool
from app.registry.automations_tool import artifact_mime_type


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
    assert a["storage_uri"] != b["storage_uri"]
    assert a["mime_type"] == b["mime_type"] == "text/html"
    assert [d["mime_type"] for d in saved] == ["text/html", "text/html"]
    assert (tmp_path / "artifacts" / a["storage_uri"].rsplit("/", 1)[1]).read_text() == "<html>1</html>"
