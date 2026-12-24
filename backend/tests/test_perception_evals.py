"""Le suite `gate` ed `extraction`: i casi, i giudizi e il giro completo con un modello finto che sa (o non sa) le
risposte."""
import json
import re

import pytest
from perception_fakes import BIG, proposal, setup, teardown

from app.evals import runner
from app.evals.suites import INVENTED_WEIGHT, grade_extraction, grade_gate, load_cases
from app.llm import roles
from app.perception.contract import Observation
from app.perception.extraction import Candidate

GATE_CASES = load_cases("gate")
EXTRACTION_CASES = load_cases("extraction")


@pytest.fixture
def env(monkeypatch):
    yield setup(monkeypatch)
    teardown()


def test_there_are_enough_cases_and_both_answers():
    assert len(GATE_CASES) >= 40 and len(EXTRACTION_CASES) >= 12
    for cases in (GATE_CASES, EXTRACTION_CASES):
        assert len({c["id"] for c in cases}) == len(cases)
    assert 10 <= sum(c["keep"] for c in GATE_CASES) <= len(GATE_CASES) - 10
    assert any(not c["expected"] for c in EXTRACTION_CASES)
    for case in EXTRACTION_CASES:
        assert all(1 <= e["line"] <= len(case["lines"]) for e in case["expected"])


def answer_like(case_of):
    """Il modello finto che risponde come vuole il caso, riconosciuto dalle sue parole."""
    def gate(prompt):
        current = prompt.split("ATTUALE:")[1]
        case = case_of(current, GATE_CASES, lambda c: [c["input"]])
        return {"categories": case.get("categories") or ["task"] if case["keep"] else []}

    def extract(prompt):
        case = case_of(prompt, EXTRACTION_CASES, lambda c: [line["text"] for line in c["lines"]])
        return {"proposals": [proposal(type=e["type"], title=f"{e['type']} {e['line']}", date=e.get("date", ""),
                                       quote=case["lines"][e["line"] - 1]["text"]) for e in case["expected"]]}

    return gate, extract


def find_case(prompt, cases, texts):
    return max((c for c in cases if all(t in prompt for t in texts(c))), key=lambda c: len("".join(texts(c))))


def test_a_model_that_knows_the_answers_passes_every_case(env):
    local, _, calls = env
    local.gate_answer, local.extract_answer = answer_like(find_case)
    report = runner.evaluate_model(BIG, ["gate", "extraction"])
    gate, extraction = report["suites"]["gate"], report["suites"]["extraction"]
    assert gate["accuracy"] == 100.0 and gate["runs"] == len(GATE_CASES), [r for r in gate["results"]
                                                                         if not r["runs"][0]["passed"]]
    assert extraction["accuracy"] == 100.0 and extraction["metrics"]["score"] == 1.0
    assert extraction["metrics"]["invented"] == 0 and extraction["metrics"]["unsupported"] == 0
    # Le chiamate vanno al provider locale con il modello valutato, mai al predefinito
    assert {(c["provider"], c["model"], c["role"]) for c in calls} == {("fake-locale", BIG, roles.EVAL)}


def test_a_model_that_keeps_everything_and_invents_is_marked_down(env):
    local, _, _ = env
    local.gate_answer = {"categories": ["task"]}
    # Un avviso: quasi nessun caso lo aspetta, quindi è davvero inventato
    local.extract_answer = lambda p: {"proposals": [
        proposal(type="alert", title="inventata", quote=find_case(p, EXTRACTION_CASES,
                                                   lambda c: [x["text"] for x in c["lines"]])["lines"][0]["text"])]}
    report = runner.evaluate_model(BIG, ["gate", "extraction"])
    gate, extraction = report["suites"]["gate"], report["suites"]["extraction"]
    keep = sum(c["keep"] for c in GATE_CASES)
    assert gate["passed"] == keep and gate["metrics"]["lost"] == 0
    assert gate["metrics"]["noise"] == round((len(GATE_CASES) - keep) / len(GATE_CASES), 2)
    assert extraction["metrics"]["score"] < 0.5 and extraction["accuracy"] < 20


def test_a_model_that_answers_rubbish_fails_every_case(env):
    local, _, _ = env
    local.gate_answer = local.extract_answer = "boh"
    report = runner.evaluate_model(BIG, ["gate", "extraction"], case_ids=[GATE_CASES[0]["id"], EXTRACTION_CASES[0]["id"]])
    assert [report["suites"][s]["passed"] for s in ("gate", "extraction")] == [0, 0]
    assert report["suites"]["gate"]["metrics"]["invalid"] == 1.0


@pytest.mark.parametrize("keep, passed, failed, ok, metric", [
    (True, True, False, True, {"lost": 0, "noise": 0}),
    (True, False, False, False, {"lost": 1, "noise": 0}),
    (False, True, False, False, {"lost": 0, "noise": 1}),
    (False, False, False, True, {"lost": 0, "noise": 0}),
    (True, True, True, False, {"invalid": 1}),
])
def test_the_gate_grade(keep, passed, failed, ok, metric):
    outcome = grade_gate({"keep": keep}, passed, ["task"] if passed else [], failed)
    assert outcome.passed is ok
    assert {k: outcome.metrics[k] for k in metric} == metric


def candidate(type_="task", quote="compro il latte", date=""):
    return Candidate(type_, "t", "", quote, "", date, "", observed_at=None)


def test_an_invented_proposal_weighs_twice_a_missed_one():
    lines = [Observation(id="a", source_id="s", at="2026-10-15T18:00:00Z", kind="speech", text="compro il latte"),
             Observation(id="b", source_id="s", at="2026-10-15T18:00:00Z", kind="speech", text="chiamo il dentista")]
    case = {"expected": [{"type": "task", "line": 1}, {"type": "task", "line": 2, "also": ["memory"]}]}
    right, second = candidate(), candidate("memory", "chiamo il dentista")
    assert grade_extraction(case, lines, [right, second]).passed
    missed = grade_extraction(case, lines, [right])
    invented = grade_extraction(case, lines, [right, second, candidate()])
    assert not missed.passed and not invented.passed and INVENTED_WEIGHT == 2
    assert missed.metrics["score"] == 0.5 and invented.metrics["score"] == 0.5
    assert grade_extraction({"expected": case["expected"][:1]}, lines, [right, candidate()]).metrics["score"] == 0.33
    assert grade_extraction({"expected": []}, lines, []).metrics["score"] == 1.0
    assert grade_extraction({"expected": []}, lines, [right]).metrics["score"] == 0.0


def test_the_grade_wants_the_type_the_line_and_the_date():
    lines = [Observation(id="a", source_id="s", at="2026-10-15T18:00:00Z", kind="speech", text="compro il latte")]
    case = {"expected": [{"type": "calendar_event", "line": 1, "date": "2026-10-22"}]}
    good = candidate("calendar_event", date="2026-10-22T10:00")
    assert grade_extraction(case, lines, [good]).passed
    for bad in (candidate("task", date="2026-10-22"), candidate("calendar_event", date="2026-10-23"),
                candidate("calendar_event", "altro testo", "2026-10-22")):
        assert not grade_extraction(case, lines, [bad]).passed


def test_case_files_hold_no_machine_of_mine():
    text = json.dumps(GATE_CASES + EXTRACTION_CASES)
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b|/home/", text)


def test_the_held_out_cases_are_reported_apart(env):
    local, _, _ = env
    held = [c for c in GATE_CASES if c.get("split") == "held_out"]
    assert len(held) >= 25 and len(held) - 3 <= 2 * sum(c["keep"] for c in held) <= len(held) + 3
    assert all(c["id"].startswith("ho-") for c in held) and any(c.get("split") for c in EXTRACTION_CASES)
    # Un modello che tiene tutto ciò che è tenuto da parte e scarta il resto
    local.gate_answer = lambda p: {"categories": ["task"] if any(c["input"] in p.split("ATTUALE:")[1]
                                                                  for c in held) else []}
    report = runner.evaluate_model(BIG, ["gate"])
    splits = report["suites"]["gate"]["splits"]
    assert set(splits) == {"dev", "held_out"}
    assert splits["held_out"]["runs"] == len(held) and splits["dev"]["runs"] == len(GATE_CASES) - len(held)
    assert splits["held_out"]["metrics"]["noise_rate"] == 1.0 and splits["held_out"]["metrics"]["lost"] == 0
    assert splits["dev"]["metrics"]["noise_rate"] == 0.0 and splits["dev"]["metrics"]["lost"] > 0.4
    table = runner.compare_markdown([report])
    assert f"- {BIG} [held_out]:" in table and f"- {BIG} [dev]:" in table


def test_suites_without_splits_have_none():
    assert runner._splits([{"id": "a", "runs": []}]) == {}
