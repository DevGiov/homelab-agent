"""W14: i fatti e gli episodi richiamati passano da un modello locale che tiene solo quelli utili alla richiesta.
Modello finto; senza risposta valida resta il comportamento di prima (tutti quelli sopra la soglia)."""
from unittest.mock import patch

import pytest

from app.agent.mode_policy import get_mode_policy
from app.agent.nodes import retrieve_memory as memory_node
from app.memory import recall_relevance
from app.memory.recall_relevance import RecallJudge, RelevantMemories
from app.security.flows import Label


def _fact(fact_id, content, sensitivity=None):
    return {"id": fact_id, "thread_id": "altro", "content": content, "score": 0.8, "untrusted": False,
            "sensitivity": sensitivity, "created_at": "2026-10-01T10:00:00+00:00"}


FACTS = [_fact(1, "Anna lavora il lunedì e il giovedì"), _fact(2, "Il NAS è in cantina"), _fact(3, "Il modello Nova gira su Bedrock")]
EPISODES = [{"id": 10, "content": "Richiesta: stato dei container. Tool: list_containers", "created_at": "2026-10-02", "score": 0.9},
            {"id": 11, "content": "Richiesta: saluta", "created_at": "2026-10-03", "score": 0.5}]


class FakeModel:
    """Il modello finto: tiene i ricordi il cui testo contiene una delle `keep_words`; registra i prompt."""

    def __init__(self, keep_words=(), answer="by_words"):
        self.keep_words, self.answer, self.prompts = keep_words, answer, []

    def __call__(self, prompt, system_prompt, schema_cls, **kw):
        assert schema_cls is RelevantMemories and kw["thinking"] == "off" and kw["max_tokens"] <= 128 and kw["max_retries"] == 1
        self.prompts.append(prompt)
        if self.answer is None:
            return None
        lines = [line for line in prompt.split("BEGIN MEMORIES")[1].splitlines() if line.startswith("[")]
        keep = [int(line[1:line.index("]")]) for line in lines if any(w in line for w in self.keep_words)]
        return RelevantMemories(keep=keep)


@pytest.fixture
def local_model():
    def install(model, provider="locale-finto"):
        return (patch("app.memory.recall_relevance.judge_provider", return_value=provider),
                patch("app.agent.llm_calls.call_llm_structured", model))
    return install


def _judge(model, items, texts, judgeable=None, provider="locale-finto", **kw):
    with patch("app.memory.recall_relevance.judge_provider", return_value=provider), \
            patch("app.agent.llm_calls.call_llm_structured", model):
        return RecallJudge("che modello Amazon uso?", **kw).keep(items, texts, judgeable)


def test_the_model_decides_which_memories_stay():
    model = FakeModel(["Nova"])

    kept = _judge(model, FACTS, [f["content"] for f in FACTS])

    assert [f["id"] for f in kept] == [3]
    prompt = model.prompts[0]
    assert "che modello Amazon uso?" in prompt and "[1] Anna lavora" in prompt and "[3] Il modello Nova" in prompt


def test_the_model_can_keep_everything_or_nothing():
    assert len(_judge(FakeModel(["Anna", "NAS", "Nova"]), FACTS, [f["content"] for f in FACTS])) == 3
    assert _judge(FakeModel(["zzz"]), FACTS, [f["content"] for f in FACTS]) == []  # nessuno utile: una risposta valida


@pytest.mark.parametrize("model", [FakeModel(answer=None), lambda *a, **k: (_ for _ in ()).throw(RuntimeError("giù"))])
def test_no_answer_keeps_all_the_memories(model):
    judge_args = (FACTS, [f["content"] for f in FACTS])
    assert _judge(model, *judge_args) == FACTS


def test_no_private_provider_keeps_all_and_asks_nothing():
    model = FakeModel(["Nova"])
    assert _judge(model, FACTS, [f["content"] for f in FACTS], provider=None) == FACTS
    assert model.prompts == []


def test_after_a_failure_the_judge_does_not_try_again():
    model = FakeModel(answer=None)
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", model):
        judge = RecallJudge("richiesta")
        judge.keep(FACTS, [f["content"] for f in FACTS])
        judge.keep(FACTS, [f["content"] for f in FACTS])
    assert len(model.prompts) == 1


def test_with_no_private_provider_the_judge_looks_it_up_once():
    with patch("app.memory.recall_relevance.judge_provider", return_value=None) as lookup:
        judge = RecallJudge("richiesta")
        judge.keep(FACTS, [f["content"] for f in FACTS])
        judge.keep(FACTS, [f["content"] for f in FACTS])
    assert lookup.call_count == 1


def test_numbers_outside_the_list_are_ignored_and_unjudgeable_memories_stay():
    class Wild:
        def __call__(self, *a, **k):
            return RelevantMemories(keep=[2, 99, -1])
    kept = _judge(Wild(), FACTS, [f["content"] for f in FACTS], judgeable=[True, True, False])
    # [1] e [2] sono i giudicabili (fatti 1 e 2): resta il 2; il terzo non va al modello e resta
    assert [f["id"] for f in kept] == [2, 3]


def test_the_prompt_is_bounded_and_marks_the_data():
    model = FakeModel(["a"])
    _judge(model, [{"id": i} for i in range(30)], ["a" * 1000] * 30, context="x" * 5000)
    prompt = model.prompts[0]
    assert prompt.count("\n[") == recall_relevance.MAX_ITEMS_JUDGED
    assert "a" * (recall_relevance.MAX_ITEM_CHARS + 1) not in prompt
    assert prompt.count("BEGIN MEMORIES") == 1 and "x" * (recall_relevance.MAX_CONTEXT_CHARS + 1) not in prompt


def test_nothing_to_judge_asks_nothing():
    model = FakeModel()
    assert _judge(model, [], []) == []
    assert RecallJudge("  ").keep(FACTS, ["a", "b", "c"]) == FACTS
    assert model.prompts == []


# --- nel nodo della memoria --------------------------------------------------------------------------

POLICY = get_mode_policy("act").memory


def test_recalled_facts_drop_what_the_model_drops_and_the_tag_follows(monkeypatch):
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: list(FACTS))
    judge = RecallJudge("che modello Amazon uso?")
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", FakeModel(["Nova"])):
        text, tag = memory_node._recalled_facts("che modello Amazon uso?", "questo", POLICY, judge=judge)
    assert "Nova" in text and "Anna" not in text and "NAS" not in text
    assert tag.reasons and all("fatto" in r for r in tag.reasons)


def test_recalled_facts_without_a_judge_are_unchanged(monkeypatch):
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: list(FACTS))
    text, _ = memory_node._recalled_facts("q", "questo", POLICY)
    assert "Anna" in text and "NAS" in text and "Nova" in text


def test_a_dropped_set_leaves_no_block(monkeypatch):
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: list(FACTS))
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", FakeModel(["zzz"])):
        text, tag = memory_node._recalled_facts("q", "questo", POLICY, judge=RecallJudge("q"))
    assert text == "" and tag.label == Label.PUBLIC


def test_past_executions_are_judged_too(monkeypatch):
    monkeypatch.setattr(memory_node.episodes, "similar_episodes", lambda task, k: list(EPISODES))
    monkeypatch.setattr(memory_node.facts, "list_entities", lambda **kw: [])
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", FakeModel(["container"])):
        text, _ = memory_node._past_executions("stato dei container", POLICY, judge=RecallJudge("stato dei container"))
    assert "list_containers" in text and "saluta" not in text


def test_a_secret_memory_never_goes_to_the_model(monkeypatch):
    secret = _fact(4, "Password: hunter2", "secret")
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: [secret, FACTS[2]])
    model = FakeModel(["Nova"])
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", model):
        text, _ = memory_node._recalled_facts("q", "questo", POLICY, judge=RecallJudge("q"))
    assert all("hunter2" not in p for p in model.prompts) and "Nova" in text


@pytest.fixture
def node(monkeypatch):
    from app.memory import profile, thread_store
    thread_store.init_db()
    profile.init_profile_db()
    thread_store.delete_thread_messages("t-w14-node")
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: list(FACTS))
    monkeypatch.setattr(memory_node.facts, "list_entities", lambda **kw: [])
    monkeypatch.setattr(memory_node.episodes, "similar_episodes", lambda task, k: list(EPISODES))
    monkeypatch.setattr(memory_node.procedures, "relevant_templates", lambda task, k: [])
    yield
    thread_store.delete_thread_messages("t-w14-node")


def _node(**state):
    return memory_node.retrieve_memory_node({"thread_id": "t-w14-node", "task": "che modello Amazon uso?", "mode": "act", **state})


def test_the_memory_node_filters_facts_and_episodes_with_one_judge(node):
    model = FakeModel(["Nova", "container"])
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", model):
        context = _node(routing_context="User: ciao")["memory_context"]
    assert "Nova" in context and "Anna" not in context and "NAS" not in context
    assert "list_containers" in context and "saluta" not in context
    assert len(model.prompts) == 2 and "User: ciao" in model.prompts[0]  # facts, episodes


def test_the_memory_node_keeps_the_threshold_result_without_an_answer(node):
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", FakeModel(answer=None)):
        context = _node()["memory_context"]
    assert "Anna" in context and "NAS" in context and "Nova" in context and "saluta" in context


def test_a_secret_request_is_not_sent_to_the_judge(node):
    model = FakeModel(["Nova"])
    with patch("app.memory.recall_relevance.judge_provider", return_value="locale-finto"), \
            patch("app.agent.llm_calls.call_llm_structured", model):
        context = _node(routing_tag={"label": "secret", "untrusted": False, "reasons": []})["memory_context"]
    assert model.prompts == [] and "Anna" in context
