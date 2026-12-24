"""Impostazioni modificabili dalla Web UI, fase R2 (docs/settings/RUNTIME_SETTINGS_DESIGN.md, 11): SearXNG nella
sezione `search`, le sezioni `agent` e `system`.

Intervalli, `.env` non valido, conferme, lettura al momento dell'uso con ripiego sui predefiniti, riavvio di campionatore e
scheduler. Nessuna rete: le prove di raggiungibilità e le chiamate ai server sono finte."""
import asyncio
import sqlite3
import threading
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app import startup
from app.agent import limits_config
from app.agent.agent_loop import AgentLoop, run_agent_loop
from app.agent.tool_schemas import ToolSelection
from app.api.main import api
from app.automations import scheduler as scheduler_module
from app.automations.db import definitions as definitions_db
from app.automations.db import schema as automations_schema
from app.channels import hub as hub_module
from app.channels import telegram
from app.channels.hub import ChannelHub
from app.core import runtime_settings as rs
from app.core.config import Settings, settings
from app.llm import model_availability, reasoning
from app.observability import health, system_config
from app.registry import search_cache, search_config, search_providers, web_search_service
from app.security.flows import PUBLIC_TAG

SEARX = "http://searx.example.test"
OTHER = "http://altro.example.test:8080"
ATTRS = ("searxng_url", "searxng_engines", "search_primary_lang", "search_fallback_lang", "agent_observation_limit",
         "truncation_limit", "agent_interleaved_thinking", "watchdog_url", "metrics_sample_interval_s",
         "metrics_retention_days", "enable_automation_scheduler")
SECTIONS = ("search", "agent", "system")


def _wipe():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        conn.execute("DELETE FROM runtime_settings WHERE section IN (?, ?, ?)", SECTIONS)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """Un `.env` che non dichiara nulla di queste sezioni, la prova di raggiungibilità finta (`probes`, `down`)."""
    rs.init_db()
    _wipe()
    saved_set = settings.__pydantic_fields_set__
    object.__setattr__(settings, "__pydantic_fields_set__", set(saved_set) - set(ATTRS))
    for attr in ATTRS:
        monkeypatch.setattr(settings, attr, Settings.model_fields[attr].default)
        settings.__pydantic_fields_set__.discard(attr)
    monkeypatch.setattr(reasoning, "forced_interleaved", None)
    probes, down = [], set()

    def probe(target, timeout=health.PROBE_TIMEOUT_SECONDS):
        probes.append(target)
        return {"service": target.service, "ok": target.url not in down, "latency_ms": 1, "error": None}

    monkeypatch.setattr(health, "probe", probe)
    model_availability.clear_cache()

    class Env:
        def set(self, attr, value):
            monkeypatch.setattr(settings, attr, value)
            settings.__pydantic_fields_set__.add(attr)

    e = Env()
    e.probes, e.down = probes, down
    yield e
    _wipe()
    model_availability.clear_cache()
    object.__setattr__(settings, "__pydantic_fields_set__", saved_set)


@pytest.fixture
def client():
    return TestClient(api)


def _get(client, section):
    res = client.get(f"/v1/settings/{section}")
    assert res.status_code == 200, res.text
    return res.json()


def _patch(client, section, fields, confirm=None):
    body = {"fields": fields, **({} if confirm is None else {"confirm": confirm})}
    return client.patch(f"/v1/settings/{section}", json=body)


def _ui(section, **fields):
    """Un valore salvato dalla UI, già confermato."""
    rs.update(section, {"fields": fields, "confirm": True})


def _values(client, section, *keys):
    body = _get(client, section)
    return {k: (body[k]["value"], body[k]["source"]) for k in keys}


# --- Valori di base ---------------------------------------------------------------------------------

def test_the_shape_with_nothing_set(client):
    assert _values(client, "search", "searxng_url", "searxng_engines", "primary_lang", "fallback_lang") == {
        "searxng_url": ("", "default"), "searxng_engines": (["yandex", "duckduckgo", "bing"], "default"),
        "primary_lang": ("en", "default"), "fallback_lang": ("it", "default")}
    assert _values(client, "agent", "observation_limit", "truncation_limit", "interleaved_thinking", "watchdog_url") == {
        "observation_limit": (4000, "default"), "truncation_limit": (40000, "default"),
        "interleaved_thinking": ("auto", "default"), "watchdog_url": ("", "default")}
    assert _values(client, "system", "metrics_sample_interval_s", "metrics_retention_days", "automation_scheduler") == {
        "metrics_sample_interval_s": (60, "default"), "metrics_retention_days": (30, "default"),
        "automation_scheduler": (True, "default")}


def test_the_env_values_are_the_base(client, env):
    env.set("searxng_url", SEARX + "/")
    env.set("searxng_engines", " Alfa, beta ,, google news ")
    env.set("search_primary_lang", "it-IT")
    env.set("search_fallback_lang", "")
    env.set("agent_observation_limit", 500)
    env.set("truncation_limit", 5000)
    env.set("agent_interleaved_thinking", " ON ")
    env.set("watchdog_url", OTHER + "/")
    env.set("metrics_sample_interval_s", 0)
    env.set("metrics_retention_days", 365)
    env.set("enable_automation_scheduler", False)

    search = _get(client, "search")
    assert (search["searxng_url"], search["searxng_engines"]["value"]) == ({"value": SEARX, "source": "env"}, ["alfa", "beta", "google news"])
    assert search["primary_lang"]["value"] == "it-IT"
    assert rs.snapshot("search").value("fallback_lang") == ""
    assert rs.snapshot("search").env_errors == {}
    assert _values(client, "agent", "observation_limit", "truncation_limit", "interleaved_thinking", "watchdog_url") == {
        "observation_limit": (500, "env"), "truncation_limit": (5000, "env"), "interleaved_thinking": ("on", "env"),
        "watchdog_url": (OTHER, "env")}
    assert rs.effective("system") == {"metrics_sample_interval_s": 0, "metrics_retention_days": 365, "automation_scheduler": False}


@pytest.mark.parametrize("section, key, attr, bad, default", [
    ("search", "searxng_url", "searxng_url", "searx.example.test", ""),
    ("search", "searxng_engines", "searxng_engines", "alfa,b&d", ["yandex", "duckduckgo", "bing"]),
    ("search", "searxng_engines", "searxng_engines", ",".join(f"m{i}" for i in range(21)), ["yandex", "duckduckgo", "bing"]),
    ("search", "primary_lang", "search_primary_lang", "italiano", "en"),
    ("search", "primary_lang", "search_primary_lang", "", "en"),
    ("search", "fallback_lang", "search_fallback_lang", "IT", "it"),
    ("agent", "observation_limit", "agent_observation_limit", 499, 4000),
    ("agent", "truncation_limit", "truncation_limit", 400001, 40000),
    ("agent", "interleaved_thinking", "agent_interleaved_thinking", "forse", "auto"),
    ("agent", "watchdog_url", "watchdog_url", "ftp://x", ""),
    ("system", "metrics_sample_interval_s", "metrics_sample_interval_s", 9, 60),
    ("system", "metrics_retention_days", "metrics_retention_days", 0, 30),
])
def test_an_env_value_out_of_range_means_the_default_with_the_reason(env, section, key, attr, bad, default):
    env.set(attr, bad)
    resolved = rs.snapshot(section)
    assert resolved.value(key) == default
    assert key in resolved.env_errors


def test_env_limits_that_do_not_fit_together(client, env):
    env.set("agent_observation_limit", 50000)
    env.set("truncation_limit", 6000)
    resolved = rs.snapshot("agent")
    assert (resolved.value("observation_limit"), resolved.value("truncation_limit")) == (50000, 50000)
    assert "truncation_limit" in resolved.env_errors
    # Un altro campo si salva lo stesso; toccare la coppia lasciandola in conflitto no
    assert _patch(client, "agent", {"interleaved_thinking": "off"}).status_code == 200
    assert _patch(client, "agent", {"truncation_limit": 7000}).status_code == 422
    assert _patch(client, "agent", {"observation_limit": 6000}).status_code == 200


# --- Valori dalla UI ---------------------------------------------------------------------------------

@pytest.mark.parametrize("section, key, value", [
    ("search", "searxng_url", "searx.example.test"), ("search", "searxng_url", 8080),
    ("search", "searxng_engines", "alfa,beta"), ("search", "searxng_engines", ["Alfa"]),
    ("search", "searxng_engines", ["a&b"]), ("search", "searxng_engines", [""]), ("search", "searxng_engines", [1]),
    ("search", "searxng_engines", [f"m{i}" for i in range(21)]),
    ("search", "primary_lang", ""), ("search", "primary_lang", "english"), ("search", "fallback_lang", "IT"),
    ("agent", "observation_limit", 499), ("agent", "observation_limit", 50001), ("agent", "observation_limit", "4000"),
    ("agent", "observation_limit", True), ("agent", "truncation_limit", 4999), ("agent", "truncation_limit", 400001),
    ("agent", "interleaved_thinking", "ON"), ("agent", "watchdog_url", "watchdog:8080"),
    ("system", "metrics_sample_interval_s", 9), ("system", "metrics_sample_interval_s", 3601),
    ("system", "metrics_sample_interval_s", -1), ("system", "metrics_sample_interval_s", False),
    ("system", "metrics_retention_days", 0), ("system", "metrics_retention_days", 366),
    ("system", "automation_scheduler", 1),
])
def test_invalid_values_are_422_and_save_nothing(client, section, key, value):
    res = client.patch(f"/v1/settings/{section}", json={"fields": {key: value}, "confirm": True})
    assert res.status_code == 422, res.text
    assert _get(client, section)[key]["source"] == "default"


@pytest.mark.parametrize("section, fields", [
    ("search", {"searxng_engines": [f"m{i}" for i in range(20)]}), ("search", {"searxng_engines": []}),
    ("search", {"fallback_lang": ""}), ("search", {"primary_lang": "it"}),
    ("agent", {"observation_limit": 500, "truncation_limit": 5000}),
    ("agent", {"observation_limit": 50000, "truncation_limit": 400000}),
    ("system", {"metrics_sample_interval_s": 0}), ("system", {"metrics_sample_interval_s": 10}),
    ("system", {"metrics_sample_interval_s": 3600}), ("system", {"metrics_retention_days": 365}),
])
def test_the_limits_of_each_range_are_accepted(client, section, fields):
    res = client.patch(f"/v1/settings/{section}", json={"fields": fields})
    assert res.status_code == 200, res.text
    for key, value in fields.items():
        assert res.json()[key] == {"value": value, "source": "ui"}


def test_engines_are_stored_without_repetitions_and_urls_without_the_final_slash(client):
    body = _patch(client, "search", {"searxng_engines": [" bing ", "bing", "yandex"], "searxng_url": f" {SEARX}/ "},
                  confirm=True).json()
    assert body["searxng_engines"]["value"] == ["bing", "yandex"]
    assert body["searxng_url"]["value"] == SEARX


def test_the_truncation_limit_is_never_under_the_observation_limit(client):
    assert _patch(client, "agent", {"truncation_limit": 5000, "observation_limit": 5001}).status_code == 422
    assert _patch(client, "agent", {"observation_limit": 45000}).status_code == 422  # la risposta ne tiene 40000
    assert _patch(client, "agent", {"observation_limit": 45000, "truncation_limit": 45000}).status_code == 200
    # Anche un `null` che riporta al `.env` un tetto più basso del limite dei passi
    res = _patch(client, "agent", {"truncation_limit": None})
    assert res.status_code == 422 and "observation_limit" in res.json()["detail"]["message"]
    assert rs.snapshot("agent").value("truncation_limit") == 45000


def test_null_returns_to_the_env_and_reset_removes_everything(client, env):
    env.set("agent_observation_limit", 1000)
    _ui("agent", observation_limit=2000, interleaved_thinking="off")
    assert _values(client, "agent", "observation_limit") == {"observation_limit": (2000, "ui")}
    assert _patch(client, "agent", {"observation_limit": None}).json()["observation_limit"] == {"value": 1000, "source": "env"}
    assert client.post("/v1/settings/agent/reset").json()["interleaved_thinking"] == {"value": "auto", "source": "default"}


# --- Conferme ----------------------------------------------------------------------------------------

def _refused(res):
    assert res.status_code == 409 and res.json()["detail"]["code"] == "confirm_required", res.text
    return res.json()["detail"]["message"]


def test_a_new_searxng_address_needs_confirm(client):
    message = _refused(_patch(client, "search", {"searxng_url": SEARX}))
    assert "ricerche" in message and "example" not in message
    assert rs.snapshot("search").value("searxng_url") == ""
    assert _patch(client, "search", {"searxng_url": SEARX}, confirm=True).status_code == 200
    # Lo stesso indirizzo (con la barra) e gli altri campi: nessuna conferma
    assert _patch(client, "search", {"searxng_url": SEARX + "/", "primary_lang": "it"}).status_code == 200
    _refused(_patch(client, "search", {"searxng_url": OTHER}))
    # Spegnere non manda testo a nessuno
    assert _patch(client, "search", {"searxng_url": ""}).status_code == 200
    _refused(_patch(client, "search", {"searxng_url": SEARX}))


def test_null_that_brings_back_another_searxng_address_needs_confirm(client, env):
    env.set("searxng_url", OTHER)
    _ui("search", searxng_url=SEARX)
    _refused(_patch(client, "search", {"searxng_url": None}))
    assert _patch(client, "search", {"searxng_url": None}, confirm=True).json()["searxng_url"] == {"value": OTHER, "source": "env"}
    env.set("searxng_url", "")
    _ui("search", searxng_url=SEARX)
    assert _patch(client, "search", {"searxng_url": None}).status_code == 200


def test_shortening_the_retention_needs_confirm(client, env):
    assert _patch(client, "system", {"metrics_retention_days": 60}).status_code == 200
    message = _refused(_patch(client, "system", {"metrics_retention_days": 59}))
    assert "59" in message and "60" in message and "cancellate" in message
    assert rs.snapshot("system").value("metrics_retention_days") == 60
    assert _patch(client, "system", {"metrics_retention_days": 59}, confirm=True).status_code == 200
    # Anche il `null` che riporta a un `.env` più corto
    env.set("metrics_retention_days", 7)
    _refused(_patch(client, "system", {"metrics_retention_days": None}))
    assert _patch(client, "system", {"metrics_retention_days": None}, confirm=True).status_code == 200
    env.set("metrics_retention_days", 90)
    _ui("system", metrics_retention_days=10)
    assert _patch(client, "system", {"metrics_retention_days": None}).status_code == 200


# --- Lettura al momento dell'uso ----------------------------------------------------------------------

def test_searxng_is_asked_with_the_saved_address_and_engines(env):
    env.set("searxng_url", OTHER)
    _ui("search", searxng_url=SEARX, searxng_engines=["alfa", "beta"])
    res = MagicMock(status_code=200)
    res.json.return_value = {"results": []}
    with patch("requests.get", return_value=res) as get:
        search_providers.search_searxng_api("meteo")
    assert get.call_args.args[0] == f"{SEARX}/search"
    assert get.call_args.kwargs["params"]["engines"] == "alfa,beta"
    assert [t.url for t in health.targets() if t.service == "searxng"] == [SEARX]
    _ui("search", searxng_url="")
    assert not [t for t in health.targets() if t.service == "searxng"]
    with patch("requests.get") as get:
        search_providers.search_searxng_api("meteo")
    get.assert_not_called()


def test_the_search_uses_the_saved_languages(monkeypatch):
    _ui("search", primary_lang="fr", fallback_lang="de")
    asked = []
    monkeypatch.setattr(web_search_service, "search_searxng_api",
                        lambda q, **kw: asked.append(kw["language"]) or search_providers.ProviderResults())
    for name in ("search_ddgs_library", "search_duckduckgo_html", "search_duckduckgo_api"):
        monkeypatch.setattr(web_search_service, name, lambda *a, **k: search_providers.ProviderResults())
    web_search_service.search_with_fallback("meteo")
    assert asked == ["fr", "de"]


def test_saving_the_search_forgets_the_cache_and_the_suspended_engines():
    search_cache.cached_call("searxng", "meteo", "en", None, 8, lambda: search_providers.ProviderResults())
    search_providers.note_suspended_engines([("bing", "Suspended: CAPTCHA")])
    assert search_cache.size() == 1
    _ui("search", searxng_url=SEARX)
    assert search_cache.size() == 0 and search_providers.suspended_engines() == {}


TOOLS = [{"name": "list_containers", "description": "", "parameters": {"type": "object", "properties": {}}}]


@pytest.fixture
def manager():
    mgr = MagicMock()
    mgr.get_tools_for_mode.return_value = TOOLS
    mgr.execute_tool.return_value = {"containers": list(range(3000))}
    with patch("app.agent.agent_loop.get_registry_manager", return_value=mgr):
        yield mgr


def test_the_agent_loop_cuts_at_the_saved_limits(manager):
    _ui("agent", observation_limit=600, truncation_limit=6000)
    loop = AgentLoop("elenca", "act", None, MagicMock(), MagicMock(), None, None, None, "normal")
    full = loop._observe("Step 1", "list_containers", {"x": "y" * 9000}, {}, PUBLIC_TAG)
    assert len(full) > 9000
    assert "result truncated to 600 of" in loop.history[-1]
    assert loop.clean_context[-1]["text"].endswith("y\n...") and len(loop.clean_context[-1]["text"]) < 700
    text = loop._observation_text()
    assert text.endswith("[observations truncated for brevity]") and len(text) < 6100
    loop.native = True
    assert "result truncated to 6000 of" in loop._native_result("Step 2", "list_containers", full)
    # Con il tetto del turno già speso resta il limite dei passi
    loop.turn_messages = [{"role": "tool", "content": "z" * 7000}]
    assert "result truncated to 600 of" in loop._native_result("Step 2", "list_containers", full)


def test_the_loop_reads_the_limits_once(manager, monkeypatch):
    reads = []
    snapshot = rs.snapshot
    monkeypatch.setattr(rs, "snapshot", lambda section: reads.append(section) or snapshot(section))
    step = ToolSelection(tool_needed=True, tool_name="list_containers")
    other = ToolSelection(tool_needed=True, tool_name="list_containers", arguments={"all": True})
    select = MagicMock(side_effect=[step, other, ToolSelection(tool_needed=False)])
    llm = MagicMock(return_value={"content": "fatto", "reasoning_content": ""})
    run_agent_loop("elenca", "act", call_llm_fn=llm, call_llm_structured_fn=select)
    assert manager.execute_tool.call_count == 2
    assert reads.count("agent") == 1


def test_the_watchdog_address_and_interleaved_thinking_change_at_once(env):
    env.set("watchdog_url", OTHER)
    answer = MagicMock(status_code=200)
    answer.json.return_value = {"models": {}}
    with patch("httpx.Client.get", return_value=answer) as get:
        model_availability.model_verdicts()
        _ui("agent", watchdog_url=SEARX)  # la cache dei verdetti si svuota
        model_availability.model_verdicts()
        _ui("agent", watchdog_url="")
        model_availability.model_verdicts()
    assert [c.args[0] for c in get.call_args_list] == [f"{OTHER}/v1/availability", f"{SEARX}/v1/availability"]
    assert not reasoning.interleaved_for("Gemma-4-26B")
    _ui("agent", interleaved_thinking="on")
    assert reasoning.interleaved_for("Gemma-4-26B")
    _ui("agent", interleaved_thinking="off")
    assert not reasoning.interleaved_for("Qwen3.6-35B")


@pytest.mark.parametrize("ui, flag, model, expected", [
    ("off", ["--interleaved", "on"], "Gemma-4-26B", True),
    ("on", ["--interleaved", "off"], "Qwen3.6-35B", False),
    ("on", [], "Gemma-4-26B", False),  # senza l'opzione vale il profilo del modello, non la UI
])
def test_the_evals_keep_forcing_their_interleaved_value(monkeypatch, ui, flag, model, expected):
    from app.evals import __main__ as cli
    from app.llm import providers
    from app.llm.providers import CloudOpenAIProvider

    _ui("agent", interleaved_thinking=ui)
    providers.register_provider(CloudOpenAIProvider("https://nuvola.example/v1", [model], "nuvola"))
    seen = []
    monkeypatch.setattr(cli, "evaluate_model", lambda name, suites, **kw: seen.append(reasoning.interleaved_for(name)) or
                        {"model": name, "provider": "nuvola", "started_at": "2026-12-24T10:00:00", "duration_s": 0, "suites": {}})
    monkeypatch.setattr(cli, "save_report", lambda report: "report.json")
    assert cli.main(["run", "--models", model, "--provider", "nuvola", "--suites", "routing", *flag]) == 0
    assert seen == [expected]
    assert reasoning.forced_interleaved is None  # dopo l'esecuzione torna a valere l'impostazione


def _purged(monkeypatch):
    """Con quanti giorni un giro del campionatore pulisce le metriche."""
    purged = []
    monkeypatch.setattr(health, "sample_once", lambda: [])
    monkeypatch.setattr(health.store, "purge_older_than", lambda days: purged.append(days) or 0)
    sampler = health.HealthSampler(10)
    monkeypatch.setattr(sampler._stop, "wait", lambda seconds: sampler._stop.set())
    sampler._loop()
    return purged


def test_the_purge_uses_the_saved_retention(monkeypatch):
    _ui("system", metrics_retention_days=5)
    assert _purged(monkeypatch) == [5]


def test_nothing_is_purged_when_the_retention_cannot_be_read(monkeypatch):
    def broken(section):
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(rs, "snapshot", broken)
    assert _purged(monkeypatch) == []


def test_more_than_a_year_in_env_keeps_a_year(env):
    env.set("metrics_retention_days", 3650)
    assert rs.snapshot("system").value("metrics_retention_days") == 365


def test_an_unreadable_table_means_the_declared_defaults(env, monkeypatch):
    env.set("searxng_url", SEARX)
    env.set("watchdog_url", SEARX)
    env.set("agent_observation_limit", 900)
    env.set("enable_automation_scheduler", False)

    def broken(section):
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(rs, "snapshot", broken)
    cfg = search_config.searxng_config()
    assert (cfg.url, cfg.engines, cfg.primary_lang, cfg.fallback_lang) == ("", ["yandex", "duckduckgo", "bing"], "en", "it")
    assert limits_config.agent_limits() == limits_config.AgentLimits(4000, 40000)
    assert (limits_config.interleaved_thinking(), limits_config.watchdog_url()) == ("auto", "")
    assert system_config.system_settings() == system_config.SystemSettings(60, 30, True)
    assert rs.effective("search")["enabled"] is False


# --- Stato -------------------------------------------------------------------------------------------

def test_the_status_says_whether_searxng_and_the_watchdog_answer(client, env):
    assert _get(client, "search")["status"]["searxng_reachable"] is None
    assert _get(client, "agent")["status"] == {"watchdog_reachable": None}
    assert env.probes == []
    _ui("search", searxng_url=SEARX)
    _ui("agent", watchdog_url=OTHER)
    assert _get(client, "search")["status"]["searxng_reachable"] is True
    assert _get(client, "agent")["status"] == {"watchdog_reachable": True}
    watchdog = env.probes[-1]
    assert (watchdog.url, watchdog.require_200) == (f"{OTHER}/v1/availability", True)
    env.down.update({SEARX, f"{OTHER}/v1/availability"})
    assert _get(client, "search")["status"]["searxng_reachable"] is False
    assert _get(client, "agent")["status"] == {"watchdog_reachable": False}


# --- Campionatore e scheduler -------------------------------------------------------------------------

@pytest.fixture
def services(monkeypatch, tmp_path, env):
    """`startup.start` e `stop` con le sole parti di `system`: campionatore (senza rete) e uno scheduler suo, con
    un'automazione a orario. Il `.env` li vuole spenti."""
    env.set("enable_automation_scheduler", False)
    env.set("metrics_sample_interval_s", 0)
    db = str(tmp_path / "automations.db")
    automations_schema.init_automations_db(db)
    definitions_db.save_definition({
        "id": "ogni_notte", "name": "Ogni notte", "enabled": True,
        "triggers": [{"id": "t1", "type": "cron", "cron_expression": "0 3 * * *", "enabled": True}],
        "workflow": {"initial_step_id": "s1", "steps": [{"step_id": "s1", "name": "s", "type": "tool",
                                                          "action_or_tool": "web_search", "parameters": {"query": "x"}}]},
    }, db_path=db)
    scheduler = scheduler_module.AutomationScheduler(db_path=db)
    monkeypatch.setattr(scheduler_module, "_SCHEDULER_INSTANCE", scheduler)
    monkeypatch.setattr(health, "sample_once", lambda: [])
    monkeypatch.setattr(health.store, "purge_older_than", lambda days: 0)
    monkeypatch.setattr(hub_module, "_hub", ChannelHub())
    monkeypatch.setattr(telegram, "register_configured", lambda hub: None)
    monkeypatch.setattr(startup, "get_registry_manager", lambda: None)
    monkeypatch.setattr(startup.memory_consolidation, "start_scheduler", lambda: None)
    monkeypatch.setattr(startup.memory_consolidation, "stop_scheduler", lambda: None)
    manager = startup.task_manager.get_manager()
    for name in ("recover", "watch_expiry", "stop_watching"):
        monkeypatch.setattr(manager, name, lambda *a, **k: None)
    health.stop_sampler()
    yield scheduler
    startup.stop()


def _cron_jobs(scheduler):
    return [j["job_id"] for j in scheduler.get_scheduled_jobs()]


async def _runs_on_this_loop(scheduler):
    """Un job aggiunto adesso parte: lo scheduler pianifica su un loop che gira (questo)."""
    fired = asyncio.Event()

    async def job():
        fired.set()

    scheduler.scheduler.add_job(job)
    await asyncio.wait_for(fired.wait(), 3)


def test_nothing_starts_before_the_service(services):
    _ui("system", automation_scheduler=True, metrics_sample_interval_s=30)
    assert not services.is_running
    assert not health.sampler_running()
    assert rs.view("system")["status"] == {"sampler_running": False, "scheduler_running": False}


def test_the_scheduler_is_switched_on_off_and_on_again_from_another_thread(services):
    async def service():
        startup.start(warm_embeddings=False)
        assert not services.is_running
        for _ in range(2):
            # Come una PATCH: dal pool dei thread, senza un loop
            await asyncio.to_thread(_ui, "system", automation_scheduler=True)
            assert services.is_running
            await _runs_on_this_loop(services)
            assert _cron_jobs(services) == ["auto_job_ogni_notte_t1"]
            running = services.scheduler
            await asyncio.to_thread(_ui, "system", automation_scheduler=True)
            assert services.scheduler is running and _cron_jobs(services) == ["auto_job_ogni_notte_t1"]
            assert rs.view("system")["status"]["scheduler_running"] is True
            await asyncio.to_thread(_ui, "system", automation_scheduler=False)
            assert not services.is_running
            await asyncio.sleep(0.05)
            assert not running.running
        # Il ripristino rimette il `.env` (spento) e il `.env` acceso lo riaccende
        await asyncio.to_thread(_ui, "system", automation_scheduler=True)
        await asyncio.to_thread(rs.reset, "system")
        assert not services.is_running

    asyncio.run(service())


def test_a_setting_that_cannot_be_read_leaves_the_scheduler_as_it_is(services, monkeypatch, caplog):
    async def service():
        startup.start(warm_embeddings=False)
        monkeypatch.setattr(rs, "get", lambda *a: 1 / 0)
        startup.apply_system_settings()
        assert not services.is_running  # il predefinito è acceso, l'utente lo vuole spento
        services.start()
        startup.apply_system_settings()
        assert services.is_running

    asyncio.run(service())
    assert "lasciato com'è" in caplog.text


def test_the_sampler_restarts_with_the_saved_interval(services, monkeypatch):
    purged, done = [], threading.Event()

    def purge(days):
        purged.append(days)
        if days == 3:
            done.set()
        return 0
    monkeypatch.setattr(health.store, "purge_older_than", purge)
    startup.start(warm_embeddings=False)
    assert not health.sampler_running()
    _ui("system", metrics_sample_interval_s=30)
    first = health._sampler
    assert health.sampler_running() and first.interval_s == 30
    assert rs.view("system")["status"]["sampler_running"] is True
    _ui("system", metrics_sample_interval_s=45)
    second = health._sampler
    assert second is not first and second.interval_s == 45 and first._stop.is_set()
    # Una conservazione più corta vale subito: il campionatore riparte e pulisce. I due di prima puliscono quando capita,
    # con la conservazione di prima
    assert 3 not in purged
    _ui("system", metrics_retention_days=3)
    assert health._sampler is not second and done.wait(5)
    _ui("system", metrics_sample_interval_s=0)
    assert not health.sampler_running() and health._sampler is None


def test_stop_stops_what_runs_now_and_nothing_restarts_after(services):
    async def service():
        startup.start(warm_embeddings=False)
        await asyncio.to_thread(_ui, "system", automation_scheduler=True, metrics_sample_interval_s=30)
        sampler = health._sampler
        startup.stop()
        assert not services.is_running and health._sampler is None and sampler._stop.is_set()
        await asyncio.to_thread(_ui, "system", metrics_sample_interval_s=60)
        assert not services.is_running and not health.sampler_running()

    asyncio.run(service())


def test_a_service_started_with_the_scheduler_on_in_the_env(services, env):
    env.set("enable_automation_scheduler", True)

    async def service():
        startup.start(warm_embeddings=False)
        assert services.is_running
        await _runs_on_this_loop(services)

    asyncio.run(service())

