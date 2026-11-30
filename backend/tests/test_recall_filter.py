"""Memoria richiamata secondo il provider (docs/sensitivity/SENSITIVITY_DESIGN.md, 9.7).

Con un provider che non riceve `private` la memoria di altri contesti entra solo se può riceverla, il tag del turno
è quello di ciò che è entrato davvero, e la risposta dice quanti ricordi sono stati esclusi. Valori inventati."""
from unittest.mock import MagicMock

import pytest

from app.agent import llm_calls
from app.agent.nodes import retrieve_memory as memory_node
from app.api import agent_runner
from app.api.schemas import ChatResponse
from app.llm import providers
from app.llm.providers import LLMProvider
from app.memory import profile, thread_store
from app.security.flows import Label

THREAD = "t-recall-filter"
PROFILE = "Profilo inventato: usa Debian."


class _Fake(LLMProvider):
    def __init__(self, name: str, clearance: Label):
        self.name = name
        self.clearance = clearance

    def _chat(self, messages, **kw):
        return {"content": "ok", "reasoning_content": "", "metrics": {}}

    def health(self):
        return True

    def list_models(self):
        return []


def _fact(fact_id, content, sensitivity=None, score=0.8, thread="altro"):
    return {"id": fact_id, "thread_id": thread, "content": content, "score": score, "untrusted": False,
            "sensitivity": sensitivity, "created_at": "2026-10-01T10:00:00+00:00"}


FACTS = [
    _fact(1, "Il codice cliente è 4458812"),                          # senza etichetta: private
    _fact(2, "Il NAS è in cantina", "public", score=0.7),
    _fact(3, "La nonna ha un cane", None, score=0.4),                 # private, poco pertinente
    _fact(4, "Il router è un modello X", "internal", score=0.6),
]
EPISODES = [
    {"id": 10, "content": "Richiesta: stato dei container. Tool: list_containers", "created_at": "2026-10-02", "score": 0.9},   # internal
    {"id": 11, "content": "Richiesta: saluta", "created_at": "2026-10-03", "sensitivity": "public", "score": 0.5},
    {"id": 12, "content": "Richiesta: scrivi a Anna", "created_at": "2026-10-04", "sensitivity": "private", "score": 0.7},
]
TEMPLATES = [{"id": 20, "title": "Riavvio", "content": "Passi per riavviare un servizio"}]


@pytest.fixture
def memory(monkeypatch):
    thread_store.init_db()
    thread_store.delete_thread_messages(THREAD)
    profile.init_profile_db()
    profile.save_profile(PROFILE)
    providers.register_provider(_Fake("casa", Label.PRIVATE))
    providers.register_provider(_Fake("nuvola", Label.PUBLIC))
    providers.register_provider(_Fake("azienda", Label.INTERNAL))
    providers.set_provider_settings("casa", "casa")
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: list(FACTS))
    monkeypatch.setattr(memory_node.facts, "list_entities", lambda **kw: [])
    monkeypatch.setattr(memory_node.episodes, "similar_episodes", lambda task, k: list(EPISODES)[:k])
    monkeypatch.setattr(memory_node.procedures, "relevant_templates", lambda task, k: list(TEMPLATES)[:k])
    yield
    thread_store.delete_thread_messages(THREAD)
    profile.save_profile("")


def _run(provider, mode="act", **state):
    with providers.use_provider(provider):
        return memory_node.retrieve_memory_node({"thread_id": THREAD, "task": "stato dei container", "mode": mode, **state})


def test_a_public_provider_gets_only_public_memory_and_the_turn_stays_public(memory):
    res = _run("nuvola")
    context = res["memory_context"]
    assert "Il NAS è in cantina" in context
    assert "4458812" not in context and "nonna" not in context and "router" not in context
    assert PROFILE not in context and "list_containers" not in context and "Riavvio" not in context
    assert "scrivi a Anna" not in context and "saluta" in context
    assert res["tag"]["label"] == "public" and "memoria:profilo" not in res["tag"]["reasons"]
    # Esclusi: 3 fatti (2 private, 1 internal), 2 episodi, 1 procedura, il profilo. Pertinenti (>= 0.55): fatto 1 (0.8),
    # fatto 4 (0.6), episodi 10 (0.9) e 12 (0.7), profilo; la procedura non ha punteggio, il fatto 3 è 0.4
    assert {k: v for k, v in res["memory_withheld"].items() if k != "local_provider"} == {"count": 7, "relevant": 5, "labels": ["internal", "private"]}
    assert res["memory_withheld"]["local_provider"] == llm_calls.fallback_provider_name()


def test_an_internal_provider_gets_internal_facts_and_procedures_but_not_private(memory):
    res = _run("azienda")
    context = res["memory_context"]
    assert "Il router è un modello X" in context and "Il NAS è in cantina" in context
    assert "list_containers" in context and "Riavvio" in context
    assert "4458812" not in context and "nonna" not in context and "scrivi a Anna" not in context
    assert PROFILE not in context
    assert res["tag"]["label"] == "internal"
    # Esclusi: fatti 1 (0.8) e 3 (0.4), episodio 12 (0.7), profilo
    assert {k: v for k, v in res["memory_withheld"].items() if k != "local_provider"} == {"count": 4, "relevant": 3, "labels": ["private"]}


def test_a_local_provider_gets_everything_exactly_as_before(memory):
    res = _run("casa")
    assert llm_calls.recall_destination() is None
    assert res["memory_withheld"] is None  # sempre presente: azzera l'avviso di un turno precedente
    assert res["tag"]["label"] == "private"
    facts_block = ("### Fatti ricordati da altre conversazioni (possono essere superati: verificali con i tool prima di agire):\n"
                   "- [2026-10-01] Il codice cliente è 4458812\n- [2026-10-01] Il NAS è in cantina\n"
                   "- [2026-10-01] La nonna ha un cane\n- [2026-10-01] Il router è un modello X")
    episodes_block = ("### Esecuzioni simili passate (tool usati ed esito):\n"
                      "- [2026-10-02] Richiesta: stato dei container. Tool: list_containers\n"
                      "- [2026-10-03] Richiesta: saluta\n- [2026-10-04] Richiesta: scrivi a Anna")
    templates_block = ("### Procedure approvate dall'utente per richieste simili (seguile, adattando i valori):\n"
                       "**Riavvio**\nPassi per riavviare un servizio")
    assert res["memory_context"] == "\n\n".join(
        [f"### Profilo dell'utente (scritto dall'utente):\n{PROFILE}", facts_block, episodes_block, templates_block])


def test_a_private_provider_that_is_not_the_fallback_is_not_filtered(memory):
    providers.set_provider_settings("nuvola", "casa")
    providers.register_provider(_Fake("altra-casa", Label.PRIVATE))
    with providers.use_provider("altra-casa"):
        assert llm_calls.recall_destination() is None
    with providers.use_provider("nuvola"):
        assert llm_calls.recall_destination().clearance == Label.PUBLIC
    with providers.use_provider("azienda"):
        assert llm_calls.recall_destination().id == "provider:azienda"


def test_an_unusable_turn_provider_does_not_filter(memory):
    providers.replace_provider("nuvola", None, Label.PUBLIC, providers.DISABLED)
    with providers.use_provider("nuvola"):
        assert llm_calls.recall_destination() is None


def test_conversation_messages_and_summary_are_never_filtered(memory):
    thread_store.save_user_message(THREAD, "messaggio riservato", user_msg_id="u1", sensitivity="private")
    thread_store.save_assistant_message(THREAD, {"response": "risposta riservata", "sensitivity": {"label": "private"}}, ast_msg_id="a1")
    thread_store.save_user_message(THREAD, "domanda corrente", user_msg_id="u2")
    res = _run("nuvola", mode="ask", task="domanda corrente")
    context = res["memory_context"]
    assert "User: messaggio riservato" in context and "Assistant: risposta riservata" in context
    assert "4458812" not in context  # la memoria di altri contesti resta filtrata
    # Il turno ripiega come oggi, per la conversazione e non per i ricordi: gli esclusi non compaiono nei motivi
    assert res["tag"]["label"] == "private"
    assert not any(r.startswith("memoria:fatto") or r == "memoria:profilo" for r in res["tag"]["reasons"])
    assert res["memory_withheld"]["count"] == 4  # profilo e fatti 1, 3 e 4 (internal)


def test_facts_beyond_the_limit_are_not_withheld_and_allowed_ones_fill_the_slots(memory, monkeypatch):
    many = [_fact(i, f"privato {i}", score=0.9) for i in range(1, 4)] + [_fact(i, f"pubblico {i}", "public") for i in range(4, 12)]
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: many)
    withheld = memory_node.Withheld()
    destination = llm_calls.Destination("provider:x", "model", Label.PUBLIC)
    text, tag = memory_node._recalled_facts("q", "t", memory_node.get_mode_policy("ask").memory, destination, withheld)
    assert text.count("pubblico") == 5 and "privato" not in text and tag.label == Label.PUBLIC
    assert withheld.to_dict() == {"count": 3, "relevant": 3, "labels": ["private"]}
    # Senza destinazione i primi `facts_k` come prima
    text, tag = memory_node._recalled_facts("q", "t", memory_node.get_mode_policy("ask").memory)
    assert text.count("privato") == 3 and text.count("pubblico") == 2 and tag.label == Label.PRIVATE


def test_withheld_notice_threshold_and_profile(memory):
    withheld = memory_node.Withheld()
    withheld.add(memory_node.flows.tag_of("private", "x"), memory_node.WITHHELD_NOTICE_SCORE)
    withheld.add(memory_node.flows.tag_of("internal", "x"), memory_node.WITHHELD_NOTICE_SCORE - 0.001)
    withheld.add(memory_node.flows.tag_of("internal", "x"), None)
    assert withheld.to_dict() == {"count": 3, "relevant": 1, "labels": ["internal", "private"]}


def test_nothing_withheld_leaves_the_state_without_the_key(memory, monkeypatch):
    thread_store.save_user_message(THREAD, "ciao", user_msg_id="u1")
    # Memoria vuota di ricordi privati: solo fatti pubblici e niente profilo
    profile.save_profile("")
    monkeypatch.setattr(memory_node.facts, "search_facts", lambda *a, **kw: [_fact(2, "Il NAS è in cantina", "public")])
    res = _run("nuvola", mode="ask")
    assert res["memory_withheld"] is None and res["tag"]["label"] == "public"


def test_the_chat_response_carries_memory_withheld():
    sess = MagicMock()
    sess.get_metrics.return_value = {}
    sess.fallbacks = []
    withheld = {"count": 2, "relevant": 1, "labels": ["private"]}
    state = {"mode": "ask", "final_response": "ok", "memory_withheld": withheld}
    resp = agent_runner._chat_response(state, THREAD, None, "nuvola", None, "normal", sess)
    assert resp.memory_withheld == withheld
    assert resp.model_dump()["memory_withheld"] == withheld
    assert agent_runner._chat_response({"mode": "ask"}, THREAD, None, "nuvola", None, "normal", sess).memory_withheld is None
    assert "memory_withheld" in ChatResponse.model_fields


# --- Il tool recall_memory segue la stessa regola ---------------------------------------------------------------

def _recall_tool(provider):
    from app.registry.memory import MemoryRegistry
    from app.security import flows
    facts_hits = [{**f, "entities": []} for f in FACTS]
    with providers.use_provider(provider), pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.registry.memory.facts.search_facts", lambda *a, **kw: list(facts_hits))
        out = MemoryRegistry().execute_tool("recall_memory", {"query": "q"})
    return out, flows.result_tag("recall_memory", {"query": "q"}, out).label


def test_recall_tool_on_a_cloud_turn_returns_only_what_the_provider_can_receive(memory):
    out, label = _recall_tool("nuvola")
    assert [r["fact"] for r in out["results"]] == ["Il NAS è in cantina"]
    assert out["results"][0]["sensitivity"] == "public"
    assert "3 fatti pertinenti esclusi" in out["note"]
    assert label == Label.PUBLIC  # il tag del risultato è quello dei fatti restituiti


def test_recall_tool_on_the_local_provider_returns_everything_labelled(memory):
    out, label = _recall_tool("casa")
    assert len(out["results"]) == 4 and "note" not in out
    assert [r["sensitivity"] for r in out["results"]] == ["private", "public", "private", "internal"]
    assert label == Label.PRIVATE


def test_recall_tool_result_without_labels_stays_private():
    from app.security import flows
    assert flows.result_tag("recall_memory", {}, {"results": [{"fact": "x"}]}).label == Label.PRIVATE
    assert flows.result_tag("recall_memory", {}, {"results": []}).label == Label.PUBLIC
