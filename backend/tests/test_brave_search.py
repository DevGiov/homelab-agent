"""W11: Brave Search API, budget e limite di velocità, sezione `search` delle impostazioni, cache delle chiamate,
motori SearXNG sospesi. Nessuna rete: `requests.get` è finto e il modello della pertinenza è un FakeModel."""
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.main import api
from app.core import runtime_settings
from app.core.config import settings
from app.registry import search_cache, search_config, search_providers, search_quota
from app.registry.search_providers import (
    BRAVE_URL,
    FAILURE_BUDGET,
    FAILURE_ENGINE,
    FAILURE_KEY,
    FAILURE_QUOTA,
    FAILURE_SUSPENDED,
    ProviderResults,
    search_brave_api,
    search_searxng_api,
)
from app.registry.web_search_service import (
    degradation_notice,
    execute_search,
    search_with_fallback,
)

KEY = "chiave-api-di-test"
BRAVE_KEY = "BSA-chiave-inventata-solo-per-i-test"
ENV_BRAVE_KEY = "BSA-chiave-dal-file-env-di-prova"


# --- Finti -----------------------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload


def brave_payload(n=3, prefix="Useful"):
    return {"web": {"results": [
        {"title": f"{prefix} <strong>page</strong> {i}", "url": f"https://docs.example/{prefix}/{i}",
         "description": f"About <strong>nimbus</strong> &amp; halo {i}", "age": f"{i} days ago",
         "page_age": "2026-12-01T00:00:00"} for i in range(n)]}}


class FakeHttp:
    """`requests.get` dei provider: risposte in coda per URL (l'ultima si ripete), ogni chiamata registrata."""

    def __init__(self):
        self.calls = []
        self.brave = [FakeResponse(200, brave_payload())]
        self.searx = [FakeResponse(200, {"results": []})]
        self.error = None

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        if self.error:
            raise self.error
        queue = self.brave if url == BRAVE_URL else self.searx
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def to(self, url):
        return [c for c in self.calls if c["url"] == url]

    @property
    def brave_calls(self):
        return self.to(BRAVE_URL)

    @property
    def searx_calls(self):
        return [c for c in self.calls if c["url"] != BRAVE_URL]


class FakeModel:
    """Tiene i risultati il cui titolo contiene «Useful»."""

    def __call__(self, prompt, system_prompt, schema_cls, **kwargs):
        from app.registry.search_relevance import RelevantResults  # noqa: F401
        numbers = [int(n) for n, title in re.findall(r"^\[(\d+)\] (.*)$", prompt, re.M) if "Useful" in title]
        return schema_cls(relevant=numbers)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """Nessun valore della sezione `search`, nessun consumo, nessuna chiave nel `.env`, un limitatore senza attese."""
    runtime_settings.init_db()
    search_quota.init_db()

    def wipe():
        with sqlite3.connect(settings.mcp_db_path) as conn:
            conn.execute("DELETE FROM runtime_settings WHERE section = 'search'")
            conn.execute("DELETE FROM search_usage")

    wipe()
    monkeypatch.setattr(settings, "brave_search_api_key", "")
    monkeypatch.setattr(settings, "searxng_url", "http://searx.test:8080")
    monkeypatch.setattr(settings, "searxng_engines", "alfa,beta,gamma")
    monkeypatch.setattr(search_quota.limiter, "_sleep", lambda s: None)
    monkeypatch.setattr(search_quota.limiter, "_next", 0.0)
    yield
    wipe()


@pytest.fixture
def http(monkeypatch):
    fake = FakeHttp()
    monkeypatch.setattr(search_providers.requests, "get", fake.get)
    return fake


@pytest.fixture
def brave_on(monkeypatch):
    """Brave acceso, con la chiave del `.env`."""
    monkeypatch.setattr(settings, "brave_search_api_key", ENV_BRAVE_KEY)
    return ENV_BRAVE_KEY


def page(title, url, snippet=""):
    return {"title": title, "url": url, "snippet": snippet}


# --- Il provider -----------------------------------------------------------------------------------

def test_brave_maps_results_and_sends_the_documented_request(http, brave_on):
    found = search_brave_api("nimbus halo", count=4, time_filter="week", language="it")
    assert [r["url"] for r in found] == [f"https://docs.example/Useful/{i}" for i in range(3)]
    assert found[0] == {"title": "Useful page 0", "url": "https://docs.example/Useful/0",
                        "snippet": "About nimbus & halo 0", "age": "0 days ago"}
    assert not found.failures and not found.engines
    (call,) = http.brave_calls
    assert call["headers"]["X-Subscription-Token"] == ENV_BRAVE_KEY
    assert call["params"] == {"q": "nimbus halo", "count": 8, "search_lang": "it", "country": "IT", "freshness": "pw"}


@pytest.mark.parametrize("window,code", [("day", "pd"), ("week", "pw"), ("month", "pm"), ("year", "py")])
def test_brave_time_filter_maps_to_freshness(http, brave_on, window, code):
    search_brave_api("q", time_filter=window)
    assert http.brave_calls[0]["params"]["freshness"] == code
    assert "search_lang" not in http.brave_calls[0]["params"]


def test_brave_count_is_capped_and_age_falls_back_to_page_age(http, brave_on):
    http.brave = [FakeResponse(200, {"web": {"results": [
        {"title": "A", "url": "https://x.example/a", "description": "d", "page_age": "2026-11-01T00:00:00"},
        {"title": "", "url": "https://x.example/b"}, {"title": "no url", "url": ""}]}})]
    found = search_brave_api("q", count=50)
    assert http.brave_calls[0]["params"]["count"] == 20
    assert [(r["url"], r["age"]) for r in found] == [("https://x.example/a", "2026-11-01T00:00:00")]


def test_brave_does_nothing_when_off_or_without_a_key(http, monkeypatch):
    assert search_brave_api("q") == [] and not http.calls  # senza chiave
    monkeypatch.setattr(settings, "brave_search_api_key", ENV_BRAVE_KEY)
    runtime_settings.update("search", {"fields": {"enabled": False}})
    found = search_brave_api("q")
    assert found == [] and not found.failures and not http.calls
    assert search_quota.requests_this_month("brave") == 0


@pytest.mark.parametrize("status,mode,reason", [
    (401, FAILURE_KEY, "chiave rifiutata (HTTP 401)"),
    (403, FAILURE_KEY, "chiave rifiutata (HTTP 403)"),
    (429, FAILURE_QUOTA, "limite di richieste o quota raggiunti (HTTP 429)"),
    (500, FAILURE_ENGINE, "errore HTTP 500"),
])
def test_brave_http_failures_name_the_reason(http, brave_on, caplog, status, mode, reason):
    http.brave = [FakeResponse(status)]
    found = search_brave_api("q")
    assert found == [] and found.failures == {mode} and found.engines == (("Brave", reason),)
    assert ENV_BRAVE_KEY not in caplog.text and ENV_BRAVE_KEY not in json.dumps(found.engines)


def test_brave_network_error_and_bad_json_are_engine_failures(http, brave_on):
    http.error = ConnectionError(f"boom {ENV_BRAVE_KEY}")
    found = search_brave_api("q")
    assert found.failures == {FAILURE_ENGINE} and ENV_BRAVE_KEY not in json.dumps(found.engines)
    http.error = None
    http.brave = [FakeResponse(200, [1, 2])]  # non è un oggetto
    assert search_brave_api("q2").failures == {FAILURE_ENGINE}


# --- Budget e contatore ----------------------------------------------------------------------------

def test_each_http_call_is_counted_and_the_budget_stops_the_next_one(http, brave_on):
    runtime_settings.update("search", {"fields": {"monthly_budget_usd": 0.01, "price_per_1000_usd": 5}})
    assert [bool(search_brave_api(f"q{i}")) for i in range(2)] == [True, True]
    assert search_quota.requests_this_month("brave") == 2
    blocked = search_brave_api("q3")
    assert blocked == [] and blocked.failures == {FAILURE_BUDGET}
    assert blocked.engines == (("Brave", "budget mensile esaurito"),)
    assert len(http.brave_calls) == 2 and search_quota.requests_this_month("brave") == 2  # nessuna chiamata, nessun conteggio


def test_a_failed_call_still_counts(http, brave_on):
    http.brave = [FakeResponse(429)]
    search_brave_api("q")
    assert search_quota.requests_this_month("brave") == 1


def test_budget_edges_use_the_price_per_thousand():
    assert search_quota.within_budget(1000, 5, 5) and not search_quota.within_budget(1001, 5, 5)
    assert not search_quota.within_budget(1, 5, 0) and search_quota.within_budget(10 ** 6, 0, 0)
    assert search_quota.spend_usd(1234, 5) == 6.17


def test_the_counter_restarts_on_the_first_of_the_month_utc():
    last = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    first = datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert search_quota.month_key(last) == "2026-12" and search_quota.month_key(first) == "2027-01"
    assert [search_quota.reserve("brave", 5, 5, now=last) for _ in range(3)] == [1, 2, 3]
    assert search_quota.requests_this_month("brave", now=first) == 0
    assert search_quota.reserve("brave", 5, 5, now=first) == 1
    assert search_quota.requests_this_month("brave", now=last) == 3
    # Un'ora UTC: l'ultimo secondo di dicembre a Roma è già gennaio in UTC+1, ma conta il mese UTC
    assert search_quota.month_key(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)) == "2026-12"


def test_reserve_is_atomic_across_threads():
    results = []

    def go():
        results.append(search_quota.reserve("brave", 5, 0.05))  # 10 richieste al massimo

    threads = [threading.Thread(target=go) for _ in range(25)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r for r in results if r) == list(range(1, 11)) and results.count(None) == 15
    assert search_quota.requests_this_month("brave") == 10


# --- Limite di velocità ----------------------------------------------------------------------------

def test_rate_limiter_spaces_calls_by_the_interval():
    now = [100.0]
    slept = []
    limiter = search_quota.RateLimiter(clock=lambda: now[0], sleep=slept.append)
    assert [limiter.wait(2) for _ in range(3)] == [0.0, 0.5, 1.0]
    assert slept == [0.5, 1.0]
    now[0] = 110.0  # dopo una pausa lunga non si accumula credito
    assert limiter.wait(2) == 0.0 and limiter.wait(2) == 0.5


def test_rate_limiter_gives_distinct_slots_to_concurrent_threads():
    now = [0.0]
    slept = []
    lock = threading.Lock()
    limiter = search_quota.RateLimiter(clock=lambda: now[0], sleep=lambda s: (lock.acquire(), slept.append(s), lock.release()))
    threads = [threading.Thread(target=limiter.wait, args=(1,)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(slept) == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_brave_calls_wait_for_their_turn(http, brave_on, monkeypatch):
    waits = []
    monkeypatch.setattr(search_quota.limiter, "_sleep", waits.append)
    runtime_settings.update("search", {"fields": {"max_requests_per_second": 4}})
    for i in range(3):
        search_brave_api(f"q{i}")
    assert len(waits) == 2 and 0.1 < waits[0] <= 0.25 and 0.3 < waits[1] <= 0.5  # a 4/s: uno slot ogni 0,25 s


# --- La catena -------------------------------------------------------------------------------------

@pytest.fixture
def chain(http):
    """search_with_fallback con i provider diversi da Brave e SearXNG finti (sono vuoti) e il modello della pertinenza finto."""
    with patch("app.registry.web_search_service.time.sleep"), \
            patch("app.registry.web_search_service.search_duckduckgo_api", return_value=ProviderResults()), \
            patch("app.registry.web_search_service.search_duckduckgo_html", return_value=ProviderResults()), \
            patch("app.registry.web_search_service.search_ddgs_library", return_value=ProviderResults()) as ddgs, \
            patch("app.registry.search_relevance.relevance_provider", return_value="local-fake"), \
            patch("app.agent.llm_calls.call_llm_structured", FakeModel()):
        yield ddgs


def searx_payload(n, prefix="Useful"):
    return {"results": [{"title": f"{prefix} searx {i}", "url": f"https://searx.example/{prefix}/{i}", "content": "c",
                         "engine": "alfa"} for i in range(n)]}


def test_brave_goes_first_and_stops_the_chain_when_it_is_enough(http, chain, brave_on):
    found, provider = search_with_fallback("nimbus halo")
    assert provider == "Brave" and len(found) == 3
    assert not http.searx_calls and not chain.called


def test_with_brave_off_the_chain_is_the_old_one(http, chain):
    http.searx = [FakeResponse(200, searx_payload(4))]
    found, provider = search_with_fallback("nimbus halo")
    assert provider == "SearXNG (en)" and len(found) == 4
    assert not http.brave_calls
    runtime_settings.update("search", {"fields": {"enabled": False}})  # anche con la chiave, spento
    settings.brave_search_api_key = ENV_BRAVE_KEY
    try:
        search_cache.clear()
        search_with_fallback("nimbus halo")
    finally:
        settings.brave_search_api_key = ""
    assert not http.brave_calls


def test_a_short_brave_answer_is_completed_by_searxng(http, chain, brave_on):
    http.brave = [FakeResponse(200, brave_payload(2))]
    http.searx = [FakeResponse(200, searx_payload(2))]
    found, provider = search_with_fallback("nimbus halo")
    assert provider == "Brave + SearXNG (en)"
    assert len(found) == 4 and len(http.brave_calls) == 1


@pytest.mark.parametrize("status,phrase", [(401, "chiave rifiutata"), (429, "limite di richieste o quota")])
def test_brave_failure_falls_through_and_the_reason_is_in_the_notice(http, chain, brave_on, status, phrase):
    http.brave = [FakeResponse(status)]
    http.searx = [FakeResponse(200, searx_payload(4))]
    outcome = search_with_fallback("nimbus halo")
    assert outcome[1] == "SearXNG (en)" and len(outcome[0]) == 4
    assert len(http.brave_calls) == 1  # un errore non si ritenta
    assert ("Brave", next(r for n, r in outcome.engines if n == "Brave")) in outcome.engines
    notice = degradation_notice(set(outcome.failures), "nimbus halo", empty=False, engines=outcome.engines)
    assert "Brave (" in notice and phrase in notice


def test_budget_skip_is_visible_in_the_search_result(http, chain, brave_on):
    runtime_settings.update("search", {"fields": {"monthly_budget_usd": 0}})
    http.searx = [FakeResponse(200, searx_payload(4))]
    with patch("app.registry.web_search_service.is_safe_url", return_value=True), \
            patch("app.registry.web_search_service.fetch_webpage_content", return_value={"success": False}):
        result = execute_search("nimbus halo")
    assert result["success"] and result["degraded"] and not http.brave_calls
    assert "budget mensile esaurito" in result["summary_text"]
    assert ["Brave", "budget mensile esaurito"] in result["unresponsive_engines"]


def test_brave_retries_once_only_when_nothing_relevant_came_back(http, chain, brave_on):
    http.brave = [FakeResponse(200, brave_payload(3, prefix="Other")), FakeResponse(200, brave_payload(3))]
    found, provider = search_with_fallback('"nimbus halo"')
    assert provider == "Brave" and len(found) == 3
    assert [c["params"]["q"] for c in http.brave_calls] == ['"nimbus halo"', "nimbus halo"]  # la seconda senza virgolette
    # Nemmeno la seconda: la catena prosegue, e Brave non viene chiamata altre volte
    http.calls.clear()
    search_cache.clear()
    http.brave = [FakeResponse(200, brave_payload(3, prefix="Other"))]
    http.searx = [FakeResponse(200, searx_payload(4))]
    found, provider = search_with_fallback("nimbus halo")
    assert provider == "SearXNG (en)"
    assert [c["params"]["search_lang"] for c in http.brave_calls] == ["en", "it"]  # senza virgolette: la lingua di ripiego


def test_brave_makes_one_call_when_the_first_answer_is_relevant(http, chain, brave_on):
    search_with_fallback('"nimbus halo"')
    assert len(http.brave_calls) == 1


def test_brave_results_go_through_the_relevance_filter(http, chain, brave_on):
    results = [{"title": "Amazon home", "url": "https://shop.example/", "description": "x"},
               *brave_payload(3)["web"]["results"]]
    http.brave = [FakeResponse(200, {"web": {"results": results}})]
    found, _ = search_with_fallback("nimbus halo")
    assert all("Useful" in r["title"] for r in found) and len(found) == 3


# --- Correzioni a SearXNG --------------------------------------------------------------------------

def test_searxng_does_not_send_categories_with_engines(http):
    search_searxng_api("nimbus", language="en")
    params = http.searx_calls[0]["params"]
    assert "categories" not in params and params["engines"] == "alfa,beta,gamma"


def test_suspended_engines_are_left_out_for_the_window(http, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(search_providers, "_monotonic", lambda: clock[0])
    http.searx = [FakeResponse(200, {"results": [], "unresponsive_engines": [
        ["alfa", "Suspended: access denied"], ["beta", "timeout"]]}),
        FakeResponse(200, {"results": [], "unresponsive_engines": [["beta", "timeout"]]})]
    first = search_searxng_api("q1")
    assert http.searx_calls[0]["params"]["engines"] == "alfa,beta,gamma"
    assert dict(first.engines)["alfa"] == "Suspended: access denied"
    clock[0] += 599
    second = search_searxng_api("q2")
    assert http.searx_calls[1]["params"]["engines"] == "beta,gamma"  # beta era solo in errore: resta
    assert dict(second.engines)["alfa"].startswith("sospeso, escluso ancora") and FAILURE_SUSPENDED in second.failures
    clock[0] += 2
    search_searxng_api("q3")
    assert http.searx_calls[2]["params"]["engines"] == "alfa,beta,gamma"


def test_searxng_is_skipped_when_every_engine_is_suspended(http, monkeypatch):
    http.searx = [FakeResponse(200, {"results": [], "unresponsive_engines": [
        [name, "Suspended: too many requests"] for name in ("alfa", "beta", "gamma")]})]
    search_searxng_api("q1")
    skipped = search_searxng_api("q2")
    assert len(http.searx_calls) == 1  # la seconda non ha fatto la richiesta
    assert skipped == [] and skipped.failures == {FAILURE_SUSPENDED}
    assert [n for n, _ in skipped.engines] == ["alfa", "beta", "gamma"]


# --- La cache --------------------------------------------------------------------------------------

def test_identical_calls_hit_upstream_once(http, brave_on):
    def call(**kw):
        return search_cache.cached_call("brave", "Nimbus  Halo", kw.get("lang", "en"), kw.get("tf"), 8,
                                        lambda: search_brave_api("nimbus halo", language=kw.get("lang", "en")))

    first, second = call(), call()
    assert len(http.brave_calls) == 1 and search_quota.requests_this_month("brave") == 1
    assert first == second and first is not second
    second[0]["title"] = "changed"  # chi riceve una copia non rovina la cache
    assert call()[0]["title"] == "Useful page 0"
    call(lang="it")
    call(tf="day")
    assert len(http.brave_calls) == 3


def test_cache_expires_and_never_keeps_failures(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(search_cache, "_clock", lambda: clock[0])
    calls = []

    def make(result):
        def call():
            calls.append(1)
            return result
        return call

    good = ProviderResults([page("a", "https://x.example/a")])
    search_cache.cached_call("p", "q", "en", None, 8, make(good))
    search_cache.cached_call("p", "q", "en", None, 8, make(good))
    assert len(calls) == 1
    clock[0] = search_cache.TTL_SECONDS + 1
    search_cache.cached_call("p", "q", "en", None, 8, make(good))
    assert len(calls) == 2
    bad = ProviderResults([], {FAILURE_ENGINE}, (("p", "boom"),))
    for _ in range(2):
        search_cache.cached_call("p", "other", "en", None, 8, make(bad))
    assert len(calls) == 4


def test_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(search_cache, "MAX_ENTRIES", 3)
    for i in range(5):
        search_cache.cached_call("p", f"q{i}", "en", None, 8, lambda: ProviderResults())
    assert search_cache.size() == 3
    calls = []
    search_cache.cached_call("p", "q4", "en", None, 8, lambda: calls.append(1) or ProviderResults())
    search_cache.cached_call("p", "q0", "en", None, 8, lambda: calls.append(1) or ProviderResults())
    assert len(calls) == 1  # q4 è ancora lì, q0 è uscita


def test_the_chain_does_not_repeat_a_provider_call_within_the_cache_window(http, chain, brave_on):
    search_with_fallback("nimbus halo")
    search_with_fallback("nimbus halo")
    assert len(http.brave_calls) == 1 and search_quota.requests_this_month("brave") == 1


# --- La sezione `search` ---------------------------------------------------------------------------

@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    return TestClient(api, headers={"X-API-Key": KEY})


def db_dump():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        return json.dumps(conn.execute("SELECT * FROM runtime_settings WHERE section = 'search'").fetchall())


def test_get_gives_defaults_usage_and_never_the_key(keyed):
    view = keyed.get("/v1/settings/search").json()
    assert view["enabled"] == {"value": False, "source": "default"}
    assert (view["monthly_budget_usd"]["value"], view["price_per_1000_usd"]["value"],
            view["max_requests_per_second"]["value"]) == (5, 5, 1)
    assert view["secrets"] == {"brave_api_key": {"set": False, "source": None}}
    assert view["status"]["usage"] == {"month": search_quota.month_key(), "requests": 0, "spend_usd": 0.0,
                                       "budget_usd": 5.0, "exhausted": False}
    assert view["can_store_secrets"] is True


def test_saving_the_key_turns_brave_on_and_it_is_write_only(keyed, caplog):
    res = keyed.patch("/v1/settings/search", json={"secrets": {"brave_api_key": BRAVE_KEY}})
    assert res.status_code == 200
    view = res.json()
    assert view["secrets"]["brave_api_key"] == {"set": True, "source": "ui"}
    assert view["enabled"] == {"value": True, "source": "default"}  # c'è una chiave: acceso finché non lo si spegne
    assert BRAVE_KEY not in res.text and BRAVE_KEY not in keyed.get("/v1/settings/search").text
    assert BRAVE_KEY not in db_dump() and "__secrets__" in db_dump()
    assert search_config.brave_config().api_key == BRAVE_KEY and search_config.is_ready()
    off = keyed.patch("/v1/settings/search", json={"fields": {"enabled": False}}).json()
    assert off["enabled"] == {"value": False, "source": "ui"} and not search_config.is_ready()
    cleared = keyed.patch("/v1/settings/search", json={"secrets": {"brave_api_key": None}}).json()
    assert cleared["secrets"]["brave_api_key"] == {"set": False, "source": None}
    assert "__secrets__" not in db_dump() and BRAVE_KEY not in caplog.text


def test_the_key_can_come_from_the_env(keyed, monkeypatch):
    monkeypatch.setattr(settings, "brave_search_api_key", ENV_BRAVE_KEY)
    view = keyed.get("/v1/settings/search").json()
    assert view["secrets"]["brave_api_key"] == {"set": True, "source": "env"}
    assert view["enabled"]["value"] is True and search_config.is_ready()
    assert ENV_BRAVE_KEY not in json.dumps(view)


def test_fields_save_validate_and_reset(keyed):
    ok = keyed.patch("/v1/settings/search", json={"fields": {
        "monthly_budget_usd": 12.5, "price_per_1000_usd": 3, "max_requests_per_second": 0.5}}).json()
    assert ok["monthly_budget_usd"] == {"value": 12.5, "source": "ui"}
    assert search_config.brave_config().max_requests_per_second == 0.5
    for bad in ({"monthly_budget_usd": -1}, {"monthly_budget_usd": "5"}, {"price_per_1000_usd": True},
                {"max_requests_per_second": 0}, {"max_requests_per_second": 1000}, {"enabled": "sì"}):
        res = keyed.patch("/v1/settings/search", json={"fields": bad})
        assert res.status_code == 422, bad
    for bad_key in ("corta", "con spazio dentro la chiave", "x" * 300, "chiave\nbrutta12345"):
        res = keyed.patch("/v1/settings/search", json={"secrets": {"brave_api_key": bad_key}})
        assert res.status_code == 422 and bad_key not in res.text
    reset = keyed.post("/v1/settings/search/reset").json()
    assert reset["monthly_budget_usd"] == {"value": 5, "source": "default"}


def test_saving_the_key_without_api_secret_key_is_409(monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", "")
    res = TestClient(api).patch("/v1/settings/search", json={"secrets": {"brave_api_key": BRAVE_KEY}})
    assert res.status_code == 409 and res.json()["detail"]["code"] == "no_secret_key"
    assert BRAVE_KEY not in res.text and db_dump() == "[]"


def test_status_reports_the_month_usage(keyed, http, brave_on):
    keyed.patch("/v1/settings/search", json={"fields": {"monthly_budget_usd": 0.01}})
    search_brave_api("q1")
    search_brave_api("q2")
    usage = keyed.get("/v1/settings/search").json()["status"]["usage"]
    assert usage["requests"] == 2 and usage["spend_usd"] == 0.01 and usage["budget_usd"] == 0.01
    assert usage["exhausted"] is True


def test_the_section_requires_the_api_key(monkeypatch):
    monkeypatch.setattr(settings, "api_secret_key", KEY)
    assert TestClient(api).get("/v1/settings/search").status_code == 401


def test_the_agent_cannot_reach_the_search_settings():
    # Come per le altre sezioni: il codice dell'agente legge e basta; update e reset sono delle API dell'utente
    import inspect

    from app.registry import web_search_service
    source = inspect.getsource(web_search_service) + inspect.getsource(search_providers)
    assert "runtime_settings.update" not in source and "runtime_settings.reset" not in source
