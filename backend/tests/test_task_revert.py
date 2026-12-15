"""T3: gli effetti dei task e il ritorno indietro (docs/tasks/T3_CONTRACT.md, punti 1-3).

Il registry è quello vero con il calendario vero su un database temporaneo; il server MCP non c'è (nessun tool MCP). I
task si creano nel database e le chiamate "del task" girano con `gate.task_id_var` impostata, come nel lavoratore. La
parte Telegram usa il canale vero con la Bot API finta e il grafo finto di test_tasks."""
import uuid
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from test_channels import LINK_BASE, FakeChannel
from test_channels_t2 import bot, buttons  # noqa: F401
from test_tasks import _finished, _until, world  # noqa: F401
from test_telegram import callback, message

from app.agent import tool_catalog
from app.agent.execution_log import _PlanRun
from app.api.main import api
from app.calendar import db as calendar_db
from app.calendar import labels as calendar_labels
from app.channels import hub as hub_module
from app.channels.base import Capabilities
from app.channels.hub import GONE, REVERT_KEPT, REVERTING, ChannelHub
from app.core.config import settings
from app.memory import thread_store
from app.registry import manager as registry_module
from app.registry.base import BaseToolRegistry
from app.registry.manager import ToolRegistryManager
from app.registry.mcp import MCPRegistry
from app.security import approvals, permissions
from app.security.flows import PUBLIC_TAG, Label
from app.tasks import gate, store
from app.tasks import manager as manager_module
from app.tasks.manager import REVERT_MANUAL, REVERT_NEEDS_CONFIRMATION, REVERT_UNDONE, TaskManager

INTERNAL = {"label": "internal", "untrusted": False, "reasons": ["test"]}
CAL = ["calendar", "widgets"]


class WidgetRegistry(BaseToolRegistry):
    """Un registry con un tool che modifica senza dichiarazione e uno che "non trova" l'oggetto."""

    name = "widgets"

    def get_tools(self):
        return [{"name": "frob_widget", "description": "", "parameters": {}},
                {"name": "unfrob_widget", "description": "", "parameters": {}}]

    def execute_tool(self, tool_name, args):
        if tool_name == "unfrob_widget":
            return {"error": f"Widget {args.get('id')} not found"}
        return {"ok": True}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Calendario temporaneo, registry nuovo (senza MCP) usato da tutti, TaskManager nuovo."""
    db_path = str(tmp_path / "calendar.db")
    calendar_db.init_calendar_db(db_path)
    monkeypatch.setattr(calendar_db, "get_db_path", lambda: db_path)
    monkeypatch.setattr(MCPRegistry, "get_tools", lambda self: [])
    registry = ToolRegistryManager()
    registry.register_registry(WidgetRegistry())
    monkeypatch.setattr(registry_module, "get_registry_manager", lambda: registry)
    monkeypatch.setattr("app.agent.execution_log.get_registry_manager", lambda: registry)
    monkeypatch.setattr("app.agent.mode_policy.get_mode_policy",
                        lambda mode: type("P", (), {"allowed_registries": ["mcp", *CAL]})())
    monkeypatch.setattr("app.agent.execution_log.get_mode_policy",
                        lambda mode: type("P", (), {"allowed_registries": ["mcp", *CAL]})())
    monkeypatch.setattr(manager_module, "_manager", TaskManager())
    return registry


@contextmanager
def in_task(task_id):
    token = gate.task_id_var.set(task_id)
    try:
        yield
    finally:
        gate.task_id_var.reset(token)


def new_task(status=store.WORKING, security="dangerous", channel=None, chat=None, tag=INTERNAL):
    thread_id = f"t-revert-{uuid.uuid4().hex[:10]}"
    task = store.create(thread_id, "sistema il calendario", "act", {"security_mode": security}, None, tag,
                        channel, chat)
    if status != store.SUBMITTED:
        store.set_status(task["task_id"], status)
    return store.get(task["task_id"])


def run(registry, tool, args, security="dangerous", **kw):
    return registry.execute_tool(tool, args, CAL, thread_id="t", security_mode=security, **kw)


def effects(task_id):
    return [e["data"] for e in store.events(task_id) if e["type"] == "effect"]


def reverts(task_id):
    return [e["data"] for e in store.events(task_id) if e["type"] == "revert"]


def finish(task_id):
    store.set_status(task_id, store.COMPLETED)


def create(registry, summary, start="2026-12-03T20:00:00", **extra):
    return run(registry, "calendar_create_event", {"summary": summary, "start_time": start, **extra})


def revert_message(thread_id):
    assert _until(lambda: any(m["content"].startswith(REVERT_UNDONE) for m in thread_store.get_thread_messages(thread_id)))
    return next(m for m in thread_store.get_thread_messages(thread_id) if m["content"].startswith(REVERT_UNDONE))


# --- Effetti (punto 1) ----------------------------------------------------------------------------------

def test_a_created_event_is_an_effect_with_the_delete_as_inverse(env):
    task = new_task()
    with in_task(task["task_id"]):
        res = create(env, "Cena con Anna", location="Trattoria")

    [effect] = effects(task["task_id"])
    assert effect == {"tool": "calendar_create_event", "args": {"summary": "Cena con Anna", "start_time": "2026-12-03T20:00:00",
                                                               "location": "Trattoria"},
                      "summary": effect["summary"], "inverse": {"tool": "calendar_delete_event", "args": {"event_id": res["uid"]}},
                      "reversible": True, "note": None}
    assert effect["summary"].startswith("calendar_create_event(") and "Cena con Anna" in effect["summary"]
    assert len(effect["summary"]) <= 160


def test_a_batch_records_one_effect_per_created_event_and_leaves_the_duplicates(env):
    existing = create(env, "Dentista", "2026-12-04T09:00:00")
    task = new_task()
    batch = [{"summary": "Dentista", "start_time": "2026-12-04T09:00:00"},
             {"summary": "Palestra", "start_time": "2026-12-04T18:00:00"},
             {"summary": "Cinema", "start_time": "2026-12-05T21:00:00"}]
    with in_task(task["task_id"]):
        res = run(env, "calendar_create_event", {"events": batch})

    assert res["duplicates_count"] == 1
    created = [r["uid"] for r in res["results"] if not r["duplicate"]]
    recorded = effects(task["task_id"])
    assert [e["inverse"] for e in recorded] == [{"tool": "calendar_delete_event", "args": {"event_id": uid}} for uid in created]
    assert [e["args"] for e in recorded] == batch[1:]
    assert existing["uid"] not in str(recorded)
    # Un lotto di soli duplicati non ha cambiato nulla: nessun effetto
    other = new_task()
    with in_task(other["task_id"]):
        run(env, "calendar_create_event", {"events": batch[:1]})
    assert effects(other["task_id"]) == []


def test_update_and_delete_read_the_state_before(env):
    ev = create(env, "Riunione", "2026-12-07T10:00:00", location="Sala A", description="ordine del giorno")["event"]
    gone = create(env, "Aperitivo", "2026-12-08T19:00:00", location="Bar")["event"]
    task = new_task()
    with in_task(task["task_id"]):
        run(env, "calendar_update_event", {"event_id": ev["uid"], "summary": "Riunione spostata",
                                           "start_time": "2026-12-09T15:00:00", "end_time": "2026-12-09T16:00:00",
                                           "location": "Sala B"})
        run(env, "calendar_delete_event", {"event_id": gone["uid"]})

    update, delete = effects(task["task_id"])
    assert update["inverse"] == {"tool": "calendar_update_event", "args": {
        "event_id": ev["uid"], "summary": "Riunione", "start_time": ev["dtstart"], "end_time": ev["dtend"],
        "location": "Sala A", "description": "ordine del giorno", "category": ev["category"], "status": ev["status"]}}
    assert delete["inverse"]["tool"] == tool_catalog.CALENDAR_RESTORE
    assert delete["inverse"]["args"]["event"]["uid"] == gone["uid"]
    assert delete["inverse"]["args"]["event"]["summary"] == "Aperitivo" and delete["reversible"]


def test_reads_failures_and_calls_outside_a_task_are_not_effects(env):
    ev = create(env, "Cena", "2026-12-10T20:00:00")
    task = new_task()
    with in_task(task["task_id"]):
        run(env, "calendar_list_events", {})
        run(env, "calendar_get_event", {"event_id": ev["uid"]})
        assert run(env, "calendar_update_event", {"event_id": "ev_nessuno", "summary": "x"})["status"] == "not_found"
        # Una chiamata che annulla (rollback, ritorno indietro) non è un effetto
        run(env, "calendar_update_event", {"event_id": ev["uid"], "summary": "y"}, compensation=True)
    run(env, "calendar_update_event", {"event_id": ev["uid"], "summary": "z"})  # fuori da un task
    assert effects(task["task_id"]) == []


def test_a_modifying_tool_without_declaration_is_to_undo_by_hand(env):
    task = new_task()
    with in_task(task["task_id"]):
        run(env, "frob_widget", {"id": 7})

    [effect] = effects(task["task_id"])
    assert effect["reversible"] is False and effect["inverse"] is None
    assert effect["note"] == "da annullare a mano" and effect["summary"] == 'frob_widget("id": 7)'


def test_the_restore_tool_is_internal(env):
    tools = [t["name"] for t in env.get_tools_for_mode(["calendar"])]
    assert "calendar_delete_event" in tools and tool_catalog.CALENDAR_RESTORE not in tools
    event = {"uid": "ev_fuori", "summary": "Non dal modello", "dtstart": "2026-12-01T10:00:00", "dtend": "2026-12-01T11:00:00"}
    res = run(env, tool_catalog.CALENDAR_RESTORE, {"event": event})
    assert res["tool_not_found"] and calendar_db.get_event("ev_fuori") is None
    assert run(env, tool_catalog.CALENDAR_RESTORE, {"event": event}, compensation=True)["status"] == "restored"
    assert calendar_db.get_event("ev_fuori")["summary"] == "Non dal modello"


# --- Tornare indietro (punto 2) ---------------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api)


def test_the_revert_api_codes(env, client):
    assert client.post("/v1/tasks/tsk_nessuno/revert").status_code == 404
    task = new_task()
    with in_task(task["task_id"]):
        create(env, "Cena")
        run(env, "frob_widget", {})
    res = client.post(f"/v1/tasks/{task['task_id']}/revert")
    assert res.status_code == 409 and res.json()["detail"] == {"code": "task_active"}

    finish(task["task_id"])
    summary = client.get(f"/v1/tasks/{task['task_id']}").json()
    assert summary["effects"] == {"total": 2, "reversible": 1} and summary["reverted_at"] is None
    res = client.post(f"/v1/tasks/{task['task_id']}/revert")
    assert res.status_code == 202
    assert res.json()["task_id"] == task["task_id"] and res.json()["reverted_at"] and res.json()["status"] == "completed"
    revert_message(task["thread_id"])
    res = client.post(f"/v1/tasks/{task['task_id']}/revert")
    assert res.status_code == 409 and res.json()["detail"] == {"code": "already_reverted"}
    # Il task resta nel suo stato finale; l'effetto annullato non conta più tra i reversibili
    after = client.get(f"/v1/tasks/{task['task_id']}").json()
    assert after["status"] == "completed" and after["effects"] == {"total": 2, "reversible": 0}

    only_manual = new_task()
    with in_task(only_manual["task_id"]):
        run(env, "frob_widget", {})
    store.set_status(only_manual["task_id"], store.FAILED, reason="x")
    res = client.post(f"/v1/tasks/{only_manual['task_id']}/revert")
    assert res.status_code == 409 and res.json()["detail"] == {"code": "nothing_to_revert"}
    nothing = new_task(store.CANCELED)
    assert client.post(f"/v1/tasks/{nothing['task_id']}/revert").json()["detail"] == {"code": "nothing_to_revert"}


def test_revert_runs_the_inverses_last_to_first_and_restores_the_calendar(env, client, monkeypatch):
    kept = create(env, "Riunione", "2026-12-07T10:00:00", location="Sala A", description="odg", category="work")["event"]
    deleted = create(env, "Aperitivo", "2026-12-08T19:00:00", location="Bar", description="con Luca", category="social",
                     reminder_minutes=30)["event"]
    task = new_task()
    with in_task(task["task_id"]):
        created = create(env, "Cena", "2026-12-03T20:00:00")
        run(env, "calendar_update_event", {"event_id": kept["uid"], "summary": "Riunione spostata", "location": "Sala B",
                                           "start_time": "2026-12-09T15:00:00", "end_time": "2026-12-09T16:00:00"})
        run(env, "calendar_delete_event", {"event_id": deleted["uid"]})
        run(env, "frob_widget", {"id": 1})
    finish(task["task_id"])
    seen = []
    execute = env.execute_tool

    def spy(tool, args, registries, **kw):
        seen.append((tool, kw.get("task"), kw.get("compensation"), kw.get("security_mode")))
        return execute(tool, args, registries, **kw)

    monkeypatch.setattr(env, "execute_tool", spy)

    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    msg = revert_message(task["thread_id"])

    assert [s[0] for s in seen] == [tool_catalog.CALENDAR_RESTORE, "calendar_update_event", "calendar_delete_event"]
    assert all(s[1:] == ("Annulla: sistema il calendario", True, "dangerous") for s in seen)
    effect_ids = [e["id"] for e in store.events(task["task_id"]) if e["type"] == "effect"]
    assert [r["effect"] for r in reverts(task["task_id"])] == effect_ids[::-1]
    assert [(r["tool"], r["ok"]) for r in reverts(task["task_id"])] == [
        ("frob_widget", False), (tool_catalog.CALENDAR_RESTORE, True), ("calendar_update_event", True),
        ("calendar_delete_event", True)]
    assert calendar_db.get_event(created["uid"]) is None
    restored_update = calendar_db.get_event(kept["uid"])
    for field in ("summary", "dtstart", "dtend", "location", "description", "category", "status"):
        assert restored_update[field] == kept[field], field
    restored = calendar_db.get_event(deleted["uid"])
    for field in ("summary", "dtstart", "dtend", "location", "description", "category", "status", "calendar_id",
                  "reminder_minutes", "all_day", "importance"):
        assert restored[field] == deleted[field], field
    # Il messaggio nella conversazione di partenza, del task
    assert msg["task_id"] == task["task_id"]
    lines = msg["content"].split("\n")
    assert lines[0] == REVERT_UNDONE and len([line for line in lines[1:4] if line.startswith("- calendar_")]) == 3
    assert lines[-2:] == [REVERT_MANUAL, '- frob_widget("id": 1)']


def test_a_task_that_organises_labels_is_reverted_with_the_label_tools(env, client):
    """W20: creare etichette, assegnarle a molti eventi, ricolorarne una ed eliminarne un'altra si annulla dal task."""
    evs = [create(env, f"Turno {i}", f"2026-12-{10 + i:02d}T20:00:00")["uid"] for i in range(4)]
    run(env, "calendar_create_label", {"name": "Vecchia", "color": "gray"})
    run(env, "calendar_label_events", {"label": "Vecchia", "event_ids": evs[:2]})
    task = new_task()
    with in_task(task["task_id"]):
        run(env, "calendar_create_label", {"name": "Assenze", "color": "red"})
        run(env, "calendar_label_events", {"label": "assenze", "event_ids": evs})
        run(env, "calendar_update_label", {"label": "Assenze", "name": "Assenze 2026", "color": "blue"})
        run(env, "calendar_delete_label", {"label": "Vecchia"})
        run(env, "calendar_list_labels", {})  # una lettura non è un effetto
    finish(task["task_id"])

    recorded = effects(task["task_id"])
    assert [e["tool"] for e in recorded] == ["calendar_create_label", "calendar_label_events", "calendar_label_events",
                                             "calendar_update_label", "calendar_delete_label"]
    assert all(e["reversible"] for e in recorded)
    # Un'inversa per ogni etichetta di prima: i primi due eventi tornano a "Vecchia", gli altri senza etichetta
    assert [(e["inverse"]["tool"], e["inverse"]["args"]) for e in recorded] == [
        ("calendar_delete_label", {"label": "Assenze"}),
        ("calendar_label_events", {"label": "Vecchia", "event_ids": evs[:2]}),
        ("calendar_label_events", {"label": "", "event_ids": evs[2:]}),
        ("calendar_update_label", {"label": "Assenze 2026", "name": "Assenze", "color": "red"}),
        (tool_catalog.CALENDAR_RESTORE_LABEL, {"name": "Vecchia", "color": "#6b7280", "event_ids": []})]

    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    revert_message(task["thread_id"])
    # Dall'ultimo al primo: prima torna "Vecchia", poi si può rimetterla agli eventi; "Assenze" si elimina per ultima
    assert [(r["tool"], r["ok"]) for r in reverts(task["task_id"])] == [
        (tool_catalog.CALENDAR_RESTORE_LABEL, True), ("calendar_update_label", True), ("calendar_label_events", True),
        ("calendar_label_events", True), ("calendar_delete_label", True)]
    assert {lab["name"]: lab["color"] for lab in calendar_labels.list_labels()} == {"Vecchia": "#6b7280"}
    assert [(calendar_db.get_event(u)["label"] or {}).get("name") for u in evs] == ["Vecchia", "Vecchia", None, None]


def test_the_users_revert_confirms_the_inverses_in_normal_mode(env, client):
    """Il ritorno indietro chiesto e confermato dall'utente vale come conferma delle inverse: in modalità normale
    calendar_delete_event (che chiederebbe conferma) viene eseguito."""
    task = new_task(security="normal")
    with in_task(task["task_id"]):
        created = create(env, "Cena", "2026-12-03T20:00:00")  # VIEW: nessuna conferma
    finish(task["task_id"])

    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    msg = revert_message(task["thread_id"])

    assert calendar_db.get_event(created["uid"]) is None
    [revert] = reverts(task["task_id"])
    assert revert["ok"] is True
    assert REVERT_MANUAL not in msg["content"]
    assert _until(lambda: store.summary(store.get(task["task_id"]))["revert_done"] is True)


def test_a_blocked_tool_stays_blocked_in_the_revert(env, client):
    from app.mcp import store as mcp_store
    task = new_task(security="normal")
    with in_task(task["task_id"]):
        created = create(env, "Cena", "2026-12-03T20:00:00")
    finish(task["task_id"])
    mcp_store.save_tool_setting("calendar_delete_event", mcp_store.ToolSetting(enabled=True, risk="blocked"))
    try:
        assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
        msg = revert_message(task["thread_id"])
    finally:
        mcp_store.save_tool_setting("calendar_delete_event", mcp_store.ToolSetting())

    assert calendar_db.get_event(created["uid"]) is not None
    [revert] = reverts(task["task_id"])
    assert revert["ok"] is False and REVERT_MANUAL in msg["content"]


def test_an_inverse_that_still_needs_an_approval_is_not_run_and_is_listed_by_hand(env, client, monkeypatch):
    """Un'approvazione che nessuna modalità salta (un'uscita di dati): l'inversa non parte, la richiesta si chiude."""
    closed = []
    resolve = approvals.resolve_approval
    monkeypatch.setattr(approvals, "resolve_approval",
                        lambda request_id, **kw: closed.append((request_id, kw)) or resolve(request_id, **kw))
    task = new_task(security="normal")
    with in_task(task["task_id"]):
        created = create(env, "Cena", "2026-12-03T20:00:00")
    finish(task["task_id"])
    req = approvals.create_approval_request("calendar_delete_event", {"event_id": created["uid"]},
                                            thread_id=task["thread_id"], mode="revert", risk_reason="uscita di dati")
    monkeypatch.setattr(env, "execute_tool",
                        lambda *a, **kw: {"approval_required": True, "request_id": req.request_id})

    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    msg = revert_message(task["thread_id"])

    assert calendar_db.get_event(created["uid"]) is not None
    [revert] = reverts(task["task_id"])
    assert revert["ok"] is False and revert["error"] == REVERT_NEEDS_CONFIRMATION
    assert closed == [(req.request_id, {"action": "deny", "resolved_by": "system:revert"})]
    assert REVERT_MANUAL in msg["content"] and REVERT_NEEDS_CONFIRMATION in msg["content"]


def test_an_object_already_gone_counts_as_undone(env, client):
    # Dati pubblici: l'inversa verso un tool esterno non è un'uscita da confermare
    task = new_task(tag=PUBLIC_TAG.to_dict())
    with in_task(task["task_id"]):
        created = create(env, "Cena", "2026-12-03T20:00:00")
    finish(task["task_id"])
    calendar_db.delete_event(created["uid"])  # l'utente l'ha già tolto
    # Un "not found" di un altro tool vale lo stesso
    store.add_event(task["task_id"], "effect", {"tool": "frob_widget", "args": {}, "summary": "frob", "reversible": True,
                                                "note": None, "inverse": {"tool": "unfrob_widget", "args": {"id": 3}}})

    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    msg = revert_message(task["thread_id"])

    assert [(r["tool"], r["ok"]) for r in reverts(task["task_id"])] == [("unfrob_widget", True), ("calendar_delete_event", True)]
    assert REVERT_MANUAL not in msg["content"]


def test_an_inverse_that_fails_is_listed_by_hand_with_the_reason(env, client):
    task = new_task()
    store.add_event(task["task_id"], "effect", {"tool": "frob_widget", "args": {}, "summary": "frob", "reversible": True,
                                                "note": None, "inverse": {"tool": "missing_tool", "args": {}}})
    finish(task["task_id"])
    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    msg = revert_message(task["thread_id"])
    [revert] = reverts(task["task_id"])
    assert revert["ok"] is False and "non trovato o non consentito" in revert["error"]
    assert "- frob (Tool 'missing_tool' non trovato" in msg["content"]


def test_the_revert_of_a_channel_task_is_notified_there(env, client, monkeypatch):
    monkeypatch.setattr(settings, "web_ui_url", LINK_BASE)
    hub = ChannelHub()
    channel = FakeChannel(capabilities=Capabilities(max_message_length=500, text_format="markdown", buttons=True,
                                                    clearance=Label.INTERNAL))
    hub.register(channel)
    monkeypatch.setattr(hub_module, "_hub", hub)
    task = new_task(channel="fake", chat="c1")
    with in_task(task["task_id"]):
        create(env, "Cena", "2026-12-03T20:00:00")
    finish(task["task_id"])

    assert client.post(f"/v1/tasks/{task['task_id']}/revert").status_code == 202
    msg = revert_message(task["thread_id"])
    assert _until(lambda: channel.sent)
    assert channel.texts("c1") == [msg["content"]]
    # Dopo il ritorno indietro la notifica non porta più il pulsante
    assert channel.sent[0][1].actions == []


# --- Il rollback dei piani usa le stesse dichiarazioni -----------------------------------------------------

def test_a_plan_rollback_uses_the_state_before_and_marks_the_effects_undone(env):
    ev = create(env, "Riunione", "2026-12-07T10:00:00", location="Sala A")["event"]
    task = new_task()
    plan = {"steps": [
        {"id": 1, "tool": "calendar_update_event", "args": {"event_id": ev["uid"], "location": "Sala B"},
         "description": "Sposta la riunione"},
        {"id": 2, "tool": "calendar_update_event", "args": {"event_id": "ev_nessuno", "summary": "x"}, "depends_on": 1,
         "description": "Passo che fallisce"},
    ]}
    with in_task(task["task_id"]):
        out = _PlanRun(plan, "t", "t-plan", "dangerous", None, meta={"task_id": task["task_id"]}, tag=PUBLIC_TAG).advance()

    assert "Rollback step 1" in out["final_response"]
    assert calendar_db.get_event(ev["uid"])["location"] == "Sala A"
    [effect] = [e for e in store.events(task["task_id"]) if e["type"] == "effect"]
    assert reverts(task["task_id"]) == [{"tool": "calendar_update_event", "ok": True, "error": None,
                                         "effect": effect["id"], "by": "rollback"}]
    finish(task["task_id"])
    assert store.summary(store.get(task["task_id"]))["effects"] == {"total": 1, "reversible": 0}
    with pytest.raises(manager_module.TaskCommandError, match="nothing_to_revert"):
        manager_module.get_manager().revert(task["task_id"])


@pytest.mark.parametrize("tool, args, result, inverse", [
    ("allocate_ip", {"vmid": 200}, {"ip": "10.0.0.9"}, ("proxmox-mcp__release_ip", {"ip": "10.0.0.9"})),
    ("create_lxc_from_template", {"name": "x"}, {"data": {"vmid": 251}}, ("proxmox-mcp__stop_container", {"vmid": "251"})),
    ("add_pihole_dns_record", {"domain": "a.lab", "target_ip": "10.0.0.9"}, {"ok": True},
     ("proxmox-mcp__delete_pihole_dns_record", {"domain": "a.lab", "target_ip": "10.0.0.9"})),
    ("create_npm_proxy_host", {"domain": "a.lab"}, {"id": 4}, ("proxmox-mcp__delete_npm_proxy_host", {"domain": "a.lab"})),
])
def test_the_proxmox_declarations_keep_their_compensations(tool, args, result, inverse):
    for name in (tool, f"proxmox-mcp__{tool}"):
        assert tool_catalog.get_rollback_info(name) == {"reversible": True}
        assert tool_catalog.inverse_calls(name, args, result, None) == [{"tool": inverse[0], "args": inverse[1]}]
    for name in ("exec_lxc_command", "proxmox-mcp__list_containers", "release_ip"):
        assert tool_catalog.get_rollback_info(name) == {"reversible": False}
        assert tool_catalog.inverse_calls(name, {}, {}, None) is None


# --- Telegram (punto 3) ----------------------------------------------------------------------------------

def test_the_end_of_a_task_with_reversible_effects_has_the_revert_button(world, bot, env):  # noqa: F811
    text = "metti la cena in calendario"
    world.routes[text] = "act"

    def subgraph(state):
        create(env, "Cena", "2026-12-03T20:00:00")
        return {"final_response": "Cena messa in calendario.", "tag": INTERNAL}

    world.behaviours[text] = subgraph
    # L'inversa (calendar_delete_event) chiede conferma in modalità normale: l'utente l'ha permessa per la chat
    permissions.grant_permission("calendar_delete_event", "thread", thread_id=bot.thread())
    bot.take(message(1, bot.alice, text))
    task_id = bot.task_of()["task_id"]
    _finished(task_id)
    assert _until(lambda: bot.to(bot.alice)[-1]["text"] == "Cena messa in calendario.")
    done = bot.to(bot.alice)[-1]
    assert buttons(done) == [("Annulla le modifiche", f"task:revert:{task_id}")]

    # Un'altra chat non può annullare
    for n, action in enumerate(("revert", "revert_yes"), start=2):
        bot.take(callback(n, bot.bob, f"task:{action}:{task_id}"))
    assert bot.answers() == [GONE, GONE] and bot.to(bot.bob) == [] and store.get(task_id)["reverted_at"] is None

    # Due tocchi, come "Annulla": il primo chiede conferma, "No" non tocca nulla
    bot.take(callback(4, bot.alice, f"task:revert:{task_id}"))
    question = bot.to(bot.alice)[-1]
    # Il livello del task (internal) può andare su Telegram: la conferma elenca la modifica
    assert question["text"].startswith("Annullo le 1 modifiche del task?\n- calendar_create_event")
    assert question["text"].endswith("Quelle senza un'inversa restano: te le elenco.")
    assert buttons(question) == [("Sì, annulla", f"task:revert_yes:{task_id}"), ("No", f"task:revert_no:{task_id}")]
    bot.take(callback(5, bot.alice, f"task:revert_no:{task_id}"))
    assert bot.answers()[-1] == REVERT_KEPT and store.get(task_id)["reverted_at"] is None

    bot.take(callback(6, bot.alice, f"task:revert_yes:{task_id}"))
    assert bot.answers()[-1] == REVERTING
    assert _until(lambda: bot.to(bot.alice)[-1]["text"].startswith(REVERT_UNDONE))
    assert buttons(bot.to(bot.alice)[-1]) == []
    assert calendar_db.list_events() == []
    bot.take(callback(7, bot.alice, f"task:revert_yes:{task_id}"))
    assert bot.answers()[-1] == "Le modifiche del task sono già state annullate."


def test_a_task_without_reversible_effects_has_no_revert_button(world, bot, env):  # noqa: F811
    world.routes["ciao task"] = "act"
    world.results["ciao task"] = {"final_response": "Niente da fare.", "tag": INTERNAL}
    bot.take(message(1, bot.alice, "ciao task"))
    task_id = bot.task_of()["task_id"]
    _finished(task_id)
    assert _until(lambda: bot.to(bot.alice)[-1]["text"] == "Niente da fare.")
    assert buttons(bot.to(bot.alice)[-1]) == []
    bot.take(callback(2, bot.alice, f"task:revert:{task_id}"))
    assert bot.answers()[-1] == "Il task non ha modifiche da annullare."


def test_undoing_an_update_restores_the_label_only_when_the_update_changed_it():
    before = {"uid": "ev1", "summary": "Turno", "label": {"id": 3, "name": "Lavoro teatro", "color": "#f97316"}}
    undo = tool_catalog._updated_event({"event_id": "ev1", "label": "Altro"}, {}, before)
    assert undo[0]["args"]["label"] == "Lavoro teatro"
    # Senza etichetta prima, l'annullamento la toglie ("")
    undo = tool_catalog._updated_event({"event_id": "ev1", "label": "Altro"}, {}, {**before, "label": None})
    assert undo[0]["args"]["label"] == ""
    # Una modifica che non tocca l'etichetta non la rimette
    undo = tool_catalog._updated_event({"event_id": "ev1", "summary": "Turno extra"}, {}, before)
    assert "label" not in undo[0]["args"]
