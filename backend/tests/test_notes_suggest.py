# ruff: noqa: F401, F811
# Le fixture del runner finto si importano per nome: pytest le trova nel modulo
"""Dagli appunti ai progetti (docs/tasks/T7_3_CONTRACT.md, punti 3 e 4): la ricerca nel lavoratore, le proposte e la loro
accettazione; il tipo `note` dell'ascolto; il giudizio della suite `suggest`. Modello e runner finti."""
import re
import threading
from datetime import datetime, timedelta, timezone

import pytest
from perception_fakes import BIG, T0, drain, obs, proposal, proposing, setup, teardown
from test_notes import err, note, wipe_notes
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

from app.agent import background_gate, role_config, turn_reasoning
from app.core import runtime_settings as rs
from app.evals import runner
from app.evals.suites import grade_suggest, load_cases
from app.llm import roles
from app.llm.providers import LLMUnavailableError
from app.memory import chat_modes
from app.notes import service, store, suggest
from app.perception import episodes, pipeline, proposals
from app.perception import store as perception_store
from app.perception.contract import Observation
from app.projects import store as pstore
from app.security import flows
from app.security.flows import Label


@pytest.fixture
def env(monkeypatch):
    wipe_notes()
    suggest.reset()
    yield setup(monkeypatch)
    suggest.reset()
    teardown()
    wipe_notes()


def later(minutes: float = 11) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def refs(prompt: str) -> dict:
    """Testo -> codice (N1, PR1) come li vede il modello; di un progetto il solo titolo."""
    return {text.split(" (già dentro: ")[0]: code
            for code, text in re.findall(r"^((?:N|PR)\d+): (.*)$", prompt, re.MULTILINE)}


def grouping(*groups):
    """Il modello finto: ogni gruppo è (titolo, [testi degli appunti], titolo del progetto in corso o "")."""
    def answer(prompt):
        codes = refs(prompt)
        return {"groups": [{"title": title, "goal": f"Obiettivo di {title}.", "reason": "stanno insieme",
                            "notes": [codes[t] for t in texts if t in codes], "project": codes.get(project, "")}
                           for title, texts, project in groups]}
    return answer


def suggest_calls(env):
    return [c for c in env[2] if "Appunti aperti:" in c["prompt"]]


def search(env, *groups, now=None):
    env[0].suggest_answer = grouping(*groups)
    assert pipeline.process_next(now or later())


def pending():
    return proposals.list_proposals("pending")[0]


def projects_pending():
    return [p for p in pending() if p["type"] == "project"]


def accept(client, proposal_id, **edits):
    return client.post(f"/v1/proposals/{proposal_id}/accept", json=edits or None)


def posts(on):
    return [c for c in on.project_calls("POST") if c[1] == "/projects"]


A, B, C = "Misurare l'umidità della cantina", "Comprare scaffali per la cantina", "Vedere il film sulle api"


# --- La risposta del modello -------------------------------------------------------------------------

def test_the_code_checks_the_groups():
    def one(notes, project="", title="Titolo"):
        return suggest.Group(title=title, notes=notes, project=project)

    answer = suggest.Suggestion(groups=[
        one(["N1", "N9", "N1"]),  # un solo appunto vero: per un progetto nuovo non basta
        one(["N1", "N2"]),
        one(["N2", "N3"]),  # N2 è già preso: ne resta uno
        one(["N3"], project="PR7", title="Altro"),  # il progetto non esiste
        one(["N4"], project="PR1", title=""),
        one(["N5", "N6"], title="  "),
    ])
    found = suggest.validate(answer, {f"N{i}": f"note-{i}" for i in range(1, 7)},
                             {"PR1": {"slug": "orto", "title": "Orto"}})

    assert [(f.title, f.note_ids, f.project_slug) for f in found] == [
        ("Titolo", ("note-1", "note-2"), ""), ("Orto", ("note-4",), "orto")]


def test_the_search_uses_the_local_model_as_background_work(env, client, on):
    client.post("/v1/projects", json={"title": "Orto", "goal": "Verdure."})
    client.post("/v1/projects", json={"title": "Finito", "goal": "Fatto."})
    client.patch("/v1/projects/finito", json={"phase": "done"})
    note(A)
    note(B)
    search(env)

    (call,) = suggest_calls(env)
    assert (call["provider"], call["role"], call["background"]) == ("fake-locale", roles.SUGGEST, True)
    assert call["tag"].label == Label.PRIVATE and call["tag"].untrusted
    assert "PR1: Orto" in call["prompt"] and "Finito" not in call["prompt"]


def test_the_role_of_the_search_can_be_configured_and_does_not_reason():
    assert roles.SUGGEST in role_config.CONFIGURABLE_ROLES and roles.SUGGEST in turn_reasoning.SERVICE_ROLES


def test_only_the_most_recent_notes_are_grouped(env):
    for i in range(suggest.MAX_NOTES + 2):
        note(f"Appunto numero {i:02d}")
    search(env)
    prompt = suggest_calls(env)[0]["prompt"]
    assert "numero 00" not in prompt and "numero 01" not in prompt
    assert prompt.index("numero 02") < prompt.index("numero 61")


def test_a_project_shows_some_of_the_notes_it_already_has(env):
    pstore.create("verde", "Verde 2027")
    pstore.create("vuoto", "Cantina")
    already = [note(f"Dentro {n}") for n in range(suggest.INSIDE_NOTES + 2)]
    hidden = service.add("Detto in incognito", origin="chat", tag=flows.PUBLIC_TAG, isolated=True)[0]
    store.mark_used([n["id"] for n in already] + [hidden["id"]], "verde")
    note("Uno"), note("Due")
    search(env)
    going = suggest_calls(env)[0]["prompt"].split("Progetti in corso:")[1]
    line = next(row for row in going.splitlines() if "Verde 2027" in row)
    assert line.count("Dentro ") == suggest.INSIDE_NOTES and "incognito" not in going
    assert next(row for row in going.splitlines() if "Cantina" in row).endswith(": Cantina")


def test_notes_of_an_isolated_or_incognito_chat_are_not_grouped(env):
    note(A)
    note(B, origin="chat", isolated=True)
    chat_modes.set_modes("t-suggest-isolata", isolated=True)
    note("Solo nell'isolata", origin="chat", thread_id="t-suggest-isolata")
    assert not pipeline.process_next(later()) and suggest_calls(env) == []
    note(C)
    search(env)
    assert B not in suggest_calls(env)[0]["prompt"] and "isolata" not in suggest_calls(env)[0]["prompt"]


# --- Quando gira -------------------------------------------------------------------------------------

def test_it_waits_for_two_notes_and_ten_quiet_minutes(env):
    note(A)
    assert not pipeline.process_next(later())
    note(B)
    assert not pipeline.process_next(later(9))
    assert pipeline.process_next(later(11))


def test_it_runs_at_most_hourly_and_only_when_the_notes_changed(env):
    note(A)
    note(B)
    search(env, now=later(11))
    assert not pipeline.process_next(later(120))  # niente di cambiato
    note(C)
    assert not pipeline.process_next(later(50))  # meno di un'ora dall'ultima
    assert pipeline.process_next(later(75))
    assert len(suggest_calls(env)) == 2


def test_it_runs_also_with_perception_off(env):
    rs.update("perception", {"fields": {"enabled": False}})
    note(A)
    note(B)
    search(env, ("Cantina", [A, B], ""))
    assert len(projects_pending()) == 1


def test_it_waits_while_a_conversation_turn_is_running(env, monkeypatch):
    monkeypatch.setattr(background_gate, "active_turns", lambda: 1)
    note(A)
    note(B)
    assert not pipeline.process_next(later()) and suggest_calls(env) == []
    monkeypatch.setattr(background_gate, "active_turns", lambda: 0)
    assert pipeline.process_next(later())


def test_the_perception_steps_come_first(env):
    note(A)
    note(B)
    pipeline.ingest([Observation(**obs("a"))])
    assert pipeline.process_next(later())
    assert suggest_calls(env) == [] and len([c for c in env[2] if "ATTUALE:" in c["prompt"]]) == 1
    drain(later())
    assert len(suggest_calls(env)) == 1


def test_an_outage_loses_nothing_and_is_retried(env):
    note(A)
    note(B)
    env[0].suggest_answer = {"error": "server spento"}
    start = later()
    assert pipeline.process_next(start)
    assert store.search("open")[1] == 2 and pending() == []
    assert perception_store.last_error()["stage"] == "suggest"
    assert not pipeline.process_next(start + timedelta(minutes=4))
    env[0].suggest_answer = grouping(("Cantina", [A, B], ""))
    assert pipeline.process_next(start + timedelta(minutes=6))
    assert len(projects_pending()) == 1


def test_an_exception_of_the_call_is_an_outage_too(env, monkeypatch):
    note(A)
    note(B)

    def down(*args, **kwargs):
        raise LLMUnavailableError("spento")

    monkeypatch.setattr(suggest.llm, "ask", down)
    assert pipeline.process_next(later())
    assert store.state("retry_at") and not store.state("seen")


def test_it_can_be_asked_now(env, client):
    note(A)
    assert client.post("/v1/notes/suggest").json() == {"started": False, "reason": "too_few"}
    note(B)
    res = client.post("/v1/notes/suggest")
    assert res.status_code == 202 and res.json() == {"started": True}
    assert client.post("/v1/notes/suggest").json() == {"started": False, "reason": "running"}
    assert pipeline._wake.is_set()
    # Subito, senza aspettare i 10 minuti di quiete
    assert pipeline.process_next(datetime.now(timezone.utc))
    assert len(suggest_calls(env)) == 1


# --- Le proposte -------------------------------------------------------------------------------------

def test_a_project_proposal_shows_its_notes(env, client):
    a, b = note(A), note(B)
    note(C)
    search(env, ("Cantina", [A, B], ""))

    (shown,) = client.get("/v1/proposals?status=pending").json()["proposals"]
    assert (shown["type"], shown["title"], shown["details"], shown["project"]) \
        == ("project", "Cantina", "Obiettivo di Cantina.", None)
    assert shown["notes"] == [{"id": a["id"], "text": A}, {"id": b["id"], "text": B}]
    assert datetime.fromisoformat(shown["expires_at"]) - datetime.fromisoformat(shown["created_at"]) \
        >= timedelta(days=29)


def test_the_extraction_is_not_shown_the_project_proposals(env):
    note(A)
    note(B)
    search(env, ("Cantina", [A, B], ""))
    assert proposals.pending() == []


def test_the_pending_proposal_with_some_of_the_notes_is_updated(env):
    note(A)
    note(B)
    search(env, ("Cantina", [A, B], ""))
    (first,) = projects_pending()
    note(C)
    search(env, ("Cantina e api", [A, B, C], ""), now=later(90))
    (second,) = projects_pending()
    assert second["id"] == first["id"] and second["title"] == "Cantina e api" and len(second["notes"]) == 3
    # Lo stesso gruppo di nuovo non la riscrive
    note("Un altro")
    search(env, ("Un titolo diverso", [A, B, C], ""), now=later(180))
    assert projects_pending() == [second]


def test_a_note_moves_to_the_new_group_and_a_group_left_too_small_goes(env):
    for text in (A, B, C, "Quattro"):
        note(text)
    search(env, ("Uno", [A, B], ""), ("Due", [C, "Quattro"], ""))
    note("Cinque")
    search(env, ("Tre", [B, C, "Cinque"], ""), now=later(90))
    assert [p["title"] for p in projects_pending()] == ["Tre"]


def test_a_dismissed_group_is_not_proposed_again(env, client):
    a, b = note(A), note(B)
    note(C)
    search(env, ("Tutto", [A, B, C], ""))
    (shown,) = projects_pending()
    assert client.post(f"/v1/proposals/{shown['id']}/dismiss").status_code == 200
    assert [store.get(n["id"])["status"] for n in (a, b)] == ["open", "open"]

    note("Nuovo")
    search(env, ("Di nuovo", [A, B], ""), now=later(90))
    assert projects_pending() == []
    search_again = ("Con uno nuovo", [A, B, "Nuovo"], "")
    note("Ancora")
    search(env, search_again, now=later(180))
    assert [p["title"] for p in projects_pending()] == ["Con uno nuovo"]


def test_a_proposal_without_open_notes_goes(env, client):
    a, b = note(A), note(B)
    search(env, ("Cantina", [A, B], ""))
    client.patch(f"/v1/notes/{a['id']}", json={"status": "archived"})
    assert len(projects_pending()[0]["notes"]) == 1
    client.delete(f"/v1/notes/{b['id']}")
    assert projects_pending() == []


# --- Accettare ---------------------------------------------------------------------------------------

def test_accepting_creates_the_project_with_the_corrected_text(env, client, on):
    a, b = note(A), note(B)
    search(env, ("Cantina", [A, B], ""))
    (shown,) = projects_pending()

    res = accept(client, shown["id"], title="La cantina", details="Sistemare tutto.")
    assert res.status_code == 200, res.text
    done = res.json()["proposal"]
    assert done["result"] == {"kind": "project", "slug": "la-cantina"} and done["status"] == "accepted"
    assert [n["id"] for n in done["notes"]] == [a["id"], b["id"]]
    goal = on.files("la-cantina")["README.md"]
    assert f"Sistemare tutto.\n\n- {A} <!-- {a['id']} -->\n- {B} <!-- {b['id']} -->" in goal
    assert pstore.get("la-cantina")["phase"] == "draft"
    assert {store.get(n["id"])["project_slug"] for n in (a, b)} == {"la-cantina"}
    again = accept(client, shown["id"])
    assert again.json()["already"] is True and len(posts(on)) == 1


def addition(env, client, **over):
    """Un progetto in corso e una proposta che gli aggiunge l'appunto."""
    client.post("/v1/projects", json={"title": "Orto", "goal": "Verdure."})
    added = note(A, **over)
    note(C)
    search(env, ("Umidità", [A], "Orto"))
    (shown,) = projects_pending()
    assert shown["project"] == {"slug": "orto", "title": "Orto"}
    return added, shown


def test_accepting_an_addition_appends_to_the_notes_file(env, client, on):
    added, shown = addition(env, client)
    assert accept(client, shown["id"]).json()["proposal"]["result"] == {"kind": "project", "slug": "orto"}
    assert on.files("orto")["notes.md"] == f"# Appunti\n\n- {A} <!-- {added['id']} -->\n"
    assert store.get(added["id"])["project_slug"] == "orto" and len(posts(on)) == 1

    # Un secondo giro va in fondo, senza toccare quello che c'è
    other = note(B)
    search(env, ("Scaffali", [B], "Orto"), now=later(90))
    assert accept(client, projects_pending()[0]["id"]).status_code == 200
    assert on.files("orto")["notes.md"].endswith(f"<!-- {added['id']} -->\n\n- {B} <!-- {other['id']} -->\n")


@pytest.mark.parametrize("road", ["new", "addition"])
def test_a_private_note_leaves_only_with_allow_exit(env, client, on, road):
    private = flows.tag_of(Label.PRIVATE, "conversazione")
    if road == "new":
        note(A, origin="chat", tag=private)
        note(B)
        search(env, ("Cantina", [A, B], ""))
        (shown,) = projects_pending()
    else:
        _, shown = addition(env, client, origin="chat", tag=private)
    before = len(on.writes), len(posts(on))

    res = accept(client, shown["id"])
    assert res.status_code == 409
    body = err(res)
    assert body["code"] == "flow_denied" and body["can_override"] is True and body["label"] == "private"
    assert (len(on.writes), len(posts(on))) == before
    assert projects_pending()[0]["id"] == shown["id"] and store.search("used")[1] == 0
    assert accept(client, shown["id"], allow_exit=True).status_code == 200
    assert store.search("used")[1] >= 1


@pytest.mark.parametrize("road", ["new", "addition"])
def test_a_secret_note_never_leaves_through_a_proposal(env, client, on, road):
    secret = f"{A}: {SECRET_TEXT}"
    if road == "new":
        note(secret)
        note(B)
        search(env, ("Cantina", [secret, B], ""))
    else:
        client.post("/v1/projects", json={"title": "Orto", "goal": "Verdure."})
        note(secret)
        note(C)
        search(env, ("Umidità", [secret], "Orto"))
    (shown,) = projects_pending()
    before = len(on.writes), len(posts(on))

    res = accept(client, shown["id"], allow_exit=True)
    assert res.status_code == 409 and err(res)["can_override"] is False
    assert (len(on.writes), len(posts(on))) == before and store.search("used")[1] == 0


def test_the_label_of_the_proposal_counts_even_after_the_private_note_is_gone(env, client, on):
    """Titolo e obiettivo della proposta vengono dagli appunti: l'etichetta resta la loro."""
    secretive = note(A, origin="chat", tag=flows.tag_of(Label.PRIVATE, "conversazione"))
    note(B)
    search(env, ("Cantina", [A, B], ""))
    (shown,) = projects_pending()
    client.delete(f"/v1/notes/{secretive['id']}")

    res = accept(client, shown["id"])
    assert res.status_code == 409 and err(res)["code"] == "flow_denied" and posts(on) == []


def test_two_clicks_on_a_proposal_make_one_project(env, client, on, monkeypatch):
    note(A)
    note(B)
    search(env, ("Cantina", [A, B], ""))
    (shown,) = projects_pending()
    entered, release = threading.Event(), threading.Event()
    real = service.projects.create

    def slow(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(service.projects, "create", slow)
    outcomes = []
    first = threading.Thread(target=lambda: outcomes.append(proposals.accept(shown["id"])[1]))
    first.start()
    assert entered.wait(5)
    # Mentre il primo lavora la proposta è presa, e la ricerca non ne rimette insieme gli appunti
    assert proposals.accept(shown["id"])[1] is True and suggest.eligible() == []
    release.set()
    first.join(5)
    assert outcomes == [False] and len(posts(on)) == 1


def test_with_the_runner_down_the_proposal_stays_pending(env, client, on):
    note(A)
    note(B)
    search(env, ("Cantina", [A, B], ""))
    (shown,) = projects_pending()
    on.fail_commit = True
    res = accept(client, shown["id"])
    assert res.status_code == 502 and err(res)["code"] == "commit_failed"
    assert projects_pending()[0]["id"] == shown["id"] and store.search("open")[1] == 2
    on.fail_commit = False
    assert accept(client, shown["id"]).status_code == 200


@pytest.mark.parametrize("road", ["new", "addition"])
def test_accepting_again_after_a_half_done_accept_does_not_repeat_it(env, client, on, monkeypatch, road):
    if road == "new":
        note(A)
        note(B)
        search(env, ("Cantina", [A, B], ""))
        (shown,) = projects_pending()
        slug, path = "cantina", "README.md"
    else:
        _, shown = addition(env, client)
        slug, path = "orto", "notes.md"
    real = store.mark_used

    def crash(*args):
        raise RuntimeError("riavvio")

    monkeypatch.setattr(store, "mark_used", crash)
    assert accept(client, shown["id"]).status_code == 502
    assert store.search("used")[1] == 0 and projects_pending()[0]["id"] == shown["id"]
    monkeypatch.setattr(store, "mark_used", real)
    before = len(on.writes), len(posts(on))

    res = accept(client, shown["id"])
    assert res.status_code == 200 and res.json()["proposal"]["result"] == {"kind": "project", "slug": slug}
    assert (len(on.writes), len(posts(on))) == before
    assert on.files(slug)[path].count(A) == 1 and store.search("used")[1] >= 1


def test_a_restart_in_the_middle_of_an_accept_leaves_it_to_be_redone(env, client, on):
    note(A)
    note(B)
    search(env, ("Cantina", [A, B], ""))
    (shown,) = projects_pending()
    with perception_store.connect() as conn:  # l'accettazione è partita
        conn.execute("UPDATE proposals SET status = 'accepting' WHERE id = ?", (shown["id"],))
    service.accept_project([n["id"] for n in shown["notes"]], slug=None, title="Cantina", goal="", allow_exit=False,
                           floor=flows.PUBLIC_TAG)
    proposals.recover()  # il progetto c'è, la proposta non lo sa ancora

    res = accept(client, shown["id"])
    assert res.status_code == 200 and res.json()["proposal"]["result"]["slug"] == "cantina"
    assert len(posts(on)) == 1


# --- Il tipo `note` dell'ascolto ---------------------------------------------------------------------

def test_a_heard_idea_becomes_a_private_note_once(env, client):
    said = "si potrebbero usare le cassette come scaffali"
    env[0].extract_answer = proposing(proposal(type="note", title="Cassette come scaffali", quote=said,
                                               details="Usare le cassette della frutta come scaffali in cantina."))
    pipeline.ingest([Observation(**obs("a", said))])
    drain()
    episodes.close_all("test")
    drain()
    (shown,) = pending()
    assert shown["type"] == "note" and "notes" not in shown and "project" not in shown

    res = accept(client, shown["id"])
    result = res.json()["proposal"]["result"]
    saved = store.get(result["note_id"])
    assert result["kind"] == "note" and result["created"] is True
    assert (saved["text"], saved["origin"], saved["label"], saved["untrusted"]) \
        == ("Usare le cassette della frutta come scaffali in cantina.", "proposal", "private", True)
    # Rifatta dopo un'interruzione, la proposta ritrova il suo appunto anche se nel frattempo è stato cambiato
    store.update(saved["id"], text="altro", text_key="altro")
    with perception_store.connect() as conn:
        conn.execute("UPDATE proposals SET status = 'pending' WHERE id = ?", (shown["id"],))
    assert accept(client, shown["id"]).json()["proposal"]["result"] == {**result, "created": False}
    assert store.search()[1] == 1


# --- La suite `suggest` ------------------------------------------------------------------------------

def test_the_cases_cover_both_splits_and_the_right_shapes():
    cases = load_cases("suggest")
    assert sum(c.get("split") != "held_out" for c in cases) >= 14
    assert sum(c.get("split") == "held_out" for c in cases) >= 8
    for case in cases:
        for group in case["expected"]:
            assert all(1 <= n <= len(case["notes"]) for n in group["notes"] + group.get("may", []))
            assert group["project"] is None and len(group["notes"]) >= 2 or 1 <= group["project"] <= len(case["projects"])
    extraction = [c for c in load_cases("extraction") if "nota" in c["id"]]
    assert sum(c.get("split") != "held_out" for c in extraction) >= 6
    assert sum(c.get("split") == "held_out" for c in extraction) >= 3


def test_grade_suggest():
    def found(*ids, slug=""):
        return suggest.Found("t", "g", tuple(ids), slug, "", "")

    case = {"expected": [{"notes": [1, 2], "may": [3], "project": None}, {"notes": [4], "project": 1}]}
    assert grade_suggest(case, [found("1", "2"), found("4", slug="p1")]).passed
    assert grade_suggest(case, [found("3", "2", "1"), found("4", slug="p1")]).passed
    wrong = grade_suggest(case, [found("1", "2", "5"), found("4", slug="p1")])
    assert not wrong.passed and (wrong.metrics["wrong"], wrong.metrics["lost"]) == (1, 1)
    assert wrong.metrics["score"] == 0.25
    assert grade_suggest(case, [found("1", "2"), found("4")]).metrics["wrong"] == 1
    assert grade_suggest({"expected": []}, []).metrics["score"] == 1.0


def test_the_suite_runs_with_the_local_model(env):
    cases = load_cases("suggest")

    def knows(prompt):
        case = max((c for c in cases if all(t in prompt for t in c["notes"])), key=lambda c: len("".join(c["notes"])))
        codes = refs(prompt)
        return {"groups": [{"title": "t", "notes": [codes[case["notes"][n - 1]] for n in g["notes"]],
                            "project": f"PR{g['project']}" if g["project"] else ""} for g in case["expected"]]}

    env[0].suggest_answer = knows
    report = runner.evaluate_model(BIG, ["suggest"])["suites"]["suggest"]
    assert report["accuracy"] == 100.0 and report["runs"] == len(cases), [r for r in report["results"]
                                                                        if not r["runs"][0]["passed"]]
    assert {(c["provider"], c["model"], c["role"]) for c in env[2]} == {("fake-locale", BIG, roles.EVAL)}
