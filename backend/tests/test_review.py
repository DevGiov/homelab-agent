"""La revisione di sé (docs/review/REVIEW_DESIGN.md): che cosa legge, quali prove tiene, quando una proposta regge, che cosa fa
accettarla. Modello finto, conversazioni inventate."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from perception_fakes import rows, setup, teardown
from test_notes import wipe_notes

from app.agent import background_gate
from app.api.main import api
from app.core.config import settings
from app.evals.suites import grade_review, grade_review_group, load_cases
from app.memory import chat_modes, procedures, thread_store
from app.notes import store as notes_store
from app.perception import pipeline, proposals
from app.review import find, group, service, store
from app.security import audit_log
from app.security.flows import Label

client = TestClient(api, headers={"X-API-Key": settings.api_secret_key})
LIGHTS = "casa__leggi_luci"
NOW = datetime.now(timezone.utc) + timedelta(minutes=1)


def wipe():
    conn = thread_store._get_conn()
    for table in ("thread_messages", "thread_metadata", "audit_log", "procedures"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()


@pytest.fixture
def model(monkeypatch):
    wipe_notes()
    wipe()
    local, cloud, calls = setup(monkeypatch)
    store.init_db()
    local.review_answer = {"problems": []}
    local.group_answer = {"groups": []}
    chat = local._chat

    def answer(messages, **kwargs):
        prompt = messages[-1]["content"]
        chosen = local.review_answer if "La conversazione:" in prompt else local.group_answer if "Già proposto:" in prompt else None
        if chosen is None:
            return chat(messages, **kwargs)
        chosen = chosen(prompt) if callable(chosen) else chosen
        if "error" in chosen:
            return {"content": "", "reasoning_content": "", "metrics": {}, "error": chosen["error"]}
        return {"content": json.dumps(chosen, ensure_ascii=False), "reasoning_content": "", "metrics": {}}
    monkeypatch.setattr(local, "_chat", answer)
    local.calls = calls
    yield local
    teardown()
    wipe()
    wipe_notes()


def talk(thread_id, *messages, title="Prova"):
    """`messages`: (chi, testo[, strumenti])."""
    thread_store.set_thread_title(thread_id, title)
    start = len(thread_store.get_thread_messages(thread_id))
    for i, (sender, text, *tools) in enumerate(messages, start=start):
        steps = [{"tool_name": t, "args": {}, "result": {"ok": True}, "error": None} for t in (tools[0] if tools else [])]
        with thread_store._get_conn() as conn:
            conn.execute("INSERT INTO thread_messages (thread_id, message_id, sender, content, timestamp, execution_trace_json)"
                         " VALUES (?, ?, ?, ?, '10:00', ?)", (thread_id, f"{thread_id}_m{i}", sender, text, json.dumps(steps) if steps else None))
        conn.close()


def wrong_day(thread_id, tools=(LIGHTS,)):
    talk(thread_id, ("user", "accendi la luce dello studio"), ("assistant", "La luce dello studio non esiste", list(tools)),
         ("user", "si chiama Studio piccolo"))


def seen(prompt):
    return {"problems": [{"kind": "missing", "ref": "A1", "quote": "La luce dello studio non esiste", "summary": "Non trova la luce."}]}


def together(**fields):
    return {"groups": [{"kind": "rule", "tool": LIGHTS, "title": "Cercare le luci per nome", "details": "Prima leggi l'elenco delle luci.",
                        "evidence": ["P1", "P2"], **fields}]}


def run(now=NOW, limit=100):
    service.request(now)
    steps = 0
    while service.running() and steps < limit:
        assert pipeline.process_next(now + timedelta(minutes=10 * steps))
        steps += 1
    return steps


def pending():
    return proposals.list_proposals("pending")[0]


# --- I problemi ---

def shown(*messages):
    return find.transcript([{"id": f"m{i}", "sender": s, "content": t, "steps": steps} for i, (s, t, steps) in enumerate(messages)])


def problem(**fields):
    return find.Problem(**{"kind": "wrong", "ref": "A1", "quote": "ci sono 420 GB liberi", "summary": "Dato sbagliato.", **fields})


def test_only_quotes_that_are_there():
    _, refs = shown(("user", "quanto spazio c'è?", []),
                    ("assistant", "Certo:  ci sono\n420 GB liberi.", [{"tool_name": "disco", "args": {}, "result": {"free": 20}, "error": None}]))
    keep = lambda **f: find.validate(find.Review(problems=[problem(**f)]), refs)  # noqa: E731
    assert keep()[0].message_id == "m1"
    assert keep(ref=" a1 ", quote="«Ci sono 420 GB liberi»")
    assert keep(quote='{"free": 20}')  # il risultato dello strumento sta con la risposta
    for bad in ({"quote": "ci sono 20 GB liberi"}, {"ref": "U1"}, {"ref": "A9"}, {"ref": ""}, {"quote": ""}, {"quote": "GB"},
                {"summary": " "}):
        assert keep(**bad) == []
    assert len(find.validate(find.Review(problems=[problem(), problem()]), refs)) == 1


def test_a_long_conversation_keeps_its_end():
    text, refs = shown(*[("user" if i % 2 == 0 else "assistant", f"battuta {i} " + "x" * 800, []) for i in range(200)])
    assert len(text) <= find.MAX_CHARS + 200
    assert "battuta 199" in text and "battuta 0 " not in text and "U1" not in refs and "A100" in refs


def test_no_answer_nothing_to_ask(model):
    assert find.find([{"id": "m", "sender": "user", "content": "ciao", "steps": []}]) == []
    assert model.calls == []


# --- Le proposte ---

P = {"P1": {"id": 1, "tools": [LIGHTS]}, "P2": {"id": 2, "tools": []}, "P3": {"id": 3, "tools": []}}
T = {"T1": {"tool": LIGHTS, "errors": 5, "calls": 10, "error": "x"}}


def kept(*groups, before=()):
    base = {"kind": "fix", "tool": "", "title": "Titolo", "details": "Dettagli"}
    return group.validate(group.Proposals(groups=[group.Group(**{**base, **g}) for g in groups]), P, T, before)


def test_enough_evidence():
    assert kept({"evidence": ["P1", "P2"]})[0].problem_ids == (1, 2)
    assert kept({"evidence": ["p1", " P1 ", "P9"]}) == []
    assert kept({"evidence": ["T1"]})[0].reason == f"{LIGHTS}: 5 errori su 10 chiamate"
    assert kept({"evidence": []}) == [] and kept({"evidence": ["P1", "P2"], "details": " "}) == []
    two = kept({"evidence": ["P1", "P2"]}, {"evidence": ["P2", "P3"], "title": "Altro"})
    assert [p.problem_ids for p in two] == [(1, 2)]  # una prova regge una proposta sola


def test_a_rule_names_a_tool_of_its_evidence():
    assert kept({"kind": "rule", "tool": LIGHTS, "evidence": ["P1", "P2"]})[0].kind == "rule"
    for tool, evidence in (("altro", ["P1", "P2"]), ("", ["P1", "P2"]), (LIGHTS, ["P2", "P3"])):
        found = kept({"kind": "rule", "tool": tool, "evidence": evidence})[0]
        assert (found.kind, found.tool) == ("fix", "")


def test_not_twice():
    counted = {"title": "Altro", "tool": LIGHTS, "counted": 1}
    assert kept({"evidence": ["P1", "P2"]}, before=[{"title": "TITOLO", "tool": "", "counted": 0}]) == []
    assert kept({"evidence": ["T1"], "kind": "rule", "tool": LIGHTS}, before=[counted]) == []
    assert kept({"evidence": ["T1", "P1", "P2"], "kind": "rule", "tool": LIGHTS}, before=[counted])


# --- Il giro ---

def test_a_run(model):
    wrong_day("thread_rev_a")
    wrong_day("thread_rev_b")
    model.review_answer, model.group_answer = seen, together()
    assert run() == 3
    assert {c["provider"] for c in model.calls} == {"fake-locale"}
    assert all(c["background"] and c["tag"].label == Label.PRIVATE and c["tag"].untrusted for c in model.calls)
    [proposal] = pending()
    assert (proposal["type"], proposal["tool"], proposal["source_id"]) == ("rule", LIGHTS, "review")
    assert [e["thread_id"] for e in proposal["evidence"]] == ["thread_rev_a", "thread_rev_b"]
    assert proposal["evidence"][0] == {"thread_id": "thread_rev_a", "title": "Prova", "quote": "La luce dello studio non esiste",
                                       "summary": "Non trova la luce."}
    status = service.status()
    assert (status["running"], status["conversations"], status["problems"], status["failed"]) == (False, 2, 0, False)
    assert proposals.pending() == []  # l'ascolto non le vede


def test_one_problem_waits_for_another(model):
    wrong_day("thread_rev_a")
    model.review_answer, model.group_answer = seen, together(evidence=["P1"])
    run()
    assert pending() == [] and service.status()["problems"] == 1
    wrong_day("thread_rev_b")
    model.group_answer = together()
    run(NOW + timedelta(days=1))
    assert len(pending()) == 1


def test_only_what_is_new(model):
    wrong_day("thread_rev_a")
    model.review_answer = seen
    run()
    assert run(NOW + timedelta(hours=1)) == 1  # nessuna conversazione da rileggere
    talk("thread_rev_a", *[("assistant" if i % 2 == 0 else "user", f"seguito {i}") for i in range(6)])
    model.calls.clear()
    run(NOW + timedelta(hours=2))
    prompt = next(c["prompt"] for c in model.calls if "La conversazione:" in c["prompt"])
    assert "seguito 5" in prompt and "accendi la luce" in prompt  # tre messaggi già letti: il contesto
    talk("thread_rev_a", ("user", "ultima domanda"), ("assistant", "ultima risposta"))
    model.calls.clear()
    run(NOW + timedelta(hours=3))
    prompt = next(c["prompt"] for c in model.calls if "La conversazione:" in c["prompt"])
    assert "ultima risposta" in prompt and "accendi la luce" not in prompt
    assert len(rows("SELECT * FROM review_problems")) == 1


def test_what_it_never_reads(model):
    wrong_day("thread_rev_a")
    chat_modes.set_modes("thread_rev_a", isolated=True)
    wrong_day("task:abc")
    talk("thread_rev_b", ("user", "solo una domanda"))
    talk("thread_rev_c", ("user", "la password è girasole"), ("assistant", "segnata", [LIGHTS]))
    conn = thread_store._get_conn()
    conn.execute("UPDATE thread_messages SET sensitivity = 'secret', sensitivity_json = NULL WHERE thread_id = 'thread_rev_c'")
    conn.commit()
    conn.close()
    model.review_answer = seen
    run()
    read = [c["prompt"] for c in model.calls if "La conversazione:" in c["prompt"]]
    assert len(read) == 1 and service.REDACTED in read[0]
    assert "girasole" not in read[0] and "segnata" not in read[0] and LIGHTS not in read[0]


def test_old_conversations_stay_out(model):
    wrong_day("thread_rev_a")
    run(NOW + service.WINDOW + timedelta(days=1))
    assert model.calls == []


@pytest.mark.parametrize("how", ["delete", "delete_all", "isolate"])
def test_a_conversation_taken_away_takes_its_evidence(model, how):
    wrong_day("thread_rev_a")
    wrong_day("thread_rev_b")
    model.review_answer, model.group_answer = seen, together()
    run()
    for thread_id in ("thread_rev_a", "thread_rev_b"):
        answer = (client.delete("/v1/threads") if how == "delete_all" else client.delete(f"/v1/threads/{thread_id}") if how == "delete"
                  else client.patch(f"/v1/threads/{thread_id}/modes", json={"isolated": True}))
        assert answer.status_code == 200
        if thread_id == "thread_rev_a" and how != "delete_all":
            assert [e["thread_id"] for e in pending()[0]["evidence"]] == ["thread_rev_b"]
    assert pending() == []
    assert rows("SELECT * FROM review_problems") == rows("SELECT * FROM review_read") == rows("SELECT * FROM review_proposals") == []


def test_taken_away_while_the_model_reads(model):
    wrong_day("thread_rev_a")

    def isolating(prompt):
        assert client.patch("/v1/threads/thread_rev_a/modes", json={"isolated": True}).status_code == 200
        return seen(prompt)
    model.review_answer = isolating
    run()
    assert rows("SELECT * FROM review_problems") == rows("SELECT * FROM review_read") == []


def test_evidence_gone_while_the_model_groups(model):
    wrong_day("thread_rev_a")
    wrong_day("thread_rev_b")
    model.review_answer = seen

    def deleting(prompt):
        assert client.delete("/v1/threads/thread_rev_a").status_code == 200
        return together()
    model.group_answer = deleting
    run()
    assert pending() == [] and service.status()["problems"] == 1


def test_failing_tools_are_counted(model):
    talk("thread_rev_a", ("user", "luci?"), ("assistant", "ecco"))
    talk("thread_rev_b", ("user", "luci?"), ("assistant", "ecco"))
    for i in range(10):
        audit_log.log_tool_call(LIGHTS, {}, thread_id="thread_rev_a", result={"error": "nome sconosciuto"}, is_error=i < 3)
        audit_log.log_tool_call("sano", {}, thread_id="thread_rev_a", result={}, is_error=i < 1)
        audit_log.log_tool_call("isolato", {}, thread_id="thread_rev_b", is_error=True)
        audit_log.log_tool_call("incognito", {"incognito": True}, thread_id="thread_rev_a", is_error=True)
        audit_log.log_tool_call("sconosciuta", {}, thread_id="thread_altrui", is_error=True)
        audit_log.log_tool_call("automatico", {}, thread_id="thread_rev_a", automation_id="a1", is_error=True)
    chat_modes.set_modes("thread_rev_b", isolated=True)
    found = store.failing_tools(NOW - service.WINDOW, service.MIN_ERRORS, service.ERROR_SHARE)
    assert [(t["tool"], t["errors"], t["calls"]) for t in found] == [(LIGHTS, 3, 10)] and "nome sconosciuto" in found[0]["error"]
    model.group_answer = together(evidence=["T1"])
    run()
    assert pending()[0]["reason"] == f"{LIGHTS}: 3 errori su 10 chiamate" and pending()[0]["evidence"] == []
    assert client.delete("/v1/threads/thread_rev_a").status_code == 200
    assert len(pending()) == 1  # regge su errori contati


# --- Quando ---

def test_off_until_asked(model):
    night = datetime(2026, 12, 31, 2, 30, tzinfo=timezone.utc)  # 3:30 a Roma
    assert not service.due(night)
    service.set_enabled(True)
    assert service.due(night) and not service.due(night + timedelta(hours=9))
    store.set_state(last_run=(night - timedelta(days=6)).isoformat())
    assert not service.due(night)
    assert service.due(night + timedelta(days=1))
    service.set_enabled(False)
    assert not service.due(night + timedelta(days=1))


def test_a_turn_comes_first(model, monkeypatch):
    wrong_day("thread_rev_a")
    monkeypatch.setattr(background_gate, "active_turns", lambda: 1)
    service.request(NOW)
    assert not pipeline.process_next(NOW) and model.calls == []


def test_the_model_does_not_answer(model):
    wrong_day("thread_rev_a")
    model.review_answer = {"error": "server spento"}
    assert run() == service.MAX_FAILURES
    assert service.status()["failed"] and service.status()["last_run"] is None
    assert rows("SELECT * FROM review_read") == []
    model.review_answer = seen
    run(NOW + timedelta(days=1))
    assert not service.status()["failed"] and service.status()["problems"] == 1


def test_after_a_failure_not_the_same_night(model):
    night = datetime(2026, 12, 31, 2, 30, tzinfo=timezone.utc)
    service.set_enabled(True)
    store.set_state(tried_at=night.isoformat(), failed=1)
    assert not service.due(night + timedelta(hours=1)) and service.due(night + timedelta(days=1))


def test_invalid_answer_moves_on(model):
    wrong_day("thread_rev_a")
    model.review_answer = {"altro": 1}
    run()
    assert not service.status()["failed"] and service.status()["conversations"] == 1


def test_routes(model):
    empty = {"enabled": False, "running": False, "last_run": None, "conversations": 0, "problems": 0, "failed": False}
    assert client.get("/v1/review").json() == empty
    assert client.put("/v1/review", json={"enabled": True}).json() == {**empty, "enabled": True}
    for bad in ({}, {"enabled": "sì"}, {"enabled": 1}, {"enabled": True, "x": 1}):
        assert client.put("/v1/review", json=bad).status_code == 422
    answer = client.post("/v1/review")
    assert (answer.status_code, answer.json()) == (202, {"started": True})
    assert client.post("/v1/review").json() == {"started": False, "reason": "running"}
    assert client.get("/v1/review").json()["running"] is True


# --- Accettare ---

def proposed(model, **fields):
    wrong_day("thread_rev_a")
    wrong_day("thread_rev_b")
    model.review_answer, model.group_answer = seen, together(**fields)
    run()
    return pending()[0]["id"]


def test_a_rule_becomes_a_note_on_the_tool(model):
    proposal_id = proposed(model)
    assert procedures.approved_tool_notes() == {}  # niente cambia da solo
    result = client.post(f"/v1/proposals/{proposal_id}/accept", json={"details": "Leggi prima l'elenco."}).json()["proposal"]
    assert result["result"]["kind"] == "rule" and result["result"]["created"] and result["tool"] == LIGHTS
    assert procedures.approved_tool_notes() == {LIGHTS: ["Leggi prima l'elenco."]}


def test_a_fix_becomes_a_private_note(model):
    proposal_id = proposed(model, kind="fix")
    assert "tool" not in pending()[0]
    result = proposals.accept(proposal_id)[0]["result"]
    assert result["kind"] == "note" and procedures.list_procedures() == []
    note = notes_store.get_many([result["note_id"]])[0]
    assert note["label"] == "private" and note["untrusted"] and "Non trova la luce." in note["text"]


def test_dismissed_is_not_proposed_again(model):
    proposals.dismiss(proposed(model))
    assert procedures.list_procedures() == []
    wrong_day("thread_rev_c")
    wrong_day("thread_rev_d")
    run(NOW + timedelta(days=7))
    assert pending() == []
    assert "Cercare le luci per nome" in [c["prompt"] for c in model.calls if "Già proposto:" in c["prompt"]][-1]


# --- La suite ---

def test_suite_cases_and_grade():
    cases = load_cases("review")
    assert len(cases) >= 14 and sum(1 for c in cases if not c["expect"]) >= 6
    found = lambda ref, kind="wrong": find.Found(kind, ref, "frase", "riga")  # noqa: E731
    case = {"expect": [{"refs": ["A1", "U2"], "kinds": ["wrong"]}]}
    assert grade_review(case, [found("A1")]).passed and grade_review(case, [found("U2"), found("A1")]).passed
    for bad in ([], [found("A1", "style")], [found("A1"), found("A3")], None):
        assert not grade_review(case, bad).passed
    assert grade_review({"expect": []}, []).passed and not grade_review({"expect": []}, [found("A1")]).passed


def test_group_suite_grade():
    case = {"expect": [{"evidence": ["P1", "P2"], "may": ["P3"], "kind": "rule", "tool": LIGHTS}]}
    made = lambda ids, kind="rule", tool=LIGHTS, failing=(): group.Proposed(kind, tool, "t", "d", ids, failing)  # noqa: E731
    assert grade_review_group(case, [made((1, 2))]).passed and grade_review_group(case, [made((1, 2, 3))]).passed
    for bad in ([], [made((1,))], [made((1, 2, 4))], [made((1, 2), "fix", "")], [made((1, 2)), made((5, 6))], None):
        assert not grade_review_group(case, bad).passed
    assert grade_review_group({"expect": []}, []).passed
    assert len(load_cases("review_group")) >= 6
