"""Una voce che dal testo non si giudica: l'avviso la apre e guarda le foto (docs/automations/WATCHES_DESIGN.md, 3 e 5)."""
import base64
import io

import pytest
from PIL import Image

from app.automations.watches import detail, judge, service, store
from app.llm import providers
from app.mcp import images as mcp_images
from app.mcp import store as mcp_store
from app.perception import model as llm
from app.registry.base import BaseToolRegistry
from app.registry.manager import get_registry_manager
from app.security import flows, policy
from app.security.flows import Label
from tests.test_watches import SHOP, ad, shop, world  # noqa: F401

GET = "scout__shop_get"
JUDGE = judge.judge


def photo(side=64):
    out = io.BytesIO()
    Image.new("RGB", (side, side), "red").save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


class Shop(BaseToolRegistry):
    """Scout con il dettaglio: `pages` per riferimento, `calls` ciò che si è chiesto."""
    name = "mcp"

    def __init__(self, servers):
        self.servers, self.calls, self.page = servers, [], {"title": "Disco", "description": "intera", "images": ["u"], "photos": {"count": 6}}
        self.server, self.parameters = "metamcp", {"type": "object", "properties": {"ref": {}, "photos": {}}, "required": ["ref"]}

    def get_tools(self):
        return [*self.servers.get_tools(), {"name": GET, "description": "", "parameters": self.parameters, "server": self.server}]

    def execute_tool(self, tool_name, args):
        if tool_name != GET:
            return self.servers.execute_tool(tool_name, args)
        self.calls.append(args)
        if isinstance(self.page, dict) and args.get("photos"):
            return mcp_images.with_images(dict(self.page), [type("B", (), {"type": "image", "data": photo()}) for _ in args["photos"]])
        return self.page


class Asked:
    """Le domande al modello: `answers` decide da testo e numero di foto."""

    def __init__(self):
        self.calls, self.answer = [], lambda text, images: {"fits": bool(images), "unsure": not images}

    def __call__(self, prompt, system, schema, *, images=None, **more):
        self.calls.append((prompt, system, schema, images or []))
        said = self.answer(prompt, images or [])
        return schema(**{k: v for k, v in said.items() if k in schema.model_fields})


@pytest.fixture
def looking(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(judge, "judge", JUDGE)
    monkeypatch.setattr(judge, "loaded_model", lambda: "locale")
    monkeypatch.setattr(providers, "accepts_images", lambda provider, model: world.sees)
    monkeypatch.setattr(policy, "declared_read_only", lambda name: name in (SHOP, GET))
    world.sees, world.shop, world.asked = True, Shop(world.servers), Asked()
    monkeypatch.setitem(get_registry_manager()._registries, "mcp", world.shop)
    monkeypatch.setattr(llm, "ask", world.asked)
    world.watch = world.new(condition="è un LaCie")
    return world


def states(watch):
    return {i["key"]: i["state"] for i in store.items(watch["id"])}


def test_the_photos_decide_when_the_text_does_not(looking):
    texts = looking.later(shop(ad(1, 50, "Hard disk")))
    assert len(texts) == 1 and "Hard disk" in texts[0]
    assert looking.shop.calls == [{"ref": "vinted:1"}, {"ref": "vinted:1", "photos": [1, 2, 3, 4]}]
    first, second = looking.asked.calls
    assert first[3] == [] and first[2] is judge.Glance and "unsure" in first[1]
    assert len(second[3]) == 4 and second[3][0].startswith("data:image/jpeg;base64,") and "intera" in second[0]
    assert second[2] is judge.Verdict and "unsure" not in second[1]


@pytest.mark.parametrize("said, told", [({"fits": True, "unsure": False}, 1), ({"fits": False, "unsure": False}, 0),
                                        ({"fits": True, "unsure": True}, 1)])
def test_a_text_that_is_enough_opens_nothing(looking, said, told):
    looking.asked.answer = lambda text, images: said
    assert len(looking.later(shop(ad(1, 50)))) == told and looking.shop.calls == []


def test_photos_that_say_no(looking):
    looking.asked.answer = lambda text, images: {"fits": False, "unsure": True}
    assert looking.later(shop(ad(1, 50))) == [] and states(looking.watch) == {"vinted:1": store.SEEN}
    assert len(looking.asked.calls) == 2


@pytest.mark.parametrize("sees, count", [(False, 6), (True, 0)])
def test_without_photos_the_whole_text_is_read(looking, sees, count):
    looking.sees, looking.shop.page["photos"] = sees, {"count": count}
    looking.asked.answer = lambda text, images: {"fits": "intera" in text, "unsure": True}
    assert len(looking.later(shop(ad(1, 50)))) == 1
    assert looking.shop.calls == [{"ref": "vinted:1"}] and looking.asked.calls[1][3] == []


def test_an_ad_that_does_not_open_is_tried_again_and_is_never_a_no(looking):
    looking.shop.page = {"error": "giù"}
    assert looking.later(shop(ad(1, 50))) == [] and states(looking.watch) == {"vinted:1": store.PENDING}
    for _ in range(service.INVALID_ANSWERS - 1):
        looking.later(minutes=6)
    assert states(looking.watch) == {"vinted:1": store.UNJUDGED}
    assert service.view(store.get(looking.watch["id"]))["unjudged"][0]["title"] == "Portatile 1"


def test_few_are_opened_at_a_time(looking):
    looking.later(shop(*[ad(n, 50) for n in range(6)]))
    assert len({c["ref"] for c in looking.shop.calls}) == service.OPENED_PER_CHECK
    assert len(looking.later(minutes=6)) == 1
    assert len({c["ref"] for c in looking.shop.calls}) == 6


def test_what_needs_a_permission_is_not_opened(looking, monkeypatch):
    usual = policy.tool_setting
    monkeypatch.setattr(policy, "tool_setting", lambda name: mcp_store.ToolSetting(risk="ask") if name == GET else usual(name))
    assert looking.later(shop(ad(1, 50))) == []
    assert looking.shop.calls == [] and states(looking.watch) == {"vinted:1": store.SEEN}


def test_private_data_do_not_go_to_the_detail_without_a_permission(looking):
    watch = {"tool": SHOP, "tag": flows.tag_of(Label.PRIVATE, "x").to_dict()}
    assert detail.opener(watch, "vinted:1")(True) is None and looking.shop.calls == []


def test_which_tools_can_open_something(looking, monkeypatch):
    assert detail.tool_for(SHOP) == GET
    assert detail.tool_for("web_search") is None and detail.tool_for("horizon__world_query") is None
    watch = {"tool": SHOP}
    assert [bool(detail.opener(watch, k)) for k in ("vinted:1", "url:https://a.it/1", "voce:ab", "stato", "1", "a:b c")] == [
        True, False, False, False, False, False]
    looking.shop.server = "altro"
    assert detail.tool_for(SHOP) is None
    looking.shop.server, looking.shop.parameters = "metamcp", {"type": "object", "properties": {"ref": {}}}
    assert detail.tool_for(SHOP) is None
    looking.shop.parameters = {"type": "object", "properties": {"ref": {}, "photos": {}}}
    monkeypatch.setattr(policy, "declared_read_only", lambda name: name == SHOP)
    assert detail.tool_for(SHOP) is None


def test_images_reach_the_model_call(monkeypatch):
    seen = {}
    monkeypatch.setattr(llm.llm_calls, "call_llm_structured", lambda *a, **k: seen.update(k))
    monkeypatch.setattr(llm, "local_address", lambda url: True)
    llm.ask("p", "s", judge.Verdict, role="watch", max_tokens=10, images=["data:x"])
    assert seen["images"] == ["data:x"]
