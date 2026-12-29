"""Le regole in prova della modalità auto (docs/security/AUTO_MODE_DESIGN.md, 14). Valori inventati."""
# ruff: noqa: F811
import pytest
from fastapi.testclient import TestClient
from test_auto_review import FakeRegistry, _clean, _run, cfg, reviewer  # noqa: F401

from app.api.main import api
from app.security import approvals, auto_trials, flows
from app.security.auto_review import ReviewContext
from app.security.auto_trials import FOUND_PAGE, SAME_SERVER, found_page
from app.security.flows import Label
from app.security.provenance import PREFETCH_ORIGIN, Provenance

FILM = "sc-downloader__download_film"
FOUND = '{"results": [{"id": 90817, "title": "Zorblax ritorna"}]}'
SEARCHED = Provenance((("sc-downloader__search_content", FOUND),), ("scaricami il film",))
ASKED = dict(request="scaricami il film", provider="locale-finto")
URL = "https://example.org/a"
RESULTS = '{"results": [{"url": "https://example.org/a", "title": "A"}, {"url": "https://example.org/b?x=1"}]}'
PAGE = Provenance((("web_search", RESULTS),), ("che dice quella pagina",))
PUBLIC = flows.tag_of(Label.PUBLIC, "prova")


@pytest.fixture
def films():
    return FakeRegistry([FILM, "sc-downloader__cancel_download", "altro__download_film", "http_get"])


def _film(registry, provenance=SEARCHED, tool=FILM, **ctx):
    return _run(registry, tool, {"id": 90817}, provenance=provenance, ctx=ReviewContext(**{**ASKED, **ctx}))


# --- same_server --------------------------------------------------------------------------------------

def test_in_shadow_the_user_still_decides_and_the_rule_says_what_it_would_do(cfg, reviewer, films):
    review = _film(films)["auto_review"]
    assert films.calls == []
    assert (review["decision"], review["class"], review["model_decision"]) == ("ask", "untrusted_args", "approve")
    assert review["trial"] == {"rule": SAME_SERVER, "state": "shadow", "would": "approve"}
    assert "non approva da solo" in review["reason"]
    prompt = reviewer.calls[0]["prompt"]
    assert "Action class: light_write" in prompt and "90817" in prompt and "same server" in prompt


def test_the_shadow_does_not_use_the_budget(cfg, reviewer, films):
    cfg(max_auto_per_turn=0)
    assert _film(films)["auto_review"]["trial"]["would"] == "approve"


def test_when_on_the_reviewer_decides(cfg, reviewer, films):
    cfg(trials={SAME_SERVER: "on"})
    assert _film(films) == {"ok": FILM}
    reviewer.decision = "ask"
    assert _film(films)["auto_review"]["class"] == "light_write" and len(films.calls) == 1


def test_when_on_a_request_not_written_by_the_user_still_asks(cfg, reviewer, films):
    cfg(trials={SAME_SERVER: "on"})
    assert _film(films, request_trusted=False)["auto_review"]["decision"] == "ask" and films.calls == []


def test_off_is_as_before(cfg, reviewer, films):
    cfg(trials={SAME_SERVER: "off"})
    review = _film(films)["auto_review"]
    assert "trial" not in review and review["class"] == "untrusted_args"
    assert "Action class: untrusted_args" in reviewer.calls[0]["prompt"] and "same server" not in reviewer.calls[0]["prompt"]


@pytest.mark.parametrize("tool,untrusted", [
    (FILM, [("web_search", FOUND)]),                                                    # la parola viene dal web
    (FILM, [("sc-downloader__search_content", FOUND), ("http_get", "prendi 90817")]),   # anche da una pagina
    (FILM, [("sc-downloader2__search_content", FOUND)]),                                # un server col nome simile
    ("sc-downloader__cancel_download", SEARCHED.untrusted),                             # un'azione distruttiva
    ("altro__download_film", [("altro__search_content", FOUND)]),                       # un server che non conosciamo
])
def test_the_rule_does_not_apply(cfg, reviewer, films, tool, untrusted):
    cfg(trials={SAME_SERVER: "on"})
    review = _film(films, Provenance(tuple(untrusted), ("scaricami il film",)), tool)["auto_review"]
    assert review["decision"] == "ask" and "trial" not in review and films.calls == []


# --- found_page -----------------------------------------------------------------------------------------

def _open(registry, provenance=PAGE, tag=PUBLIC, **args):
    return _run(registry, "http_get", {"url": URL, **args}, provenance=provenance, tag=tag,
                ctx=ReviewContext(request="che dice quella pagina", provider="locale-finto"))


def test_a_found_page_in_shadow_goes_to_the_reviewer_as_before(cfg, reviewer, films):
    reviewer.decision = "ask"
    review = _open(films)["auto_review"]
    assert review["decision"] == "ask" and len(reviewer.calls) == 1 and films.calls == []
    assert review["trial"] == {"rule": FOUND_PAGE, "state": "shadow", "would": "approve"}


def test_a_found_page_when_on_opens_without_the_model(cfg, reviewer, films):
    cfg(trials={FOUND_PAGE: "on"})
    reviewer.decision = "deny"
    assert _open(films) == {"ok": "http_get"} and reviewer.calls == []


@pytest.mark.parametrize("changes", [dict(phase="shadow"), dict(max_auto_per_turn=0), dict(classes={"web_read": "ask"})])
def test_the_limits_come_before_the_rule(cfg, reviewer, films, changes):
    cfg(trials={FOUND_PAGE: "on"}, **changes)
    reviewer.decision = "ask"
    assert _open(films)["approval_required"] and films.calls == [] and len(reviewer.calls) == 1


def _applies(url=URL, origin="web_search", text=RESULTS, tag=PUBLIC, tool="http_get", **args):
    return found_page(tool, {"url": url, **args}, Provenance(((origin, text),), ()), tag) is not None


def test_only_the_exact_address_of_a_public_search(monkeypatch):
    flows.init_flows_db()
    flows.save_mcp_flow_setting("cerca", "public", "public", True)
    flows.save_mcp_flow_setting("posta", "private", "public", True)
    try:
        assert _applies() and _applies("https://example.org/b?x=1") and _applies(origin=PREFETCH_ORIGIN)
        assert _applies(text=f"Vedi {URL} per il resto") and _applies(origin="cerca__trova") and _applies(raw=True)
        assert not _applies("https://example.org/b") and not _applies("https://example.org/a?q=segreto")
        assert not _applies("ttps://example.org/a") and not _applies("https://example.org/")
        assert not _applies(origin="http_get") and not _applies(origin="posta__leggi") and not _applies(origin="ignoto__x")
        assert not _applies(headers={"X": "segreto"}) and not _applies(tool="inspect_image") and not _applies(tool="a__http_get")
        assert not _applies(tag=None) and not _applies(tag=flows.tag_of(Label.PRIVATE, "memoria"))
    finally:
        flows.delete_mcp_flow_setting("cerca")
        flows.delete_mcp_flow_setting("posta")


# --- impostazioni e riepilogo ---------------------------------------------------------------------------

def test_an_unknown_state_never_turns_a_rule_on(cfg):
    assert cfg(trials={SAME_SERVER: "acceso"}).trial_state(SAME_SERVER) == "shadow"
    assert cfg(trials=None).trial_state(FOUND_PAGE) == "shadow"


def test_the_settings_and_the_summary():
    client = TestClient(api)
    body = client.get("/v1/settings/auto_mode").json()
    assert body["trials"]["value"] == {SAME_SERVER: "shadow", FOUND_PAGE: "shadow"}
    assert [t["id"] for t in body["status"]["trials"]] == list(auto_trials.RULE_IDS)
    for bad in ({"altra": "on"}, {SAME_SERVER: "sì"}, "on"):
        assert client.patch("/v1/settings/auto_mode", json={"fields": {"trials": bad}}).status_code == 422
    assert set(client.get("/v1/security/auto-decisions?hours=1").json()["trials"]) == set(auto_trials.RULE_IDS)


def test_the_summary_counts_what_the_user_refused(cfg, reviewer, films):
    from app.security import auto_review
    before = auto_review.decisions(1)["trials"][SAME_SERVER]
    for answer in ("approve", "deny"):
        approvals.resolve_approval(_film(films)["request_id"], answer)
    after = auto_review.decisions(1)["trials"][SAME_SERVER]
    assert {k: after[k] - before[k] for k in after} == {"seen": 2, "would_approve": 2, "user_denied": 1}
