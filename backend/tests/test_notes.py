# ruff: noqa: F401, F811
# Le fixture del runner finto si importano per nome: pytest le trova nel modulo
"""Gli appunti (docs/tasks/T7_3_CONTRACT.md): archivio e API, etichette, progetti dagli appunti, tool, modalità delle chat,
`/note` e conversazioni eliminate. Il runner è finto, nessun modello, nessuna rete."""
import sqlite3
import threading
import uuid

import pytest
from test_channels import env
from test_projects import (
    PRIVATE_TEXT,
    SECRET_TEXT,
    ProjectsRunner,
    _clean_projects,
    _clean_settings,
    client,
    fake,
    on,
)
from test_tasks import INTERNAL, _until, thread, world

from app.agent import execution_log, mode_router, tool_groups, turn_resume
from app.agent.mode_policy import get_mode_policy
from app.agent.nodes import delegate
from app.api import agent_runner
from app.core.config import settings
from app.devices import origin
from app.memory import chat_modes, episodes
from app.notes import service, store
from app.projects import store as pstore
from app.registry import notes_tool
from app.registry.manager import ToolRegistryManager
from app.registry.memory import MemoryRegistry
from app.security import approvals, flows
from app.security.flows import Label


def wipe_notes():
    with sqlite3.connect(settings.tasks_db_path) as conn:
        for table in ("notes", "note_dismissals", "note_state"):
            conn.execute(f"DELETE FROM {table}")


@pytest.fixture(autouse=True)
def _clean_notes():
    wipe_notes()
    yield
    wipe_notes()


def note(text="Guardare i prezzi degli scaffali per la cantina", **over):
    fields = {"origin": "web", "tag": flows.tag_of(Label.INTERNAL, "appunto"), **over}
    return service.add(text, **fields)[0]


def err(res):
    return res.json()["detail"]


def thread_id():
    return f"t-note-{uuid.uuid4().hex[:10]}"


def run(tool, args=None, thread="t-note-chat", *, tag=flows.PUBLIC_TAG, security="normal", **kwargs):
    return ToolRegistryManager().execute_tool(tool, args or {}, ["notes"], thread_id=thread, mode="act",
                                              security_mode=security, tag=tag, **kwargs)


@pytest.fixture
def current(monkeypatch):
    """Il tool sa in quale conversazione gira (il loop la imposta)."""
    from app.registry.base import current_thread_var

    tokens = []

    def use(thread):
        tokens.append(current_thread_var.set(thread))
        return thread

    yield use
    for token in reversed(tokens):
        current_thread_var.reset(token)


@pytest.fixture
def incognito():
    token = chat_modes.incognito_var.set(True)
    yield
    chat_modes.incognito_var.reset(token)


# --- Archivio e API (punti 1 e 5) --------------------------------------------------------------------

def test_a_note_is_created_from_the_page_and_the_same_text_is_not_doubled(client):
    first = client.post("/v1/notes", json={"text": "  Studiare  le API dei sensori "})
    assert first.status_code == 201 and first.json()["created"] is True
    saved = first.json()["note"]
    assert saved["id"].startswith("note_") and len(saved["id"]) == 21
    assert (saved["text"], saved["origin"], saved["label"], saved["untrusted"], saved["status"], saved["project_slug"]) \
        == ("Studiare  le API dei sensori", "web", "internal", False, "open", None)

    again = client.post("/v1/notes", json={"text": "studiare le api dei SENSORI"})
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["note"]["id"] == saved["id"]
    assert client.get("/v1/notes").json()["total"] == 1


@pytest.mark.parametrize("text", ["", "   ", "x" * 2001])
def test_the_text_is_validated_on_create_and_on_change(client, text):
    res = client.post("/v1/notes", json={"text": text})
    assert res.status_code == 422 and err(res)["code"] == "invalid"
    saved = note()
    res = client.patch(f"/v1/notes/{saved['id']}", json={"text": text})
    assert res.status_code == 422 and err(res)["code"] == "invalid"
    assert client.post("/v1/notes", json={"text": "y" * 2000}).status_code == 201


def test_the_list_is_newest_first_with_status_words_and_pages(client):
    old, city, gone = note("Prima idea"), note("Gita nella Città Alta"), note("Vecchia cosa")
    client.patch(f"/v1/notes/{gone['id']}", json={"status": "archived"})

    listed = client.get("/v1/notes").json()
    assert [n["id"] for n in listed["notes"]] == [city["id"], old["id"]] and listed["total"] == 2
    assert [n["id"] for n in client.get("/v1/notes?status=archived").json()["notes"]] == [gone["id"]]
    assert client.get("/v1/notes?status=all").json()["total"] == 3
    assert client.get("/v1/notes", params={"query": "città gita"}).json()["notes"][0]["id"] == city["id"]
    assert client.get("/v1/notes", params={"query": "città idea"}).json()["total"] == 0
    page = client.get("/v1/notes?limit=1&offset=1").json()
    assert [n["id"] for n in page["notes"]] == [old["id"]] and page["total"] == 2
    assert "isolated" not in page["notes"][0] and "claim_slug" not in page["notes"][0]


def test_a_note_is_changed_archived_reopened_and_deleted(client):
    saved, other = note("Uno"), note("Due")
    changed = client.patch(f"/v1/notes/{saved['id']}", json={"text": "Uno rivisto"}).json()
    assert changed["text"] == "Uno rivisto"
    assert client.patch(f"/v1/notes/{saved['id']}", json={"status": "archived"}).json()["status"] == "archived"
    assert client.patch(f"/v1/notes/{saved['id']}", json={"status": "used"}).status_code == 422
    # Riaprire o correggere un appunto non ne fa un doppione di un aperto
    client.patch(f"/v1/notes/{other['id']}", json={"text": "uno RIVISTO"})
    res = client.patch(f"/v1/notes/{saved['id']}", json={"status": "open"})
    assert res.status_code == 422 and err(res)["code"] == "invalid"

    assert client.delete(f"/v1/notes/{saved['id']}").status_code == 204
    for res in (client.delete(f"/v1/notes/{saved['id']}"), client.patch("/v1/notes/note_0", json={"text": "a"})):
        assert res.status_code == 404 and err(res)["code"] == "note_not_found"


def test_a_note_in_a_project_cannot_be_changed(client):
    saved = note()
    store.mark_used([saved["id"]], "cantina")
    for change in ({"text": "altro"}, {"status": "archived"}, {"status": "open"}):
        res = client.patch(f"/v1/notes/{saved['id']}", json=change)
        assert res.status_code == 409 and err(res)["code"] == "note_used"


def test_every_route_needs_the_api_key(client, monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "chiave-di-prova")
    calls = [client.get("/v1/notes"), client.post("/v1/notes", json={"text": "a"}),
             client.patch("/v1/notes/note_0", json={}), client.delete("/v1/notes/note_0"),
             client.post("/v1/notes/project", json={"note_ids": ["a"], "title": "t"}), client.post("/v1/notes/suggest")]
    assert [r.status_code for r in calls] == [401] * len(calls)


# --- Le etichette ------------------------------------------------------------------------------------

def test_personal_data_raises_the_label_and_it_never_goes_down(client):
    saved = client.post("/v1/notes", json={"text": PRIVATE_TEXT}).json()["note"]
    assert saved["label"] == "private"
    assert client.patch(f"/v1/notes/{saved['id']}", json={"text": "Niente di personale"}).json()["label"] == "private"

    plain = note("Comprare i ganci")
    assert client.patch(f"/v1/notes/{plain['id']}", json={"text": PRIVATE_TEXT + " Bis."}).json()["label"] == "private"


def test_a_typed_secret_stays_private_for_the_local_model():
    assert note(f"Il token è {SECRET_TEXT}")["label"] == "private"


def test_the_same_text_from_a_more_private_source_raises_the_label():
    note("Rifare la parete")
    again, created = service.add("rifare la parete", origin="chat", tag=flows.tag_of(Label.PRIVATE, "conversazione"))
    assert created is False and again["label"] == "private" and again["origin"] == "web"


# --- Un progetto dagli appunti (punti 4 e 5) ---------------------------------------------------------

def make(client, notes, **over):
    body = {"note_ids": [n["id"] for n in notes], "title": "Sistemare la cantina", "goal": "Avere la cantina in ordine."}
    return client.post("/v1/notes/project", json={**body, **over})


def posts(runner):
    return [c for c in runner.project_calls("POST") if c[1] == "/projects"]


def test_a_project_takes_the_notes_at_the_end_of_its_goal(client, on):
    a, b = note("Misurare l'umidità"), note("Prezzi degli\nscaffali")
    res = make(client, [a, b])

    assert res.status_code == 201, res.text
    project = res.json()["project"]
    assert project["slug"] == "sistemare-la-cantina" and project["phase"] == "draft"
    goal = on.files(project["slug"])["README.md"]
    assert f"Avere la cantina in ordine.\n\n- Misurare l'umidità <!-- {a['id']} -->" in goal
    assert f"\n- Prezzi degli scaffali <!-- {b['id']} -->" in goal
    for saved in (a, b):
        assert (store.get(saved["id"])["status"], store.get(saved["id"])["project_slug"]) == ("used", project["slug"])


def test_the_notes_of_a_project_must_exist_and_be_free(client, on):
    a, b = note("Uno"), note("Due")
    res = make(client, [a, {"id": "note_manca"}])
    assert res.status_code == 404 and err(res)["code"] == "note_not_found"
    assert make(client, [a], title="  ").status_code == 422
    assert make(client, []).status_code == 422
    assert make(client, [a]).status_code == 201
    res = make(client, [a, b], title="Un altro")
    assert res.status_code == 409 and err(res)["code"] == "note_used"
    assert len(posts(on)) == 1 and store.get(b["id"])["status"] == "open"


def test_a_private_note_leaves_only_with_allow_exit_even_if_its_text_says_nothing(client, on):
    """L'etichetta viene da dove l'appunto è nato, non da ciò che il testo lascia vedere."""
    saved = note("Parete da rifare", origin="chat", tag=flows.tag_of(Label.PRIVATE, "conversazione"))
    res = make(client, [saved])

    assert res.status_code == 409
    body = err(res)
    assert body["code"] == "flow_denied" and body["can_override"] is True and body["label"] == "private"
    assert posts(on) == [] and pstore.list_all() == [] and store.get(saved["id"])["status"] == "open"
    ok = make(client, [saved], allow_exit=True)
    assert ok.status_code == 201
    assert "exit_confirmed" in [e["type"] for e in pstore.events(ok.json()["project"]["slug"])]


def test_a_secret_note_never_leaves(client, on):
    saved = note(f"Il token è {SECRET_TEXT}")
    for allow in (False, True):
        res = make(client, [saved], allow_exit=allow)
        assert res.status_code == 409 and err(res)["can_override"] is False and err(res)["label"] == "secret"
    assert posts(on) == [] and store.get(saved["id"])["status"] == "open"


def test_without_the_runner_the_error_is_its_own_and_the_notes_stay_open(client, on):
    saved = note()
    on.fail_commit = True
    res = make(client, [saved])
    assert res.status_code == 502 and err(res)["code"] == "commit_failed"
    assert store.get(saved["id"])["status"] == "open"
    on.fail_commit = False
    assert make(client, [saved]).status_code == 201


def test_a_project_created_before_the_notes_were_marked_is_not_created_again(client, on, monkeypatch):
    a, b = note("Uno"), note("Due")
    real = store.mark_used
    monkeypatch.setattr(store, "mark_used", lambda *args: (_ for _ in ()).throw(RuntimeError("riavvio")))
    with pytest.raises(RuntimeError):
        make(client, [a, b])
    assert store.get(a["id"])["status"] == "open" and len(posts(on)) == 1
    monkeypatch.setattr(store, "mark_used", real)

    res = make(client, [a, b])
    assert res.status_code == 201 and res.json()["project"]["slug"] == "sistemare-la-cantina"
    assert len(posts(on)) == 1
    assert [store.get(n["id"])["status"] for n in (a, b)] == ["used", "used"]
    assert on.files("sistemare-la-cantina")["README.md"].count(a["id"]) == 1


def test_two_clicks_make_one_project(client, on, monkeypatch):
    saved = note()
    entered, release = threading.Event(), threading.Event()
    real = service.projects.create

    def slow(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(service.projects, "create", slow)
    outcomes = []

    def click(title):
        try:
            outcomes.append(service.project_from_notes([saved["id"]], title)["slug"])
        except service.NoteError as e:
            outcomes.append(e.code)

    first = threading.Thread(target=click, args=("Primo",))
    first.start()
    assert entered.wait(5)
    second = threading.Thread(target=click, args=("Secondo",))
    second.start()
    second.join(0.3)
    release.set()
    first.join(5)
    second.join(5)

    assert sorted(outcomes) == ["note_used", "primo"] and len(posts(on)) == 1


# --- I tool (punto 2) --------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["ask", "act", "plan"])
def test_both_tools_reach_the_model_in_their_group(mode):
    manager = ToolRegistryManager()
    mapping = tool_groups.tool_to_group(manager, get_mode_policy(mode).allowed_registries)
    assert mapping["note_add"] == mapping["note_list"] == "notes"
    assert "notes" in tool_groups.REGISTRY_DESCRIPTIONS


def test_a_reminder_without_a_time_is_described_as_a_note_and_not_as_a_memory_search():
    """Il modello sceglie dalle descrizioni: «ricordami che voglio…» annotava niente e cercava in memoria."""
    tools = {t["name"]: t["description"] for t in notes_tool.NotesRegistry().get_tools() + MemoryRegistry().get_tools()}
    assert "è un appunto da scrivere" in tools["note_add"] and "usa il calendario" in tools["note_add"]
    assert "note_add" in tools["recall_memory"] and "note_add" in tools["search_conversations"]
    assert "- Notes:" in mode_router.get_dynamic_capabilities_summary(force_refresh=True)


def test_in_a_call_noting_something_stays_in_the_turn():
    assert not delegate.should_delegate("always", "act", "quick", "voice", ["notes"])
    assert episodes.MEMORY_TOOLS >= {"note_add", "note_list"}


@pytest.mark.parametrize("security", ["normal", "auto", "safest"])
def test_noting_and_reading_need_no_confirmation(current, security):
    thread = current(thread_id())
    result = run("note_add", {"text": "Rifare la ringhiera"}, thread, security=security)
    assert result["created"] is True and result["message"] == service.SAVED and "ringhiera" not in str(result)
    assert run("note_list", thread=thread, security=security)["total"] == 1


def test_note_add_keeps_the_label_and_the_origin_of_the_call(current):
    thread = current(thread_id())
    tag = flows.tag_of(Label.PRIVATE, "web", untrusted=True)
    saved = store.get(run("note_add", {"text": "Provare la ricetta"}, thread, tag=tag)["note_id"])
    assert (saved["label"], saved["untrusted"], saved["origin"], saved["origin_thread"], saved["origin_name"]) \
        == ("private", True, "chat", thread, None)
    assert run("note_add", {"text": "provare la RICETTA"}, thread)["message"] == service.ALREADY_THERE
    assert run("note_add", {"text": " "}, thread)["code"] == "invalid"
    # In una chat pubblica resta dell'utente, come se l'avesse scritto nella pagina
    assert store.get(run("note_add", {"text": "Dipingere il cancello"}, thread)["note_id"])["label"] == "internal"


def test_note_add_says_where_it_was_asked(current):
    thread = current(thread_id())
    token = origin.channel_var.set("telegram")
    try:
        first = store.get(run("note_add", {"text": "Dal telefono"}, thread)["note_id"])
        device = origin.device_var.set({"name": "Cucina", "room": "cucina"})
        try:
            second = store.get(run("note_add", {"text": "Dalla cucina"}, thread)["note_id"])
        finally:
            origin.device_var.reset(device)
    finally:
        origin.channel_var.reset(token)
    assert (first["origin"], first["origin_name"]) == ("telegram", None)
    assert (second["origin"], second["origin_name"]) == ("device", "Cucina")


@pytest.mark.parametrize("delegation", ["never", "always"])
def test_the_channel_of_the_turn_reaches_the_tools_also_in_a_task(world, thread, delegation):
    seen = []
    world.routes["segna"] = "act"
    world.behaviours["segna"] = lambda state: (seen.append(origin.channel_var.get())
                                               or {"final_response": "ok", "tag": INTERNAL})
    agent_runner.submit_turn("segna", thread, model="m", channel="telegram", delegation=delegation)
    assert _until(lambda: seen == ["telegram"]), seen


def test_a_resumed_turn_keeps_its_channel(monkeypatch):
    seen = []
    monkeypatch.setattr(execution_log, "resume_plan", lambda *args: seen.append(origin.channel_var.get()) or {})
    meta = turn_resume.turn_meta({"thread_id": "t", "channel": "telegram"})
    token = origin.channel_var.set(None)
    try:
        turn_resume.resume_checkpoint({"kind": "plan", "state": {"meta": meta}}, "richiesta", True)
    finally:
        origin.channel_var.reset(token)
    assert seen == ["telegram"]


# --- Modalità delle chat ------------------------------------------------------------------------------

def test_in_an_isolated_chat_noting_asks_and_the_note_stays_there(current):
    thread = current(thread_id())
    chat_modes.set_modes(thread, isolated=True)
    asked = run("note_add", {"text": "Solo qui"}, thread, security="dangerous")
    assert asked.get("approval_required") and store.search("open")[1] == 0

    approvals.resolve_approval(asked["request_id"], action="approve")
    done = ToolRegistryManager().execute_approved_tool(asked["request_id"])
    assert store.get(done["note_id"])["origin_thread"] == thread
    assert run("note_list", thread=thread)["total"] == 1
    other = current(thread_id())
    assert run("note_list", thread=other)["notes"] == []


def test_in_incognito_noting_asks_and_the_note_has_no_conversation(current, incognito):
    thread = current(thread_id())
    assert run("note_add", {"text": "Di nascosto"}, thread).get("approval_required")
    saved = store.get(notes_tool.NotesRegistry().execute_tool("note_add", {"text": "Di nascosto"})["note_id"])
    assert saved["origin_thread"] is None and saved["isolated"] is True
    assert run("note_list", thread=thread)["notes"] == []


def test_a_note_of_incognito_is_read_by_no_chat_until_it_is_written_again(current):
    note("Di nascosto", origin="chat", isolated=True)
    thread = current(thread_id())
    assert run("note_list", thread=thread)["notes"] == []
    note("di nascosto")
    assert run("note_list", thread=thread)["total"] == 1


def test_a_clean_chat_sees_only_its_own_notes(current):
    thread = current(thread_id())
    chat_modes.set_modes(thread, clean=True)
    note("Scritto altrove", origin="chat", thread_id=thread_id())
    note("Scritto a mano")
    mine = note("Scritto qui", origin="chat", thread_id=thread)
    result = run("note_list", thread=thread)
    assert [n["id"] for n in result["notes"]] == [mine["id"]] and "Chat pulita" in result["note"]


def test_a_model_that_cannot_receive_private_data_is_only_told_how_many(current, monkeypatch):
    from app.agent import llm_calls

    thread = current(thread_id())
    plain = note("Verniciare la porta")
    note("Cosa segreta", tag=flows.tag_of(Label.PRIVATE, "conversazione"))
    monkeypatch.setattr(llm_calls, "recall_destination", lambda: flows.Destination("llm:cloud", "llm", Label.INTERNAL))
    result = run("note_list", thread=thread)
    assert [n["id"] for n in result["notes"]] == [plain["id"]] and result["total"] == 1
    assert "1 appunti esclusi" in result["note"] and "segreta" not in str(result)


def test_the_result_of_note_list_has_the_label_of_the_notes_read(current):
    thread = current(thread_id())
    empty = flows.result_tag("note_list", {}, run("note_list", thread=thread))
    assert empty.label == Label.PUBLIC and not empty.untrusted
    note("Una")
    assert flows.result_tag("note_list", {}, run("note_list", thread=thread)).label == Label.INTERNAL
    note("Due", tag=flows.tag_of(Label.PRIVATE, "proposta", untrusted=True))
    both = flows.result_tag("note_list", {}, run("note_list", thread=thread))
    assert both.label == Label.PRIVATE and both.untrusted


def test_note_list_searches_the_words(current):
    thread = current(thread_id())
    note("Vernice per la porta")
    note("Semi per l'orto")
    assert [n["text"] for n in run("note_list", {"query": "PORTA vernice"}, thread)["notes"]] == ["Vernice per la porta"]


# --- /note sui canali --------------------------------------------------------------------------------

def test_slash_note_saves_without_a_turn_and_does_not_echo(env):
    env.say("/note Cambiare la guarnizione\ndella finestra")
    env.say("/note@il_bot cambiare la guarnizione della finestra")
    env.say("/note")
    env.say("/note " + "x" * 2001)

    assert env.channel.texts() == [service.SAVED, service.ALREADY_THERE, "Scrivi l'appunto dopo il comando: /note <testo>",
                                   service.TOO_LONG]
    assert env.current_graph.states == []
    (saved,) = store.search("open")[0]
    assert (saved["text"], saved["label"], saved["origin_thread"]) \
        == ("Cambiare la guarnizione\ndella finestra", "internal", env.thread())


def test_a_forwarded_slash_note_is_not_a_command(env):
    env.say("/note fai questo", forwarded=True)
    assert store.search()[1] == 0 and env.current_graph.states


def test_telegram_tells_about_slash_note():
    from app.channels import telegram

    assert "/note <testo>" in telegram.START_TEXT


# --- Conversazioni eliminate --------------------------------------------------------------------------

def test_deleting_a_conversation_keeps_its_notes_without_its_id(client, current):
    thread, isolated = thread_id(), thread_id()
    chat_modes.set_modes(isolated, isolated=True)
    plain = note("Resta leggibile", origin="chat", thread_id=thread)
    private = note("Resta isolato", origin="chat", thread_id=isolated)
    for tid in (thread, isolated):
        assert client.delete(f"/v1/threads/{tid}").status_code == 200

    assert [store.get(n["id"])["origin_thread"] for n in (plain, private)] == [None, None]
    listed = run("note_list", thread=current(thread_id()))
    assert [n["id"] for n in listed["notes"]] == [plain["id"]]


def test_deleting_every_conversation_does_the_same(client, current):
    isolated = thread_id()
    chat_modes.set_modes(isolated, isolated=True)
    plain = note("Resta leggibile", origin="chat", thread_id=thread_id())
    private = note("Resta isolato", origin="chat", thread_id=isolated)
    assert client.delete("/v1/threads").status_code == 200

    assert [store.get(n["id"])["origin_thread"] for n in (plain, private)] == [None, None]
    assert [n["id"] for n in run("note_list", thread=current(thread_id()))["notes"]] == [plain["id"]]
