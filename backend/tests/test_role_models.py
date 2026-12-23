"""ROLE_MODELS: alcune chiamate di servizio vanno a un modello del provider locale (per esempio un modello piccolo sempre
caricato su un'altra GPU), al posto del modello del turno. Solo se il provider locale elenca quel modello."""
import threading
from typing import Any, Dict, List

import pytest

from app.agent import llm_calls, mode_router
from app.agent.role_config import role_models
from app.core import runtime_settings as rs
from app.core.config import settings
from app.llm import providers, roles
from app.llm.providers import LLMProvider
from app.memory import thread_store
from app.security.flows import PUBLIC_TAG, Label

SMALL = "piccolo-rx550"


class FakeProvider(LLMProvider):
    def __init__(self, name: str, clearance: Label, model: str, listed: List[str], calls: List[Dict[str, Any]]):
        self.name, self.clearance, self.default_model = name, clearance, model
        self.listed, self._calls, self.list_calls = listed, calls, 0
        self._lock = threading.Lock()

    def chat(self, messages, *, tag, role, model=None, **kwargs):
        with self._lock:
            self._calls.append({"provider": self.name, "role": role, "model": self.effective_model(model)})
        return super().chat(messages, tag=tag, role=role, model=model, **kwargs)

    def _chat(self, messages, **kwargs):
        return {"content": '{"mode": "chat"}', "reasoning_content": "", "metrics": {}}

    def health(self) -> bool:
        return True

    def list_models(self) -> List[str]:
        self.list_calls += 1
        if self.listed is None:
            raise RuntimeError("server spento")
        return list(self.listed)


@pytest.fixture
def env(monkeypatch):
    from app.llm import costs
    costs.init_costs_db()
    calls: List[Dict[str, Any]] = []
    local = FakeProvider("fake-local", Label.PRIVATE, "modello-grande", ["modello-grande", SMALL], calls)
    cloud = FakeProvider("fake-cloud", Label.PUBLIC, "modello-cloud", ["modello-cloud"], calls)
    providers.register_provider(local)
    providers.register_provider(cloud)
    monkeypatch.setattr(providers, "fallback_provider_name", lambda: "fake-local")
    monkeypatch.setattr(llm_calls, "fallback_provider_name", lambda: "fake-local")
    monkeypatch.setattr(settings, "role_models", f"title={SMALL}, route={SMALL}")
    llm_calls._role_listing.clear()
    yield local, cloud, calls
    llm_calls._role_listing.clear()


def test_parsing_keeps_only_service_roles(monkeypatch):
    monkeypatch.setattr(settings, "role_models", "title=a, answer=b, select_tool=c, vision=d, route = e ,bogus=f,summarize=")
    assert role_models() == {"title": "a", "route": "e"}


def test_the_ui_wins_over_the_env_for_each_role(env):
    _, cloud, _ = env
    rs.init_db()
    rs.update("models", {"fields": {"title": "", "summarize": SMALL}})
    try:
        assert role_models() == {"route": SMALL, "summarize": SMALL}
        assert llm_calls.choose_provider("modello-cloud", PUBLIC_TAG, cloud, role=roles.TITLE).model == "modello-cloud"
        assert "auto_review" not in rs.view("models")  # il revisore usa sempre il modello del turno
    finally:
        rs.reset("models")
    assert role_models() == {"title": SMALL, "route": SMALL}


def test_a_mapped_role_goes_to_the_small_model_on_the_local_provider(env):
    local, cloud, _ = env
    choice = llm_calls.choose_provider("modello-cloud", PUBLIC_TAG, cloud, role=roles.TITLE)
    assert choice.provider is local and choice.model == SMALL and choice.fallback is None


def test_other_roles_keep_the_turn_model(env):
    _, cloud, _ = env
    for role in (roles.ANSWER, roles.SELECT_TOOL, roles.SUMMARIZE, None):
        choice = llm_calls.choose_provider("modello-cloud", PUBLIC_TAG, cloud, role=role)
        assert choice.provider is cloud and choice.model == "modello-cloud"


def test_a_model_the_local_provider_does_not_list_is_not_used(env, monkeypatch):
    _, cloud, _ = env
    monkeypatch.setattr(settings, "role_models", "title=non-esiste")
    choice = llm_calls.choose_provider("modello-cloud", PUBLIC_TAG, cloud, role=roles.TITLE)
    assert choice.provider is cloud and choice.model == "modello-cloud"


def test_an_unreachable_local_provider_means_the_usual_path(env):
    local, cloud, _ = env
    local.listed = None
    choice = llm_calls.choose_provider("modello-cloud", PUBLIC_TAG, cloud, role=roles.TITLE)
    assert choice.provider is cloud


def test_calls_that_allow_no_fallback_keep_their_model(env):
    _, cloud, _ = env
    choice = llm_calls.choose_provider("modello-cloud", PUBLIC_TAG, cloud, role=roles.TITLE, allow_fallback=False)
    assert choice.provider is cloud and choice.model == "modello-cloud"


def test_the_listing_is_cached(env):
    local, cloud, _ = env
    for _ in range(5):
        llm_calls.choose_provider(None, PUBLIC_TAG, cloud, role=roles.TITLE)
    assert local.list_calls == 1


def test_title_router_and_call_llm_use_the_mapping(env, tmp_path):
    local, cloud, calls = env
    with providers.use_provider("fake-cloud"):
        mode_router._ask_router_model("sistema", "ciao", None, PUBLIC_TAG)
        llm_calls.call_llm("riassumi", tag=PUBLIC_TAG, role=roles.TITLE)
        llm_calls.call_llm("rispondi", tag=PUBLIC_TAG, role=roles.ANSWER)
    thread_store.generate_and_save_title("", "x")  # senza thread non chiama nessuno
    by_role = [(c["role"], c["provider"], c["model"]) for c in calls]
    assert (roles.ROUTE, "fake-local", SMALL) in by_role
    assert (roles.TITLE, "fake-local", SMALL) in by_role
    assert (roles.ANSWER, "fake-cloud", "modello-cloud") in by_role


@pytest.mark.parametrize("raw, title", [("Title: A cosa serve lo swap", "A cosa serve lo swap"), ('**"Titolo: Backup di Gitea."**', "Backup di Gitea"),
                                        ("\nRust da C\nEcco perché", "Rust da C"), ("Titolo: «L'uso di Title in C#»", "L'uso di Title in C#"), ("", "")])
def test_a_title_is_one_clean_line(raw, title):
    assert thread_store.clean_title(raw) == title
