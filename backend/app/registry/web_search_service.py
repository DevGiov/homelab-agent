"""Web search orchestration service.

Handles:
- Provider fallback chain (Brave, when enabled and within budget -> SearXNG en -> SearXNG it -> DDGS -> DDG HTML -> DDG API)
- A short in-memory cache of identical provider calls (app.registry.search_cache)
- Deduplication, ranking, and concurrent safe page fetching
- Formatting structured results for both backend prefetch and agent tool execution
- Event notifications for real-time observability
"""

from __future__ import annotations

import contextvars
import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional

from app.registry import search_cache, search_config
from app.registry.search_content import (
    extract_key_points,
    fetch_webpage_content,
    get_tldr,
)
from app.registry.search_entities import (
    MAX_SEARCHES,
    bare_name,
    entity_queries,
    interleave,
    name_in_results,
)
from app.registry.search_providers import (
    FAILURE_BUDGET,
    FAILURE_CAPTCHA,
    FAILURE_ENGINE,
    FAILURE_KEY,
    FAILURE_QUOTA,
    FAILURE_SUSPENDED,
    search_brave_api,
    search_ddgs_library,
    search_duckduckgo_api,
    search_duckduckgo_html,
    search_searxng_api,
)
from app.registry.search_ranking import (
    normalize_search_query,
    rank_search_results,
)
from app.registry.search_relevance import RelevanceJudge
from app.registry.search_security import is_safe_url, sanitize_source_url
from app.users import roles

logger = logging.getLogger("web_search_service")

_MAX_FETCH_PAGES = 3
# Eventi di avanzamento per chi chiama la ricerca attraverso il ToolRegistryManager (il prefetch del grafo), dove una
# funzione non può passare negli argomenti del tool
_event_sink: contextvars.ContextVar[Optional[Callable[[str, Dict[str, Any]], None]]] = contextvars.ContextVar(
    "search_event_sink", default=None)


def run_with_event_sink(callback: Callable[[str, Dict[str, Any]], None], fn, *args, **kwargs):
    token = _event_sink.set(callback)
    try:
        return fn(*args, **kwargs)
    finally:
        _event_sink.reset(token)

_MAX_CONTENT_CHARS = 2000
_MAX_TOTAL_CONTENT_CHARS = 8000
# Le immagini elencate di ogni pagina letta: fuori dal tetto del testo, quindi poche
_MAX_IMAGES_PER_PAGE = 3
_MAX_IMAGE_URL_CHARS = 300
_MAX_WORKERS = 4
# Tetto della fase di download delle pagine: si tengono quelle arrivate, le altre restano indietro. Il timeout di
# `fetch_webpage_content` vale per ogni lettura dalla rete, non per la pagina, e una pagina lenta fermava il turno (7/12/2026:
# 11 s su 36 di attesa del primo testo)
_FETCH_DEADLINE_S = 6.0
_MIN_SATISFACTORY_RESULTS = 3



def _image_lines(pages: List[Dict[str, Any]]) -> List[str]:
    """Le immagini delle pagine lette, prima quelle con una descrizione: solo indirizzi, nessuna è stata scaricata."""
    lines = []
    for page in pages:
        usable = [i for i in page.get("images") or [] if len(i["url"]) <= _MAX_IMAGE_URL_CHARS]
        for image in sorted(usable, key=lambda i: not i.get("alt"))[:_MAX_IMAGES_PER_PAGE]:
            lines.append(f"[PAGINA {page.get('source_index', '?')}] {image.get('alt') or 'senza descrizione'}: {image['url']}")
    return lines


def deduplicate_by_url(results: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    unique = []
    for r in results:
        u = r.get("url", "").rstrip("/")
        if u and u not in seen:
            seen.add(u)
            unique.append(r)
    return unique


class SearchOutcome(tuple):
    """(results, provider) più i modi di fallimento, i motori fuori uso (motore, motivo) e quanti risultati il modello
    ha scartato come non pertinenti. Si spacchetta ancora come coppia."""

    failures: frozenset
    engines: tuple
    discarded: int

    def __new__(cls, results, provider: str, failures=(), engines=(), discarded: int = 0):
        self = super().__new__(cls, (list(results), provider))
        self.failures = frozenset(failures or ())
        self.engines = tuple(engines or ())
        self.discarded = int(discarded or 0)
        return self


def _modes_of(results) -> set:
    return set(getattr(results, "failures", ()) or ())


def _engines_of(results) -> tuple:
    return tuple(getattr(results, "engines", ()) or ())


def engines_notice(engines) -> str:
    """«Motori fuori uso: brave (too many requests), ...» oppure vuoto."""
    if not engines:
        return ""
    return "Motori fuori uso: " + ", ".join(f"{name} ({reason})" for name, reason in engines) + "."


RETRY_BROADER_HINT = (
    "Se la ricerca è troppo specifica, riprova una sola volta con termini più generali prima di rispondere; "
    "non chiedere all'utente di allargarla."
)


_MODE_ORDER = (FAILURE_ENGINE, FAILURE_SUSPENDED, FAILURE_CAPTCHA, FAILURE_KEY, FAILURE_QUOTA, FAILURE_BUDGET)
_MODE_PHRASE = {
    FAILURE_ENGINE: "errore motore",
    FAILURE_SUSPENDED: "sospeso",
    FAILURE_CAPTCHA: "captcha",
    FAILURE_KEY: "chiave rifiutata",
    FAILURE_QUOTA: "limite raggiunto",
    FAILURE_BUDGET: "budget esaurito",
}


def degradation_notice(modes: set, query: str, *, empty: bool, engines=()) -> str:
    """Testo per il modello quando la ricerca è degradata, con i modi di fallimento in termini generici.

    Un elenco vuoto o parziale, senza questo avviso, si legge come «nessuna pagina su questo prodotto».
    """
    labels = [_MODE_PHRASE[mode] for mode in _MODE_ORDER if mode in modes]
    if not labels:
        return ""
    listed = ", ".join(labels)
    which = engines_notice(engines)
    which = f" {which}" if which else ""
    if empty:
        return (
            f"Ricerca degradata ({listed}): nessun risultato per '{query}', ma alcuni motori non hanno risposto.{which} "
            "L'elenco vuoto non vuol dire che il prodotto non esista sul web: non concluderlo."
        )
    return (
        f"Ricerca degradata ({listed}): alcuni motori non hanno risposto.{which} "
        "Un prodotto assente da questi risultati può esistere comunque: non concludere che non esista."
    )


def no_relevant_notice(query: str, discarded: int, modes: set, engines) -> str:
    """Il testo quando i fornitori hanno risposto ma nulla era pertinente: dice anche quali motori erano fuori uso."""
    text = (f"Nessun risultato pertinente per '{query}': {discarded} risultati trovati e scartati perché non "
            "riguardano la richiesta (home page o pagine generiche).")
    if modes or engines:
        text += " " + (degradation_notice(modes, query, empty=True, engines=engines) or engines_notice(engines))
    return text


def _cached(provider: str, query: str, language: Optional[str], time_filter: Optional[str], count: int, call):
    """Una chiamata a un provider, dalla cache se identica a una recente (stessa query, lingua, filtro, conteggio). La
    ricerca di un ospite non legge né scrive la cache: porterebbe le ricerche dell'amministratore."""
    if roles.current() is not None:
        return call()
    return search_cache.cached_call(provider, query, language, time_filter, count, call)


def search_with_fallback(
    query: str,
    count: int = 8,
    time_filter: Optional[str] = None,
    event_callback: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> SearchOutcome:
    """Execute multi-tier search with fallback and provider tracking.

    Returns:
        (results, provider_name), con `.failures` (errore motore, sospeso, captcha).
    """
    accumulated: List[Dict[str, str]] = []
    provider_used = "None"
    failures: set = set()
    engines: List[tuple] = []
    discarded = 0
    judge = RelevanceJudge()
    searxng_cfg = search_config.searxng_config()
    primary_lang, fallback_lang = searxng_cfg.primary_lang, searxng_cfg.fallback_lang
    brave_found = False

    def brave(q: str, lang: str):
        return _cached("brave", q, lang, time_filter, count,
                       lambda: search_brave_api(q, count=count, time_filter=time_filter, language=lang))

    def searxng(q: str, lang: str):
        return _cached("searxng", q, lang, time_filter, count,
                       lambda: search_searxng_api(q, count=count, time_filter=time_filter, language=lang))

    def take(results, label: str) -> List[Dict[str, str]]:
        failures.update(_modes_of(results))
        named = _engines_of(results)
        if _modes_of(results) and not named:
            named = ((label, "error"),)
        for pair in named:
            if pair not in engines:
                engines.append(pair)
        return list(results or [])

    def relevant_of(q: str, found: List[Dict[str, str]]) -> tuple:
        """(risultati pertinenti, deciso dal modello). Il modello decide; il filtro a parole è il ripiego."""
        nonlocal discarded
        verdict = judge.judge(q, found)
        if verdict.by_model:
            discarded += verdict.discarded
        return verdict.kept, verdict.by_model

    def outcome(found, name: str) -> SearchOutcome:
        if brave_found and not name.startswith("Brave"):
            name = f"Brave + {name}"
        return SearchOutcome(found, name, failures, engines, discarded)

    # 0. Brave, se attivo, con la chiave e dentro il budget: una chiamata per query. Solo se non ha dato nulla di
    # pertinente e senza errori, una seconda con la query senza virgolette o nella lingua di ripiego
    if search_config.is_ready() and roles.current() is None:  # Brave si paga: gli ospiti non spendono
        brave_queries = [(query, primary_lang)]
        unquoted = " ".join(query.replace('"', ' ').replace("'", ' ').split())
        if unquoted != query:
            brave_queries.append((unquoted, primary_lang))
        elif fallback_lang and fallback_lang != primary_lang:
            brave_queries.append((query, fallback_lang))
        for attempt, (brave_q, brave_lang) in enumerate(brave_queries[:2]):
            if attempt and (accumulated or failures):
                break
            if event_callback:
                event_callback("web_prefetch.provider_attempt", {"provider": "Brave", "query": brave_q})
            logger.info(f"Trying Brave ({brave_lang}) for: {brave_q}")
            found = take(brave(brave_q, brave_lang), "Brave")
            if found:
                relevant, _ = relevant_of(brave_q, found)
                accumulated = deduplicate_by_url(accumulated + relevant)
        if accumulated:
            brave_found = True
            provider_used = "Brave"
            if len(accumulated) >= _MIN_SATISFACTORY_RESULTS:
                return outcome(accumulated, "Brave")

    # 1. Primary SearXNG
    if event_callback:
        event_callback("web_prefetch.provider_attempt", {"provider": f"SearXNG ({primary_lang})", "query": query})
    logger.info(f"Trying SearXNG ({primary_lang}) for: {query}")
    results = take(searxng(query, primary_lang), "SearXNG")
    if results:
        relevant, _ = relevant_of(query, results)
        if brave_found:
            accumulated = deduplicate_by_url(accumulated + relevant)
            if len(accumulated) >= _MIN_SATISFACTORY_RESULTS:
                return outcome(accumulated, f"SearXNG ({primary_lang})")
        elif len(relevant) >= _MIN_SATISFACTORY_RESULTS:
            return outcome(relevant, f"SearXNG ({primary_lang})")
        else:
            accumulated.extend(relevant)
        provider_used = f"SearXNG ({primary_lang})"

    # 1b. If query had restrictive quotes and gave < MIN results, retry unquoted
    unquoted_q = " ".join(query.replace('"', ' ').replace("'", ' ').split())
    if unquoted_q != query and len(accumulated) < _MIN_SATISFACTORY_RESULTS:
        logger.info(f"Retrying SearXNG ({primary_lang}) without restrictive quotes: {unquoted_q}")
        unquoted_results = take(searxng(unquoted_q, primary_lang), "SearXNG")
        if unquoted_results:
            relevant, _ = relevant_of(unquoted_q, unquoted_results)
            accumulated.extend(relevant)
            accumulated = deduplicate_by_url(accumulated)
            if len(accumulated) >= _MIN_SATISFACTORY_RESULTS:
                return outcome(accumulated, f"SearXNG ({primary_lang} unquoted)")
            provider_used = f"SearXNG ({primary_lang} unquoted)"

    # 2. Retry SearXNG fallback language
    if fallback_lang and fallback_lang != primary_lang:
        time.sleep(0.2)
        if event_callback:
            event_callback("web_prefetch.provider_attempt", {"provider": f"SearXNG ({fallback_lang})", "query": query})
        logger.info(f"Trying SearXNG ({fallback_lang}) for: {query}")
        results = take(searxng(query, fallback_lang), "SearXNG")
        if results:
            relevant, _ = relevant_of(query, results)
            accumulated.extend(relevant)
            accumulated = deduplicate_by_url(accumulated)
            if len(accumulated) >= _MIN_SATISFACTORY_RESULTS:
                return outcome(accumulated, f"SearXNG ({fallback_lang})")
            provider_used = f"SearXNG ({primary_lang}+{fallback_lang})"

    # 3. Fallback DDGS library
    if event_callback:
        event_callback("web_prefetch.provider_attempt", {"provider": "DuckDuckGo (DDGS)", "query": query})
    logger.info(f"Trying DDGS library for: {query}")
    ddgs_results = take(_cached("ddgs", query, None, time_filter, count,
                                lambda: search_ddgs_library(query, count=count, time_filter=time_filter)), "DDGS")
    if ddgs_results:
        relevant, by_model = relevant_of(query, ddgs_results)
        # Con il filtro a parole un elenco vuoto torna all'elenco intero come prima; il modello che scarta tutto vale
        chosen = relevant if (relevant or by_model) else ddgs_results
        accumulated.extend(chosen)
        accumulated = deduplicate_by_url(accumulated)
        if accumulated:
            return outcome(accumulated, "DuckDuckGo (DDGS)")

    # 4. Fallback DDG HTML scraping
    if not accumulated:
        time.sleep(0.3)
        if event_callback:
            event_callback("web_prefetch.provider_attempt", {"provider": "DuckDuckGo (HTML)", "query": query})
        logger.info("Trying DDG HTML fallback")
        html_results = take(_cached("ddg_html", query, None, None, count, lambda: search_duckduckgo_html(query, count=count)),
                            "DuckDuckGo HTML")
        if html_results:
            relevant, by_model = relevant_of(query, html_results)
            accumulated.extend(relevant if (relevant or by_model) else html_results)
            provider_used = "DuckDuckGo (HTML)"

    # 5. Last resort DDG Instant Answer API
    if not accumulated:
        if event_callback:
            event_callback("web_prefetch.provider_attempt", {"provider": "DuckDuckGo (Instant API)", "query": query})
        logger.info("Trying DDG Instant Answer API")
        api_results = take(_cached("ddg_api", query, None, None, 0, lambda: search_duckduckgo_api(query)), "DuckDuckGo API")
        if api_results:
            accumulated.extend(api_results)
            provider_used = "DuckDuckGo (Instant API)"

    return outcome(deduplicate_by_url(accumulated), provider_used)


# Solo i risultati del motore, senza aprire le pagine: chi le ha scritte vedrebbe quale ricerca le ha trovate
_results_only: contextvars.ContextVar[bool] = contextvars.ContextVar("web_search_results_only", default=False)


@contextmanager
def results_only() -> Iterator[None]:
    token = _results_only.set(True)
    try:
        yield
    finally:
        _results_only.reset(token)


def execute_search(
    query: str,
    count: int = 8,
    max_fetch_pages: int = _MAX_FETCH_PAGES,
    event_callback: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Execute full search pipeline: query -> fallback -> rank -> safe fetch -> format.

    Guaranteed to return a structured dictionary, never raising uncaught exceptions.
    """
    event_callback = event_callback or _event_sink.get()
    if _results_only.get():
        max_fetch_pages = 0
    raw_query = query.strip()
    clean_query = normalize_search_query(raw_query) or raw_query
    if not clean_query:
        return {
            "query": "",
            "success": False,
            "provider_used": "None",
            "sources": [],
            "summary_text": "Query vuota.",
            "error": "Query mancante o vuota.",
        }

    start_time = time.time()
    try:
        failures: set = set()
        engines: List[tuple] = []
        discarded = 0
        providers: List[str] = []
        searches: List[str] = []

        def collect(text: str) -> List[Dict[str, str]]:
            """Una ricerca sullo stesso percorso di sempre; mai due volte la stessa, mai oltre il tetto."""
            nonlocal discarded
            text = " ".join(text.split())
            if not text or len(searches) >= MAX_SEARCHES or text.casefold() in (q.casefold() for q in searches):
                return []
            searches.append(text)
            outcome = search_with_fallback(text, count=count, event_callback=event_callback)
            found, found_provider = outcome
            failures.update(_modes_of(outcome))
            discarded += getattr(outcome, "discarded", 0)
            for pair in _engines_of(outcome):
                if pair not in engines:
                    engines.append(pair)
            if found_provider and found_provider != "None" and found_provider not in providers:
                providers.append(found_provider)
            return list(found)

        plans = entity_queries(clean_query)
        multi = bool(plans)
        unanswered: List[str] = []
        if multi:
            groups = [rank_search_results(plan.query, collect(plan.query)) for plan in plans]
            for index, plan in enumerate(plans):
                if plan.query != plan.name and not name_in_results(plan.name, groups[index]):
                    extra = collect(plan.name)
                    if extra:
                        groups[index] = rank_search_results(plan.name, deduplicate_by_url(groups[index] + extra))
            unanswered = [plan.name for plan, group in zip(plans, groups, strict=True) if not name_in_results(plan.name, group)]
            raw_results = interleave(groups)[:count]
        else:
            raw_results = collect(clean_query)
            bare = bare_name(clean_query)
            if bare and not name_in_results(bare, raw_results):
                raw_results = deduplicate_by_url(raw_results + collect(bare))
        provider = " + ".join(providers) or "None"
    except Exception as e:
        logger.warning(f"Errore provider search per '{clean_query}': {e}", exc_info=True)
        return {
            "query": clean_query,
            "success": False,
            "provider_used": "Error",
            "sources": [],
            "summary_text": "Ricerca degradata: errore motore. Ricerca web temporaneamente non disponibile.",
            "error": "search_unavailable",
            "degraded": True,
        }

    if engines:
        logger.warning(f"Ricerca '{clean_query}': {engines_notice(engines)}")

    if not raw_results:
        if discarded:
            summary = no_relevant_notice(clean_query, discarded, failures, engines)
        elif failures:
            summary = degradation_notice(failures, clean_query, empty=True, engines=engines)
        else:
            summary = f"Nessun risultato trovato per '{clean_query}'."
        if len(searches) > 1:
            summary += " Ricerche eseguite: " + "; ".join(searches) + "."
        summary += " " + RETRY_BROADER_HINT
        return {
            "query": clean_query,
            "success": False,
            "provider_used": provider,
            "sources": [],
            "summary_text": summary,
            "error": None,
            "degraded": bool(failures),
            "no_relevant": bool(discarded),
            "unresponsive_engines": [list(pair) for pair in engines],
        }

    # Con più prodotti i gruppi sono già ordinati e messi a turno: classificare tutto sulla query intera
    # rimetterebbe in cima il primo marchio.
    if multi:
        ranked_results = raw_results
    else:
        try:
            ranked_results = rank_search_results(clean_query, raw_results)
        except Exception as e:
            logger.warning(f"Errore ranking per '{clean_query}': {e}")
            ranked_results = raw_results

    # Build sources list with safe sanitized URLs
    sources = [
        {
            "url": sanitize_source_url(r["url"]),
            "title": r.get("title", "").strip(),
            "snippet": r.get("snippet", "").strip()[:250]
        }
        for r in ranked_results
        if r.get("url") and is_safe_url(r["url"])
    ]

    # Concurrent safe page fetching
    urls_to_fetch = [s["url"] for s in sources[:max_fetch_pages]]
    url_to_index = {s["url"]: i for i, s in enumerate(sources, 1)}

    fetched_content: List[Dict[str, Any]] = []
    if urls_to_fetch:
        # Niente `with`: alla chiusura aspetterebbe anche le pagine lasciate indietro
        executor = ThreadPoolExecutor(max_workers=_MAX_WORKERS)
        try:
            future_to_url = {
                executor.submit(contextvars.copy_context().run, fetch_webpage_content, url): url
                for url in urls_to_fetch
            }
            done, pending = wait(future_to_url, timeout=_FETCH_DEADLINE_S)
            for future in done:
                url = future_to_url[future]
                try:
                    res = future.result()
                    if res.get("success") and res.get("content") and len(res["content"]) >= 50:
                        res["source_index"] = url_to_index.get(url, 0)
                        fetched_content.append(res)
                except Exception as e:
                    logger.warning(f"Errore fetching pagina {url}: {e}")
            if pending:
                logger.info(f"Pagine lasciate indietro dopo {_FETCH_DEADLINE_S:g}s: "
                            + ", ".join(future_to_url[f] for f in pending))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        fetched_content.sort(key=lambda c: c.get("source_index", 999))
        logger.info(f"Pagine scaricate con successo: {len(fetched_content)}/{len(urls_to_fetch)}")

    # Format text output for LLM context with total character budget enforcement
    output_parts = []
    notice = degradation_notice(failures, clean_query, empty=False, engines=engines)
    if notice:
        output_parts.append(notice)
    if unanswered:
        output_parts.append(
            "Nessuna fonte trovata per: " + ", ".join(unanswered) + ". Non vuol dire che non esistano."
        )
    if not max_fetch_pages:
        output_parts.append("Solo titoli ed estratti: le pagine non sono state aperte. Per leggerne una usa `http_get`.")
    if len(searches) > 1:
        output_parts.append("Ricerche eseguite: " + "; ".join(searches))
    output_parts.extend([
        "=" * 60,
        "WEB SEARCH RESULTS AND FETCHED CONTENT",
        f"Query: {clean_query}",
        f"Provider: {provider} | Risultati trovati: {len(ranked_results)} | Pagine estratte: {len(fetched_content)}",
        "=" * 60,
        "\nRIASSUNTO RISULTATI DI RICERCA:",
        "-" * 40,
    ])

    for i, r in enumerate(sources[:8], 1):
        output_parts.append(f"\n[{i}] {r['title']}")
        output_parts.append(f"    URL: {r['url']}")
        if r.get("snippet"):
            output_parts.append(f"    Snippet: {r['snippet']}")

    current_evidence_chars = sum(len(p) for p in output_parts)

    if fetched_content:
        output_parts.append("\n" + "=" * 60)
        output_parts.append("CONTENUTO DETTAGLIATO DELLE PAGINE:")
        output_parts.append("-" * 40)

        for content in fetched_content:
            if current_evidence_chars >= _MAX_TOTAL_CONTENT_CHARS:
                output_parts.append("\n[Ulteriori dettagli delle pagine omessi per budget di contesto]")
                break

            idx = content.get("source_index", "?")
            page_parts = [
                f"\n[PAGINA {idx}] {content.get('title', '')}",
                f"URL: {content.get('url', '')}",
                "-" * 30,
            ]

            tldr = get_tldr(content.get("content", ""))
            if tldr and len(tldr) > 30:
                page_parts.append(f"TL;DR: {tldr[:400]}\n")

            if content.get("tables"):
                page_parts.append("Tabelle rilevate:")
                for table in content["tables"][:2]:
                    for row in table[:5]:
                        page_parts.append(" | ".join(row))
                page_parts.append("")

            remaining_budget = max(400, _MAX_TOTAL_CONTENT_CHARS - current_evidence_chars)
            allowed_chars = min(_MAX_CONTENT_CHARS, remaining_budget)
            text = content.get("content", "")[:allowed_chars]
            page_parts.append("Testo principale:")
            page_parts.append(text)

            key_pts = extract_key_points(content.get("content", ""))
            if key_pts:
                page_parts.append("\nPunti salienti:")
                for pt in key_pts[:4]:
                    page_parts.append(f"- {pt}")
                page_parts.append("")

            page_block = "\n".join(page_parts)
            current_evidence_chars += len(page_block)
            output_parts.append(page_block)

        images = _image_lines(fetched_content)
        if images:
            output_parts.append("\nIMMAGINI DELLE PAGINE (solo gli indirizzi, non le hai viste: per guardarne una usa `inspect_image`):")
            output_parts.extend(images)

    output_parts.append("=" * 60)
    output_parts.append("FINE RISULTATI WEB SEARCH")
    output_parts.append("=" * 60)

    summary_text = "\n".join(output_parts)
    elapsed_ms = int((time.time() - start_time) * 1000)
    logger.info(f"Search pipeline completata per '{clean_query}' in {elapsed_ms}ms (sources={len(sources)}, chars={len(summary_text)})")

    return {
        "query": clean_query,
        "success": True,
        "provider_used": provider,
        "sources": sources,
        "summary_text": summary_text,
        "ranked_results": ranked_results,
        "fetched_content": fetched_content,
        "latency_ms": elapsed_ms,
        "error": None,
        "degraded": bool(failures),
        "unresponsive_engines": [list(pair) for pair in engines],
    }
