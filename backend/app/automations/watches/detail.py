"""Aprire una voce che dal solo elenco non si riesce a giudicare: il testo intero e le prime foto (WATCHES_DESIGN 3 e 5).

Vale per gli strumenti che hanno un gemello di dettaglio, come `shop_search` e `shop_get` di Scout: di sola lettura, dello
stesso server, con gli argomenti `ref` e `photos`. Allo strumento torna solo il riferimento che ha dato lui. L'utente non ha
approvato questa chiamata: se chiede un permesso non si fa, e resta il giudizio sul testo."""
import json
import logging
import re
from typing import Any, Callable, Dict, Mapping, Optional

from app.automations.watches import judge, sources
from app.core import image_utils
from app.llm import providers
from app.mcp import images as mcp_images
from app.security import approvals, flows, policy
from app.security.flows import Tag

logger = logging.getLogger("watches")

SEARCH_SUFFIX, DETAIL_SUFFIX = "_search", "_get"
PHOTOS = 4
PHOTO_SIDE = 1024
TEXT_CHARS = 6000
# Le chiavi con la fonte e il suo id («vinted:123»), come le fa `items`; non un indirizzo né un'impronta
_REF = re.compile(r"^(?!url:|voce:)[a-z0-9_-]{1,40}:[^\s:]{1,120}$")
_NOT_TEXT = frozenset({"images", "image", "photos"})


def tool_for(search: str) -> Optional[str]:
    """Lo strumento che apre una voce di `search`; None se non c'è o se non si può usare."""
    if "__" not in search or not search.endswith(SEARCH_SUFFIX):
        return None
    name = search.removesuffix(SEARCH_SUFFIX) + DETAIL_SUFFIX
    catalog = sources.catalog()
    entry, origin = catalog.get(name), catalog.get(search)
    if entry is None or origin is None or entry.get("server") != origin.get("server"):
        return None
    declared = (entry.get("parameters") or {}).get("properties") or {}
    usable = {"ref", "photos"} <= set(declared) and sources.reads_only(name) and policy.tool_setting(name).risk != "blocked"
    return name if usable else None


def opener(watch: Mapping[str, Any], key: str) -> Optional[Callable[[bool], Optional[judge.Opened]]]:
    """Come aprire la voce `key`, per `judge`; None se non si può. L'argomento dice se il modello vede le foto."""
    tool = tool_for(watch["tool"]) if _REF.match(key) else None
    return (lambda sees: _open(watch, tool, key, sees)) if tool else None


def _open(watch: Mapping[str, Any], tool: str, ref: str, sees: bool) -> Optional[judge.Opened]:
    """None se manca un permesso. Solleva `NotJudged` se la fonte non risponde: si riprova, e non vale come un no."""
    page = _call(watch, tool, {"ref": ref})
    if page is None:
        return None
    photos = page.get("photos")
    count = photos.get("count") if isinstance(photos, Mapping) else 0
    urls = []
    if sees and isinstance(count, int) and count > 0:
        shown = _call(watch, tool, {"ref": ref, "photos": list(range(1, min(count, PHOTOS) + 1))})
        if shown is None:
            return None
        ready = (image_utils.outside_image(data, PHOTO_SIDE) for data in mcp_images.take(shown).data[:PHOTOS])
        urls = [image[0] for image in ready if image is not None]
    text = json.dumps({k: v for k, v in page.items() if k not in _NOT_TEXT}, ensure_ascii=False, default=str)
    return judge.Opened(text[:TEXT_CHARS], tuple(urls))


def _call(watch: Mapping[str, Any], tool: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    from app.registry.manager import get_registry_manager  # il registry importa gli avvisi

    # Il riferimento viene dalla fonte, e a lei torna; quale voce si apre dipende però dalla condizione dell'utente
    tag = flows.join(Tag.from_dict(watch["tag"]), flows.tag_of(flows.Label.PUBLIC, f"tool:{watch['tool']}", untrusted=True))
    if sources.exit_needed(tool, args, tag):
        return None
    try:
        with providers.use_provider(providers.fallback_provider_name()):
            result = get_registry_manager().execute_tool(tool, args, sources.REGISTRIES, mode="watch", security_mode="normal",
                                                         task="Avviso: una voce da guardare meglio", tag=tag)
    except Exception as e:
        logger.warning(f"Avvisi: '{tool}' non riuscito ({type(e).__name__})")
        raise judge.NotJudged(False) from None
    if isinstance(result, dict) and result.get("approval_required"):
        approvals.resolve_approval(result["request_id"], "deny", resolved_by="watch")
        return None
    if not isinstance(result, dict) or result.get("error"):
        logger.warning(f"Avvisi: '{tool}' non ha aperto una voce")
        raise judge.NotJudged(False)
    return result
