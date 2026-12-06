import logging
import re
from typing import Any, Dict, List, Optional

from app.agent import llm_calls
from app.agent import mode_router as router
from app.agent.state import AgentState
from app.llm import roles
from app.security import flows
from app.security.flows import Tag

logger = logging.getLogger("graph")


def formulate_visual_search_query(task: str, images: List[str], model: Optional[str] = None, *, tag: Tag) -> str:
    """
    Executes a fast and silent vision micro-pass (without SSE streaming) to extract
    the subject (brand, model, code, component) from the image and formulate a concise search query.
    """
    prompt = (
        "You are an assistant for formulating effective web search queries.\n"
        f"The user provided an image with this request: '{task}'.\n"
        "Analyze the image and accurately identify the primary subject or product (brand, model, product code, or component).\n"
        "Combine the identified subject with user intent into a concise and effective Google/SearXNG search query (maximum 4-7 words).\n"
        "Examples of expected output:\n"
        "- Eachine EV800DM price specs\n"
        "- Apple iMac G4 technical specifications\n"
        "- Raspberry Pi 4 GPIO pinout\n"
        "- Arduino Uno R3 CH340 driver\n"
        "Reply EXCLUSIVELY with the search query, without quotes, explanations, markdown formatting, or preamble."
    )
    try:
        res = llm_calls.call_llm(
            prompt=prompt,
            max_tokens=80,
            temperature=0.0,
            model=model,
            stream_mode="none",
            images=images,
            tag=tag,
            role=roles.PREFETCH,
        )
        raw_content = res.get("content", "") if isinstance(res, dict) else (res or "")
        clean_q = re.sub(r'["\'`\n]', ' ', raw_content).strip()
        clean_q = re.sub(r'^(?:query|ricerca|cerca|search)[:\s]+', '', clean_q, flags=re.IGNORECASE).strip()
        clean_q = re.sub(r'\s+', ' ', clean_q)
        if clean_q and len(clean_q) >= 3:
            logger.info(f"Visual query grounding formulated successfully: '{clean_q}' (from task: '{task}')")
            return clean_q
    except Exception as e:
        logger.warning(f"Visual query grounding failed (fallback to original task): {e}")
    return task


def should_prefetch_web(
    task: str,
    images: Optional[List[str]] = None,
    conversation_context: Optional[str] = None,
    model: Optional[str] = None,
    *,
    tag: Tag,
) -> bool:
    """
    Determines whether deterministic web prefetch should run in 'auto' mode.
    Uses the unified, dynamic model-driven router.
    """
    if not task or not task.strip():
        return False

    has_images = bool(images and len(images) > 0)
    decision = router.route_turn(
        user_input=task,
        conversation_context=conversation_context,
        has_images=has_images,
        model=model,
        tag=tag,
    )
    return decision.web_search_needed


def web_prefetch_node(state: AgentState) -> AgentState:
    """Performs deterministic read-only web prefetch before subgraphs according to web_search mode and model router decision."""
    web_search_val = state.get("web_search")
    task = state.get("task", "")
    if not task:
        return state

    images = state.get("images")
    route_decision = state.get("route_decision") or {}

    # Mode evaluation: 'off' | False -> skip
    if web_search_val is False or web_search_val == "off":
        logger.info(f"Web prefetch [OFF]: skipped for '{task}'")
        return state

    # Mode evaluation: 'on' | True -> always prefetch (unless the model decided the image alone answers the request)
    elif web_search_val is True or web_search_val == "on":
        if images and len(images) > 0 and route_decision.get("image_only") is True:
            logger.info(f"Purely visual request: skipping web prefetch [ON] for '{task}'")
            return state
        effective_query = route_decision.get("web_search_query") or task
        logger.info(f"Web prefetch [ON]: activated for query '{effective_query}'")

    # Mode evaluation: 'auto' (default) -> smart classification from model router
    else:
        if "web_search_needed" in route_decision:
            should_run = route_decision.get("web_search_needed", False)
        else:
            should_run = should_prefetch_web(
                task,
                images=images,
                conversation_context=state.get("routing_context"),
                model=state.get("model"),
                tag=flows.join(state.get("routing_tag") or state.get("tag")),
            )

        if not should_run:
            logger.info(f"Web prefetch [AUTO]: skipped for query '{task}' (decision: {route_decision.get('reasoning')})")
            return state

        effective_query = route_decision.get("web_search_query") or task
        logger.info(f"Web prefetch [AUTO]: activated for query '{effective_query}' (task: '{task}')")

    # Tag della query: scritta dal router (che vede la richiesta e gli ultimi messaggi) o la richiesta stessa
    query_tag = flows.join(state.get("routing_tag") or state.get("tag")) if route_decision.get("web_search_query") \
        else flows.join(state.get("tag"))

    # If images are present and no search query was formulated, ground query with vision
    if images and len(images) > 0 and (not route_decision.get("web_search_query")):
        effective_query = formulate_visual_search_query(task, images, model=state.get("model"), tag=query_tag)

    q = llm_calls.stream_queue.get()

    def emit_event(ev_name: str, data: Dict[str, Any]):
        if q:
            q.put({"type": "retrieval", "event": ev_name, "data": data})

    # La ricerca preventiva non chiede conferme: con dati che non possono andare ai motori pubblici non parte. Il loop
    # dell'agente può ancora cercare, chiedendo conferma con la query davanti
    decision = flows.can_flow(query_tag, flows.SEARCH_DESTINATION)
    if not decision.allowed and _memory_only_and_not_disclosed(query_tag, effective_query, task):
        # Fermata solo dai ricordi richiamati (anche dentro le risposte salvate) e il modello locale dice che la query
        # non li rivela: si cerca con il livello senza ricordi (SENSITIVITY_DESIGN 9.8)
        logger.info("Web prefetch: la query non rivela i ricordi della conversazione, ricerca con il livello senza ricordi")
        query_tag = flows.without_memory_tag(query_tag)
        decision = flows.can_flow(query_tag, flows.SEARCH_DESTINATION)
    if not decision.allowed:
        logger.info(f"Web prefetch saltato: {decision.reason}")
        reason = "La conversazione contiene dati riservati: ricerca preventiva non eseguita."
        emit_event("web_prefetch.skipped", {"query": None, "reason": reason, "label": query_tag.label.key})
        meta = {"query": None, "success": False, "provider_used": "Web", "latency_ms": 0, "sources": [],
                "error": "sensitive", "skipped_reason": reason, "label": query_tag.label.key}
        return {"web_prefetch_data": None, "web_prefetch_metadata": meta}

    emit_event("web_prefetch.started", {"query": effective_query})
    logger.info(f"Avvio web prefetch per query: '{effective_query}' (task originale: '{task}')")

    try:
        # Attraverso il ToolRegistryManager, come il tool web_search: guardrail, impostazioni del tool e audit
        from app.registry.manager import get_registry_manager
        from app.registry.web_search_service import run_with_event_sink
        search_res = run_with_event_sink(
            emit_event,
            get_registry_manager().execute_tool,
            "web_search",
            {"query": effective_query, "count": 8, "detail": "full"},
            ["web"],
            thread_id=state.get("thread_id"),
            mode=state.get("mode"),
            security_mode=state.get("security_mode") or "normal",
            task=task,
            tag=query_tag,
        )
        if not isinstance(search_res, dict) or search_res.get("approval_required") or search_res.get("blocked_by_guardrail"):
            # Il prefetch non chiede conferme: senza via libera la ricerca non parte
            raise RuntimeError(f"ricerca non eseguita: {(search_res or {}).get('error') or 'richiede conferma'}")
        if "sources" not in search_res:
            raise RuntimeError(search_res.get("error") or "risposta della ricerca senza sorgenti")

        clean_sources = [
            {
                "title": s.get("title", ""),
                "url": s.get("url", ""),
                "snippet": s.get("snippet", "")
            }
            for s in search_res.get("sources", [])
        ]

        query_effective = search_res.get("query") or effective_query
        provider = search_res.get("provider_used", "Web")
        latency_ms = search_res.get("latency_ms", 0)

        # Metadati pubblici: compatti, sicuri per API, SSE e memorizzazione SQLite
        public_meta = {
            "query": query_effective,
            "success": bool(search_res.get("success")),
            "provider_used": provider,
            "latency_ms": latency_ms,
            "sources": clean_sources,
            "error": search_res.get("error")
        }

        # Contesto interno per i prompt: contiene summary_text senza strutture pesanti
        internal_data = {
            "query": query_effective,
            "success": bool(search_res.get("success")),
            "sources": clean_sources,
            "summary_text": search_res.get("summary_text", ""),
            "error": search_res.get("error")
        }

        if search_res.get("success") and clean_sources:
            emit_event("web_prefetch.completed", {
                "query": query_effective,
                "sources_count": len(clean_sources),
                "provider": provider,
                "latency_ms": latency_ms
            })
        else:
            emit_event("web_prefetch.empty", {
                "query": query_effective,
                "provider": provider
            })

        result = {"web_prefetch_data": internal_data, "web_prefetch_metadata": public_meta}
        if internal_data["success"] and clean_sources:
            # Il contenuto delle pagine entra nel contesto: pubblico e non attendibile
            result["tag"] = flows.join(state.get("tag"), flows.tag_of(flows.Label.PUBLIC, "web_prefetch", untrusted=True)).to_dict()
        return result
    except Exception as e:
        logger.warning(f"Web prefetch non riuscito (non bloccante): {e}", exc_info=True)
        public_err_msg = "Ricerca web non disponibile al momento."
        emit_event("web_prefetch.failed", {"query": effective_query, "error": public_err_msg, "code": "search_unavailable"})
        public_meta = {
            "query": effective_query,
            "success": False,
            "provider_used": "Web",
            "latency_ms": 0,
            "sources": [],
            "error": "search_unavailable"
        }
        internal_data = {
            "query": effective_query,
            "success": False,
            "sources": [],
            "summary_text": "",
            "error": "search_unavailable"
        }
        return {
            "web_prefetch_data": internal_data,
            "web_prefetch_metadata": public_meta
        }


def _memory_only_and_not_disclosed(tag: flows.Tag, query: str, task: str) -> bool:
    """La query passerebbe senza le parti di memoria e il modello locale dice che non le rivela. Ogni altro esito
    (turno non attendibile senza provenienza, testi persi, errore) lascia la ricerca preventiva spenta."""
    from app.security import memory_disclosure
    if not memory_disclosure.can_relax(tag, flows.SEARCH_DESTINATION):
        return False
    return memory_disclosure.memory_not_disclosed(tag, flows.SEARCH_DESTINATION, {"query": query}, task)
