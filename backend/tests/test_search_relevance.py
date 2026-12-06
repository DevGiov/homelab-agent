"""Pertinenza dei risultati decisa dal modello (W10, C-2) e motori fuori uso (W10, punti 2-3). Modello finto, nessuna rete."""

import logging
import re
import time
import unittest
from unittest.mock import patch

from app.registry import search_relevance
from app.registry.search_providers import ProviderResults, parse_unresponsive_engines, search_searxng_api
from app.registry.search_relevance import RelevanceJudge, RelevantResults
from app.registry.web_search import WebSearchRegistry
from app.registry.web_search_service import SearchOutcome, execute_search, search_with_fallback
from app.security.flows import Label

UNRESPONSIVE = [["brave", "too many requests"], ["duckduckgo", "CAPTCHA"], ["startpage", "Suspended: CAPTCHA"]]


def _page(title: str, url: str, snippet: str = "") -> dict:
    return {"title": title, "url": url, "snippet": snippet}


class FakeModel:
    """Tiene i risultati il cui titolo contiene «Useful»; registra i prompt e i tag."""

    def __init__(self, behaviour=None):
        self.prompts = []
        self.tags = []
        self.behaviour = behaviour

    def __call__(self, prompt, system_prompt, schema_cls, **kwargs):
        self.prompts.append(prompt)
        self.tags.append(kwargs.get("tag"))
        if self.behaviour:
            return self.behaviour(prompt)
        numbers = [int(n) for n, title in re.findall(r"^\[(\d+)\] (.*)$", prompt, re.M) if "Useful" in title]
        return schema_cls(relevant=numbers)


def _patched(model):
    return (patch("app.registry.search_relevance.relevance_provider", return_value="local-fake"),
            patch("app.agent.llm_calls.call_llm_structured", model))


class TestJudge(unittest.TestCase):
    def run_judge(self, model, query, results, **kw):
        p1, p2 = _patched(model)
        with p1, p2:
            return RelevanceJudge(**kw).judge(query, results)

    def test_model_decides_not_the_shared_word(self):
        results = [
            _page("Amazon.it: home page", "https://shop.example/", "Amazon Prime e offerte"),
            _page("Useful SageMaker AI guide", "https://docs.example/sm", "Amazon SageMaker AI"),
        ]
        model = FakeModel()
        verdict = self.run_judge(model, "Amazon SageMaker AI", results)
        self.assertTrue(verdict.by_model)
        self.assertEqual([r["url"] for r in verdict.kept], ["https://docs.example/sm"])
        self.assertEqual(verdict.discarded, 1)
        # il filtro a parole terrebbe entrambe: la scelta è del modello
        from app.registry.search_ranking import filter_irrelevant_results
        self.assertEqual(len(filter_irrelevant_results("Amazon SageMaker AI", results)), 2)

    def test_prompt_is_numbered_truncated_and_capped_and_goes_to_a_private_model(self):
        results = [_page(f"Useful {i}", f"https://e.example/{i}", "s" * 1000) for i in range(30)]
        model = FakeModel()
        verdict = self.run_judge(model, "q", results)
        self.assertEqual(len(model.prompts), 1)
        prompt = model.prompts[0]
        self.assertIn("[20] Useful 19", prompt)
        self.assertNotIn("[21]", prompt)
        self.assertNotIn("s" * (search_relevance.MAX_SNIPPET_CHARS + 1), prompt)
        self.assertEqual(model.tags[0].label, Label.PRIVATE)
        self.assertEqual(len(verdict.kept), 20)

    def test_out_of_range_and_duplicate_indices_are_ignored(self):
        results = [_page("A", "https://e.example/a"), _page("B", "https://e.example/b")]
        model = FakeModel(lambda prompt: RelevantResults(relevant=[2, 2, 0, 9, -1]))
        verdict = self.run_judge(model, "q", results)
        self.assertEqual([r["title"] for r in verdict.kept], ["B"])

    def test_failure_falls_back_to_the_word_filter_and_does_not_retry(self):
        def boom(prompt):
            raise RuntimeError("server giù")

        results = [_page("Amazon home", "https://shop.example/", "Amazon"),
                   _page("Offtopic", "https://x.example/", "nulla")]
        model = FakeModel(boom)
        p1, p2 = _patched(model)
        with p1, p2:
            judge = RelevanceJudge()
            first = judge.judge("Amazon", results)
            second = judge.judge("Amazon", results)
        self.assertFalse(first.by_model)
        self.assertEqual([r["title"] for r in first.kept], ["Amazon home"])
        self.assertFalse(second.by_model)
        self.assertEqual(len(model.prompts), 1)  # il giudice rotto non viene richiamato

    def test_invalid_answer_and_no_provider_fall_back(self):
        results = [_page("Amazon home", "https://shop.example/", "Amazon")]
        verdict = self.run_judge(FakeModel(lambda prompt: None), "Amazon", results)
        self.assertFalse(verdict.by_model)
        self.assertEqual(len(verdict.kept), 1)
        with patch("app.registry.search_relevance.relevance_provider", return_value=None):
            self.assertFalse(RelevanceJudge().judge("Amazon", results).by_model)

    def test_timeout_falls_back(self):
        def slow(prompt):
            time.sleep(1.0)
            return RelevantResults(relevant=[])

        results = [_page("Amazon home", "https://shop.example/", "Amazon")]
        verdict = self.run_judge(FakeModel(slow), "Amazon", results, timeout=0.1)
        self.assertFalse(verdict.by_model)
        self.assertEqual(len(verdict.kept), 1)


class TestChain(unittest.TestCase):
    @patch("app.registry.web_search_service.time.sleep")
    @patch("app.registry.web_search_service.search_duckduckgo_api", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_duckduckgo_html", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_ddgs_library")
    @patch("app.registry.web_search_service.search_searxng_api")
    def test_irrelevant_results_move_on_to_the_next_provider(self, searx, ddgs, _html, _api, _sleep):
        searx.return_value = ProviderResults([_page(f"Amazon home {i}", f"https://shop.example/{i}", "Amazon")
                                              for i in range(5)])
        ddgs.return_value = ProviderResults([_page(f"Useful guide {i}", f"https://docs.example/{i}") for i in range(2)])
        model = FakeModel()
        p1, p2 = _patched(model)
        with p1, p2:
            results, provider = search_with_fallback("Amazon Ergo open LLM")
        self.assertEqual(provider, "DuckDuckGo (DDGS)")
        self.assertTrue(all("docs.example" in r["url"] for r in results))
        self.assertTrue(ddgs.called)

    @patch("app.registry.web_search_service.fetch_webpage_content")
    @patch("app.registry.web_search_service.is_safe_url", return_value=True)
    @patch("app.registry.web_search_service.time.sleep")
    @patch("app.registry.web_search_service.search_duckduckgo_api", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_duckduckgo_html", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_ddgs_library")
    @patch("app.registry.web_search_service.search_searxng_api")
    def test_all_discarded_says_no_relevant_result_names_down_engines_and_fetches_nothing(
            self, searx, ddgs, _html, _api, _sleep, _safe, fetch):
        homes = [_page(f"Amazon home {i}", f"https://shop.example/{i}", "Amazon") for i in range(4)]
        searx.return_value = ProviderResults(homes, {"suspended", "captcha"}, [(n, r) for n, r in UNRESPONSIVE])
        ddgs.return_value = ProviderResults(homes[:2])
        model = FakeModel()
        p1, p2 = _patched(model)
        with p1, p2:
            res = execute_search("Amazon SageMaker AI")
        self.assertFalse(res["success"])
        self.assertTrue(res["no_relevant"])
        self.assertEqual(res["sources"], [])
        text = res["summary_text"]
        self.assertIn("Nessun risultato pertinente", text)
        self.assertIn("brave (too many requests)", text)
        self.assertIn("startpage (Suspended: CAPTCHA)", text)
        self.assertIn("termini più generali", text)
        self.assertNotIn("shop.example", text)
        fetch.assert_not_called()

    @patch("app.registry.web_search_service.fetch_webpage_content", return_value={"success": False})
    @patch("app.registry.web_search_service.is_safe_url", return_value=True)
    @patch("app.registry.web_search_service.time.sleep")
    @patch("app.registry.web_search_service.search_duckduckgo_api", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_duckduckgo_html", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_ddgs_library", return_value=ProviderResults())
    @patch("app.registry.web_search_service.search_searxng_api")
    def test_failing_model_keeps_the_word_filter(self, searx, _ddgs, _html, _api, _sleep, _safe, _fetch):
        searx.return_value = ProviderResults(
            [_page(f"Amazon SageMaker {i}", f"https://docs.example/{i}", "Amazon SageMaker AI") for i in range(4)])
        with patch("app.registry.search_relevance.relevance_provider", return_value=None):
            res = execute_search("Amazon SageMaker AI")
        self.assertTrue(res["success"])
        self.assertEqual(len(res["sources"]), 4)


class TestEngines(unittest.TestCase):
    def test_parse_unresponsive_engines(self):
        self.assertEqual(
            parse_unresponsive_engines(UNRESPONSIVE + [["x\ny", "a\nb", True], {"engine": "e", "error_type": "timeout"}, [], 5]),
            (("brave", "too many requests"), ("duckduckgo", "CAPTCHA"), ("startpage", "Suspended: CAPTCHA"),
             ("x y", "a b"), ("e", "timeout")),
        )
        self.assertEqual(parse_unresponsive_engines(None), ())

    def test_searxng_reports_engines_logs_them_and_drops_results_of_down_engines(self):
        class Response:
            status_code = 200

            def json(self):
                return {
                    "results": [
                        {"title": "Real", "url": "https://docs.example/a", "content": "c", "engine": "bing"},
                        {"title": "Ghost", "url": "https://docs.example/b", "content": "c", "engine": "brave"},
                    ],
                    "unresponsive_engines": UNRESPONSIVE,
                }

        with patch("app.registry.search_providers.get_searxng_url", return_value="http://search.example"), \
                patch("app.registry.search_providers.requests.get", return_value=Response()), \
                self.assertLogs("app.registry.search_providers", level=logging.WARNING) as logs:
            found = search_searxng_api("q")
        self.assertEqual([r["title"] for r in found], ["Real"])
        self.assertEqual(found.engines[0], ("brave", "too many requests"))
        self.assertIn("brave (too many requests)", "\n".join(logs.output))

    @patch("app.registry.web_search_service.fetch_webpage_content", return_value={"success": False})
    @patch("app.registry.web_search_service.is_safe_url", return_value=True)
    @patch("app.registry.web_search_service.search_with_fallback")
    def test_tool_result_lists_engines_with_reason(self, fallback, _safe, _fetch):
        fallback.return_value = SearchOutcome(
            [_page("Useful", "https://docs.example/a", "x")], "SearXNG (en)", {"suspended"}, UNRESPONSIVE)
        res = execute_search("Useful")
        self.assertIn("Motori fuori uso: brave (too many requests), duckduckgo (CAPTCHA)", res["summary_text"])
        self.assertEqual(res["unresponsive_engines"][0], ["brave", "too many requests"])
        out = WebSearchRegistry().execute_tool("web_search", {"query": "Useful"})
        self.assertIn("startpage (Suspended: CAPTCHA)", out["result"])

    @patch("app.registry.web_search_service.search_with_fallback")
    def test_zero_results_tells_the_model_to_retry_broader_once(self, fallback):
        fallback.return_value = SearchOutcome([], "SearXNG (en)")
        res = execute_search("amplificatore 1000W rms 1ohm 2 canali bridgabile")
        self.assertIn("Nessun risultato trovato", res["summary_text"])
        self.assertIn("termini più generali", res["summary_text"])

    def test_tool_description_carries_the_retry_guidance(self):
        tool = next(t for t in WebSearchRegistry().get_tools() if t["name"] == "web_search")
        self.assertIn("termini più generali", tool["description"])


if __name__ == "__main__":
    unittest.main()
