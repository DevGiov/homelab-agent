"""Il router decide con il modello: nessuna scorciatoia a parole chiave sul percorso normale."""
import json
from unittest.mock import MagicMock, patch

import pytest

from app.agent import mode_router
from app.agent.mode_router import route_turn
from app.agent.nodes import routing, web_prefetch
from app.security.flows import PUBLIC_TAG


def _provider(payload: dict) -> MagicMock:
    provider = MagicMock()
    provider.chat.return_value = {"content": json.dumps(payload)}
    return provider


def _route(query: str, answer: dict, **kwargs):
    """Il router con un modello finto che risponde `answer`; restituisce (decisione, provider)."""
    provider = _provider({"web_search_needed": False, "web_search_query": None, **answer})
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        return route_turn(query, tag=PUBLIC_TAG, **kwargs), provider


# Frasi che i vecchi elenchi di parole prendevano alla lettera, e varianti in altre lingue: decide la risposta del modello
@pytest.mark.parametrize("query", [
    "ciao", "hello", "chi sei?", "who are you?", "quién eres", "wer bist du", "presentati",
])
def test_greetings_and_identity_go_to_the_model(query):
    decision, provider = _route(query, {"mode": "chat"})
    assert decision.mode == "chat"
    provider.chat.assert_called_once()


def test_greeting_words_do_not_force_the_mode():
    # "ciao" iniziale non basta più per chat: il modello vede una richiesta operativa
    decision, _ = _route("ciao, riavvia il container 125", {"mode": "act"})
    assert decision.mode == "act"


@pytest.mark.parametrize("query", [
    "spegni ct 125", "stop ct 125", "riavvia il container 125", "mostrami i container", "list containers",
    "dimmi i file in /opt", "what files are in /opt", "arrête le conteneur 125", "starte den Container 125",
    "fai un backup del ct 125", "controlla lo stato del container 125",
])
def test_container_and_filesystem_commands_follow_the_model(query):
    decision, provider = _route(query, {"mode": "act"})
    assert decision.mode == "act"
    provider.chat.assert_called_once()
    # E se il modello decide altro, non c'è una scorciatoia che lo scavalchi
    decision, _ = _route(query, {"mode": "ask", "web_search_needed": True, "web_search_query": "x"})
    assert decision.mode == "ask"


@pytest.mark.parametrize("query", [
    "cosa è un container", "what is a container", "differenza tra container e vm", "what is proxmox",
    "come funziona il protocollo http", "chi ha inventato linux", "¿qué es un contenedor?",
])
def test_conceptual_questions_follow_the_model(query):
    decision, provider = _route(query, {"mode": "ask", "web_search_needed": True, "web_search_query": "q"})
    assert decision.mode == "ask"
    assert decision.web_search_needed is True
    provider.chat.assert_called_once()
    decision, _ = _route(query, {"mode": "chat"})
    assert decision.mode == "chat"


@pytest.mark.parametrize("query", [
    "crea un piano per migrare il database", "pianifica l'aggiornamento di Proxmox", "plan the migration to debian 13",
    "sviluppa una strategia per il backup", "fais un plan pour migrer la base",
])
def test_explicit_plan_requests_follow_the_model(query):
    decision, _ = _route(query, {"mode": "plan"})
    assert decision.mode == "plan"
    # Una parola del vecchio elenco non scavalca più il modello
    decision, _ = _route(query, {"mode": "ask"})
    assert decision.mode == "ask"


def test_force_mode_still_wins_over_the_model():
    decision, _ = _route("ciao", {"mode": "chat"}, force_mode="plan")
    assert decision.mode == "plan"


def test_forced_mode_with_web_off_still_calls_the_router_but_keeps_the_user_choices():
    # Modalità e ricerca web le ha scelte l'utente; la difficoltà la decide il router (REASONING_EFFORT_DESIGN, 3)
    provider = _provider({"mode": "chat", "web_search_needed": True, "difficulty": "easy"})
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        decision = route_turn("ciao", force_mode="act", web_search_override="off", tag=PUBLIC_TAG)
    provider.chat.assert_called_once()
    assert (decision.mode, decision.web_search_needed, decision.difficulty) == ("act", False, "easy")


@pytest.mark.parametrize("value, expected", [("hard", "hard"), ("EASY", "easy"), ("difficile", None), (3, None), (None, None)])
def test_difficulty_comes_from_the_model_and_an_invalid_value_is_no_decision(value, expected):
    decision, _ = _route("calcola l'integrale", {"mode": "ask", "difficulty": value})
    assert decision.difficulty == expected


def test_difficulty_is_salvaged_from_a_truncated_reply():
    provider = MagicMock()
    provider.chat.return_value = {"content": '{"mode": "act", "difficulty": "hard", "tool_groups": ["cal'}
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        assert route_turn("sposta tutti gli eventi", tag=PUBLIC_TAG).difficulty == "hard"


# --- immagini ---

@pytest.mark.parametrize("query", ["Cosa vedi in questa immagine?", "Describe this image", "Was siehst du auf dem Bild?"])
def test_image_only_comes_from_the_model(query):
    decision, provider = _route(query, {"mode": "chat", "image_only": True}, has_images=True)
    assert decision.mode == "chat"
    assert decision.image_only is True
    assert decision.to_dict()["image_only"] is True
    # Il modello sa che c'è un'immagine
    assert "Attached images: yes" in provider.chat.call_args.args[0][1]["content"]


def test_image_with_external_question_is_not_image_only():
    decision, _ = _route("Quanto costa questo visore?", {"mode": "ask", "web_search_needed": True,
                                                         "web_search_query": "visore prezzo", "image_only": False},
                         has_images=True)
    assert decision.image_only is False
    assert decision.web_search_needed is True


def test_image_only_is_none_without_images_or_a_valid_value():
    decision, _ = _route("ciao", {"mode": "chat", "image_only": True}, has_images=False)
    assert decision.image_only is None
    decision, _ = _route("descrivi", {"mode": "chat", "image_only": "sì"}, has_images=True)
    assert decision.image_only is None
    decision, _ = _route("descrivi", {"mode": "chat"}, has_images=True)
    assert decision.image_only is None


def test_image_only_is_salvaged_from_truncated_json():
    salvaged = mode_router._salvage_router_fields('{"mode": "chat", "web_search_needed": false, "image_only": true, "rea')
    assert salvaged["image_only"] is True


def test_prefetch_with_forced_web_skips_only_when_the_model_said_image_only(monkeypatch):
    search = MagicMock(return_value={"query": "q", "success": True, "sources": [], "summary_text": "x"})
    monkeypatch.setattr("app.registry.web_search.execute_search", search)
    monkeypatch.setattr(web_prefetch, "formulate_visual_search_query", lambda *a, **k: "q")
    state = {"task": "Describe this image", "web_search": "on", "images": ["data:image/png;base64,AAAA"]}
    web_prefetch.web_prefetch_node({**state, "route_decision": {"mode": "chat", "image_only": True}})
    search.assert_not_called()
    web_prefetch.web_prefetch_node({**state, "route_decision": {"mode": "chat", "image_only": False}})
    search.assert_called_once()


# --- il prompt porta ciò che le scorciatoie codificavano ---

def test_router_prompt_covers_what_the_shortcuts_encoded():
    _, provider = _route("qualcosa", {"mode": "chat"})
    system_prompt = provider.chat.call_args.args[0][0]["content"]
    for expected in ("container/VM operations", "inspecting local files", "conceptual/theoretical explanations",
                     "greetings", "who are you", "explicitly asks for a plan", "whatever language", "image_only"):
        assert expected in system_prompt, expected


# --- ripiego senza modello ---

@pytest.mark.parametrize("query,previous,expected", [
    ("spegni ct 125", None, "act"),
    ("ciao", None, "chat"),
    ("crea un piano per migrare il database", None, "plan"),
    ("Spiegami la differenza tra ZFS e Btrfs", None, "ask"),
    ("Procedi con base", "act", "act"),
])
def test_offline_fallback_keeps_working(query, previous, expected):
    offline = MagicMock()
    offline.chat.return_value = {"content": ""}
    with patch("app.agent.mode_router.get_provider", return_value=offline):
        decision = route_turn(query, previous_mode=previous, tag=PUBLIC_TAG)
    assert decision.mode == expected
    assert decision.reasoning == "Fallback decision due to router timeout/offline"
    assert decision.intent is None and decision.image_only is None


@pytest.mark.parametrize("channel, override, told", [("voice", "auto", True), (None, "auto", False), ("voice", "on", False)])
def test_in_a_call_the_router_searches_only_what_changes(channel, override, told):
    provider = _provider({"mode": "ask", "web_search_needed": False})
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        routing.mode_router_node({"task": "quando è uscito il primo iPhone?", "channel": channel, "web_search": override,
                                  "tag": PUBLIC_TAG.to_dict()})
    assert ("on a phone call" in str(provider.chat.call_args)) is told
