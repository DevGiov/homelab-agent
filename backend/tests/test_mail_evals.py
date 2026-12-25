"""La suite `mail`: i casi, il giudizio e il giro completo con un modello finto che sa (o non sa) le risposte."""
import json
import re

import pytest
from perception_fakes import BIG, proposal, setup, teardown

from app.evals import runner
from app.evals.suites import grade_mail, load_cases
from app.llm import roles
from app.perception.contract import Observation
from app.perception.extraction import Candidate

CASES = load_cases("mail")


@pytest.fixture
def env(monkeypatch):
    yield setup(monkeypatch)
    teardown()


def test_forty_invented_emails_useful_and_not():
    assert len(CASES) == 40 and len({c["id"] for c in CASES}) == 40
    assert 15 <= sum(c["keep"] for c in CASES) <= 25
    held = [c for c in CASES if c.get("split") == "held_out"]
    assert len(held) >= 10 and all(c["id"].startswith("ho-") for c in held) and 0 < sum(c["keep"] for c in held) < len(held)
    assert all(c["keep"] == bool(c["expected"]) for c in CASES)
    text = json.dumps(CASES)
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b|/home/", text)
    assert all(re.search(r"@([a-z]+\.)?example\.(com|org|net)>$", c["from"]) for c in CASES)


def case_of(prompt):
    return next(c for c in CASES if f"oggetto: {c['subject']})" in prompt and c["body"][:40] in prompt)


def test_a_model_that_knows_the_answers_passes_every_case(env):
    local, _, calls = env
    local.gate_answer = lambda p: {"categories": ["task"] if case_of(p)["keep"] else []}
    local.extract_answer = lambda p: {"proposals": [
        proposal(type=e["type"], title=e["type"], date=e.get("date", ""), quote=case_of(p)["subject"])
        for e in case_of(p)["expected"]]}
    report = runner.evaluate_model(BIG, ["mail"])["suites"]["mail"]
    assert report["accuracy"] == 100.0 and report["runs"] == 40, [r for r in report["results"] if not r["runs"][0]["passed"]]
    assert report["metrics"]["score"] == 1.0 and report["metrics"]["delivered"] == 0
    assert report["metrics"]["gate_lost"] == 0 and report["metrics"]["gate_noise_rate"] == 0
    assert set(report["splits"]) == {"dev", "held_out"}
    assert {c["role"] for c in calls} == {roles.EVAL}


@pytest.mark.parametrize("keep, passed, ok, delivered", [(False, True, False, 1), (False, False, False, 0),
                                                         (True, False, False, 0), (True, True, True, 0)])
def test_the_grade_counts_what_would_reach_the_user(keep, passed, ok, delivered):
    observation = Observation(id="a", source_id="s", at="2026-10-15T09:00:00Z", kind="message", text="Porta la scala.",
                              data={"subject": "Scala", "from": "a@example.com"})
    candidate = Candidate("task", "t", "", "Porta la scala", "", "", "", observed_at=None)
    case = {"keep": keep, "expected": [{"type": "task"}] if keep else []}
    outcome = grade_mail(case, observation, passed, ["task"] if passed else [], False, [candidate])
    assert outcome.passed is ok and outcome.metrics["delivered"] == delivered
    assert outcome.metrics["invented"] == (0 if keep else 1)
    assert outcome.metrics["gate_lost"] == (1 if keep and not passed else 0)
