import json
import unittest
from unittest.mock import MagicMock, patch

from app.agent.mode_router import get_dynamic_capabilities_summary, route_turn
from app.agent.nodes.web_prefetch import should_prefetch_web, web_prefetch_node
from app.api.schemas import ChatRequest
from app.security.flows import PUBLIC_TAG


class TestRouterAndPrefetch(unittest.TestCase):
    def test_mode_continuity_in_act_thread(self):
        """Verifica che un messaggio di follow-up in un thread 'act' mantenga la modalità 'act'."""
        follow_ups = [
            "Ok, la descrizione di esso deve contenere 'Test test'",
            "Ora eliminalo",
            "cambia l'orario alle 15:00",
            "e per la cartella /root?",
        ]
        # Con chiamata LLM mockata che rispetta la continuity
        mock_response = MagicMock()
        mock_response.chat.return_value = {"content": json.dumps({
            "mode": "act",
            "web_search_needed": False,
            "web_search_query": None,
            "reasoning": "Follow up in active action thread"
        })}
        with patch("app.agent.mode_router.get_provider", return_value=mock_response):
            for q in follow_ups:
                decision = route_turn(
                    user_input=q,
                    previous_mode="act",
                    last_tool_used="calendar_create_event",
                    conversation_context="User: Crea un evento\nAssistant: Evento creato con id 123", tag=PUBLIC_TAG
                )
                self.assertEqual(decision.mode, "act", f"Expected 'act' continuity for follow-up: '{q}'")

    def test_router_model_json_parsing_and_leak_immunity(self):
        """Verifica la resilienza del parser a tag think, markdown fences e risposte complesse."""
        # 1. Risposta con tag <think> e json fence
        mock_response = MagicMock()
        mock_response.chat.return_value = {"content": "<think>Let's ponder: this is external question.</think>\n```json\n{\"mode\": \"ask\", \"web_search_needed\": true, \"web_search_query\": \"DLSS 5 features and release\", \"reasoning\": \"Hardware release inquiry\"}\n```"}
        with patch("app.agent.mode_router.get_provider", return_value=mock_response):
            decision = route_turn("Parlami del DLSS 5", tag=PUBLIC_TAG)
            self.assertEqual(decision.mode, "ask")
            self.assertTrue(decision.web_search_needed)
            self.assertEqual(decision.web_search_query, "DLSS 5 features and release")

        # 2. Risposta raw non-JSON con think tag (fallback parsing resiliente)
        mock_raw = MagicMock()
        mock_raw.chat.return_value = {"content": "<think>Thinking about options: chat, ask, act, plan.</think> act"}
        with patch("app.agent.mode_router.get_provider", return_value=mock_raw):
            decision = route_turn("qualcosa di anomalo 123", tag=PUBLIC_TAG)
            self.assertEqual(decision.mode, "act")

    def test_router_fallback_when_llm_unavailable(self):
        """Senza LLM il router applica il fallback deterministico (parole intere, nessuna sottostringa)."""
        cases = [
            ("Dammi informazioni sul container immich", None, "act", False),
            ("Procedi con base", "act", "act", False),
            ("Riorganizza il progetto in moduli", None, "chat", False),  # "progetto"/"project" non è infrastruttura
            ("Explain how to select a database", None, "chat", False),  # "select" contiene "ct"
            ("Spiegami la differenza tra ZFS e Btrfs", None, "ask", True),
            ("cerca un container immich aggiornato", None, "act", False),
            ("crea un piano per migrare il database", None, "plan", False),
        ]
        with patch("app.agent.mode_router.get_provider") as get_provider:
            get_provider.return_value.chat.return_value = {"content": "", "reasoning_content": ""}
            for query, previous_mode, expected_mode, expected_web in cases:
                decision = route_turn(query, previous_mode=previous_mode, tag=PUBLIC_TAG)
                self.assertEqual(decision.mode, expected_mode, f"mode per '{query}'")
                self.assertEqual(decision.web_search_needed, expected_web, f"web per '{query}'")
                self.assertEqual(decision.reasoning, "Fallback decision due to router timeout/offline")

    def test_dynamic_capabilities_summary(self):
        """Verifica che il riassunto delle capabilities dinamiche sia popolato e utilizzi la cache."""
        summary1 = get_dynamic_capabilities_summary()
        self.assertIsInstance(summary1, str)
        self.assertIn("Calendar", summary1)
        self.assertIn("Automations", summary1)
        # Seconda chiamata immediata deve restituire la cache
        summary2 = get_dynamic_capabilities_summary()
        self.assertEqual(summary1, summary2)

    def test_should_prefetch_web_auto_mode(self):
        # 1. Il modello (finto) decide: operazioni locali e saluti senza ricerca web
        local = MagicMock()
        local.chat.return_value = {"content": json.dumps({"mode": "act", "web_search_needed": False, "web_search_query": None})}
        with patch("app.agent.mode_router.get_provider", return_value=local):
            self.assertFalse(should_prefetch_web("elenca i file in /opt del container 125", tag=PUBLIC_TAG))
            self.assertFalse(should_prefetch_web("stato container 125", tag=PUBLIC_TAG))
            self.assertFalse(should_prefetch_web("ciao come stai?", tag=PUBLIC_TAG))

        # 2. Senza modello: ripiego a parole intere, nessuna ricerca per infrastruttura locale e chiacchiere
        offline = MagicMock()
        offline.chat.return_value = {"content": ""}
        with patch("app.agent.mode_router.get_provider", return_value=offline):
            self.assertFalse(should_prefetch_web("stop ct 125", tag=PUBLIC_TAG))
            self.assertFalse(should_prefetch_web("ciao come stai?", tag=PUBLIC_TAG))

        # 3. External questions with mocked model -> True
        mock_response = MagicMock()
        mock_response.chat.return_value = {"content": json.dumps({
            "mode": "ask",
            "web_search_needed": True,
            "web_search_query": "Claude 3.7 vs GPT-5 benchmarks",
            "reasoning": "Comparison of external models"
        })}
        with patch("app.agent.mode_router.get_provider", return_value=mock_response):
            self.assertTrue(should_prefetch_web("Confronta Claude e GPT-5", tag=PUBLIC_TAG))

    def test_web_prefetch_node_modes(self):
        mock_search_result = {
            "sources": [{"title": "Test", "url": "https://example.com", "snippet": "Sample"}],
            "raw_text": "Sample text",
            "mode": "live"
        }

        with patch("app.registry.web_search.execute_search", return_value=mock_search_result):
            # 1. Mode OFF: should skip
            s_off = {"task": "quali sono le novità di debian 13?", "web_search": "off"}
            res_off = web_prefetch_node(s_off)
            self.assertIsNone(res_off.get("web_prefetch_data"))

            # 2. Mode False (boolean): should skip
            s_false = {"task": "quali sono le novità di debian 13?", "web_search": False}
            res_false = web_prefetch_node(s_false)
            self.assertIsNone(res_false.get("web_prefetch_data"))

            # 3. Mode AUTO: with route_decision web_search_needed=False -> skip
            s_auto_skip = {
                "task": "spegni il container 125",
                "web_search": "auto",
                "route_decision": {"web_search_needed": False, "mode": "act"}
            }
            res_auto_skip = web_prefetch_node(s_auto_skip)
            self.assertIsNone(res_auto_skip.get("web_prefetch_data"))

            # 4. Mode AUTO: with route_decision web_search_needed=True -> execute with reformulated query
            s_auto_exec = {
                "task": "Parlami del DLSS 5",
                "web_search": "auto",
                "route_decision": {
                    "web_search_needed": True,
                    "web_search_query": "NVIDIA DLSS 5 announcement",
                    "mode": "ask"
                }
            }
            res_auto_exec = web_prefetch_node(s_auto_exec)
            self.assertIsNotNone(res_auto_exec.get("web_prefetch_data"))
            self.assertEqual(len(res_auto_exec["web_prefetch_data"]["sources"]), 1)
            self.assertEqual(res_auto_exec["web_prefetch_metadata"]["query"], "NVIDIA DLSS 5 announcement")

            # 5. Mode ON: executes even for container commands
            s_on = {"task": "spegni il container 125", "web_search": "on"}
            res_on = web_prefetch_node(s_on)
            self.assertIsNotNone(res_on.get("web_prefetch_data"))

    def test_chat_request_schema_normalization(self):
        r1 = ChatRequest(input="test", web_search="auto")
        self.assertEqual(r1.web_search, "auto")

        r2 = ChatRequest(input="test", web_search="on")
        self.assertEqual(r2.web_search, "on")

        r3 = ChatRequest(input="test", web_search="off")
        self.assertEqual(r3.web_search, "off")

        r4 = ChatRequest(input="test", web_search=True)
        self.assertEqual(r4.web_search, "on")

    def test_forced_mode_with_web_off_still_asks_the_router_for_the_difficulty(self):
        """Con modalità e ricerca web scelte dall'utente il router gira comunque: decide la difficoltà; la modalità e la
        ricerca restano quelle dell'utente (REASONING_EFFORT_DESIGN, decisione 3)."""
        provider = MagicMock()
        provider.chat.return_value = {"content": json.dumps({"mode": "ask", "web_search_needed": True, "web_search_query": "fisica",
                                                             "difficulty": "hard"})}
        with patch("app.agent.mode_router.get_provider", return_value=provider):
            decision = route_turn("Spiegami la fisica quantistica", force_mode="chat", web_search_override="off", tag=PUBLIC_TAG)
        provider.chat.assert_called_once()
        self.assertEqual(decision.mode, "chat")
        self.assertFalse(decision.web_search_needed)
        self.assertEqual(decision.difficulty, "hard")

    def test_route_turn_passes_selected_model(self):
        """Verifica che route_turn invii il modello specificato alla chiamata LLM."""
        provider = MagicMock()
        provider.chat.return_value = {"content": json.dumps({"mode": "ask", "web_search_needed": True, "web_search_query": "test query"})}
        with patch("app.agent.mode_router.get_provider", return_value=provider):
            route_turn("Spiegami il rendering raster", model="Gemma-4-26B-Q3", tag=PUBLIC_TAG)
        provider.chat.assert_called_once()
        kwargs = provider.chat.call_args.kwargs
        self.assertEqual(kwargs["model"], "Gemma-4-26B-Q3")
        self.assertTrue(kwargs["json_mode"])
        self.assertIsNone(kwargs.get("reasoning"))  # il provider non ragiona senza un Reasoning esplicito

    def test_title_generation_uses_specified_model(self):
        """Verifica che generate_and_save_title passi il modello selezionato a provider.chat."""
        from app.memory.thread_store import generate_and_save_title
        mock_provider = MagicMock()
        mock_provider.chat.return_value = {"content": "Titolo Di Prova"}
        with patch("app.llm.providers.get_provider", return_value=mock_provider):
            res = generate_and_save_title("thread_test_model", "Come installare Docker su Debian?", model="Gemma-4-26B-Q3")
            mock_provider.chat.assert_called_once()
            _, kwargs = mock_provider.chat.call_args
            self.assertEqual(kwargs.get("model"), "Gemma-4-26B-Q3")
            self.assertEqual(res, "Titolo Di Prova")


if __name__ == "__main__":
    unittest.main()


def test_router_reads_fields_from_truncated_json():
    """Con max_tokens esaurito il JSON resta aperto: mode e web_search_needed vanno comunque letti dalle chiavi."""
    truncated = '{"mode":"act","web_search_needed":false,"web_search_query":null,"reasoning":"The user asks to create an event, this is a local calendar'
    provider = MagicMock()
    provider.chat.return_value = {"content": truncated}
    with patch("app.agent.mode_router.get_provider", return_value=provider):
        decision = route_turn("Crea un evento domani alle 10 per il dentista", tag=PUBLIC_TAG)
    assert decision.mode == "act"
    assert decision.web_search_needed is False


def test_the_router_reads_what_a_tool_knows_to_the_end(monkeypatch):
    """Tagliata a 80 caratteri, «allerte, terremoti, qualità dell'aria» si perdeva e il router cercava sul web."""
    from app.registry import manager

    knows = "Weather, civil protection alerts, earthquakes and air quality at a place, without a trip: hour by hour, with pollen."
    fake = type("M", (), {"get_tools_for_mode": lambda self, registries: [{"name": "mappe__world_query", "description": knows + "\nAltro"},
                                                                          {"name": "x__lungo", "description": "parola " * 200}]})()
    monkeypatch.setattr(manager, "get_registry_manager", lambda: fake)
    lines = get_dynamic_capabilities_summary(force_refresh=True).splitlines()
    assert f"   - mappe__world_query: {knows}" in lines and len(lines[-1]) < 250
    monkeypatch.undo()
    get_dynamic_capabilities_summary(force_refresh=True)
