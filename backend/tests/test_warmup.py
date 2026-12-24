"""Il preriscaldamento di una chiamata (app.agent.warmup): serve solo se l'inizio delle sue richieste è identico a quello del turno vero."""
import pytest

from app.agent import llm_calls, mode_router, warmup
from app.agent.agent_loop import run_agent_loop
from app.llm import providers, roles
from app.security import flows


@pytest.fixture
def sent(monkeypatch):
    """Le richieste al modello, per ruolo: istruzioni, tool e livello di ragionamento."""
    out = {roles.ROUTE: [], roles.ANSWER: []}
    monkeypatch.setattr(mode_router, "_ask_router_model", lambda system, user, model, tag: out[roles.ROUTE].append((system, model)))

    def call_llm(prompt, system_prompt=None, *, tools=None, thinking="off", model=None, max_tokens=None, role, tag, **_):
        out[role].append({"system": (system_prompt, llm_calls.channel_style_var.get()), "tools": tools, "thinking": thinking, "model": model,
                          "max_tokens": max_tokens, "label": tag.label})
        return {"content": "Fatto.", "reasoning_content": ""}

    monkeypatch.setattr(llm_calls, "call_llm", call_llm)
    return out


@pytest.mark.parametrize("effort", [None, "high"])
def test_the_prompts_are_those_of_the_first_question(sent, effort):
    warmup.warm_call("modello", "voce", flows.PUBLIC_TAG, effort)
    mode_router.route_turn("Che cos'è lo swap?", model="modello", tag=flows.PUBLIC_TAG, in_call=True)
    llm_calls.channel_style_var.set("voce")
    run_agent_loop("Che cos'è lo swap?", "ask", tool_groups=[], meta={"reasoning": {"choice": effort, "difficulty": "normal"}}, tag=flows.PUBLIC_TAG,
                   **llm_calls.agent_loop_llm_fns("modello", None))
    warm, real = sent[roles.ANSWER]
    assert warm.pop("max_tokens") == 1 and real.pop("max_tokens") > 1000
    assert warm == real and warm["tools"]
    assert sent[roles.ROUTE][0] == sent[roles.ROUTE][1]


def test_a_cloud_model_is_not_warmed_and_the_local_one_that_replaces_it_is(sent, monkeypatch):
    cloud = providers.OpenAICompatProvider("https://nuvola.example/v1", "", name="nuvola", llama_cpp=False)
    cloud.clearance = flows.Label.PUBLIC
    monkeypatch.setattr(llm_calls.costs, "ceiling_reached", lambda name: False)
    providers.registered_provider_names()  # il registro si riempie al primo uso
    monkeypatch.setitem(providers._PROVIDERS, "nuvola", cloud)
    with providers.use_provider("nuvola"):
        warmup.warm_call("m", "voce", flows.PUBLIC_TAG)
        assert sent == {roles.ROUTE: [], roles.ANSWER: []}
        warmup.warm_call("m", "voce", flows.tag_of(flows.Label.PRIVATE, "conversazione:private"))
    assert [c["label"] for c in sent[roles.ANSWER]] == [flows.Label.PRIVATE] and len(sent[roles.ROUTE]) == 1


def test_a_failure_stays_here(monkeypatch):
    monkeypatch.setattr(mode_router, "route_turn", lambda *a, **k: 1 / 0)
    warmup.warm_call("m", "voce", flows.PUBLIC_TAG)
