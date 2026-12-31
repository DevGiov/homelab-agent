import json
import logging
import re
import textwrap
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.agent import tool_groups
from app.agent.turn_reasoning import service_level, valid_difficulty
from app.llm import roles
from app.llm.providers import get_provider
from app.security.flows import Tag
from app.users import roles as user_roles

logger = logging.getLogger("router")

_capabilities_cache: Dict[str, Any] = {"summary": "", "timestamp": 0}
CAPABILITY_CHARS = 200
CAPABILITIES_CACHE_TTL = 180  # 3 minuti di cache TTL per MetaMCP tools


@dataclass
class RouteDecision:
    mode: str  # "chat" | "ask" | "act" | "plan"
    web_search_needed: bool = False
    web_search_query: Optional[str] = None
    reasoning: Optional[str] = None
    # Deciso dal modello: "automation" (l'utente vuole creare o programmare un'automazione ricorrente) o "plan".
    # None = il modello non l'ha deciso (scorciatoia, chiamata fallita): il nodo del piano lo chiede a parte
    intent: Optional[str] = None
    # Deciso dal modello per un turno con immagini: True = la richiesta si risolve guardando l'immagine (descrivere,
    # leggere il testo), senza strumenti né informazioni esterne. None = non deciso
    image_only: Optional[bool] = None
    # Deciso dal modello: i gruppi di tool utili alla richiesta (app.agent.tool_groups), [] = nessuno. None = non deciso
    # (scorciatoia, chiamata fallita, risposta senza gruppi validi): il loop invia tutti i tool
    tool_groups: Optional[List[str]] = None
    # Deciso dal modello: "quick" (si risolve in circa un minuto con pochi strumenti) o "long" (molti passaggi, ricerche
    # su più fonti, costruire o scrivere qualcosa di grosso). Serve a `delegation = auto` (agent.nodes.delegate).
    # None = non deciso (modalità forzata senza chiamata, chiamata fallita, valore non valido)
    effort: Optional[str] = None
    # Deciso dal modello: quanto ragionamento chiede la richiesta, "easy" | "normal" | "hard". Sposta il livello di ogni
    # fase del turno (app.agent.turn_reasoning). Diverso da `effort`, che misura la durata. None = non deciso (`normal`)
    difficulty: Optional[str] = None
    # Deciso dal modello, solo se la conversazione ha un'immagine nei messaggi precedenti: True = per rispondere bisogna
    # guardarla di nuovo ("e la bottiglia di destra?"). None = non deciso
    earlier_image: Optional[bool] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "web_search_needed": self.web_search_needed,
            "web_search_query": self.web_search_query,
            "reasoning": self.reasoning,
            "intent": self.intent,
            "image_only": self.image_only,
            "tool_groups": self.tool_groups,
            "effort": self.effort,
            "difficulty": self.difficulty,
            "earlier_image": self.earlier_image,
        }


def get_dynamic_capabilities_summary(force_refresh: bool = False) -> str:
    """
    Restituisce un riassunto compatto delle capabilities del sistema:
    1. Capabilities Native/Interne (sempre presenti: Calendar, Automations, Email, Sandbox)
    2. Capabilities Esterne MCP (scoperte dinamicamente da MetaMCP e cachate con TTL di 3 minuti).
    """
    now = time.time()
    if not force_refresh and _capabilities_cache["summary"] and (now - _capabilities_cache["timestamp"] < CAPABILITIES_CACHE_TTL):
        return _capabilities_cache["summary"]

    internal_capabilities = (
        "1. Internal Native Capabilities (always available):\n"
        "   - Calendar & Events: create, update, delete, search, inspect calendar events, check availability\n"
        "   - Automations: schedule, inspect and run recurring workflows\n"
        "   - Email & Briefing: fetch unread emails, generate morning briefings, create email drafts\n"
        "   - Notes: write down something the user wants to keep or remember to do, list the notes\n"
        "   - Background jobs of the assistant itself: progress, result, add a note, stop\n"
        "   - Python Sandbox: run arbitrary python code, calculations, and data transformations\n"
    )

    mcp_lines = []
    try:
        from app.registry.manager import get_registry_manager
        manager = get_registry_manager()
        mcp_tools = manager.get_tools_for_mode(["mcp"])
        if mcp_tools:
            mcp_lines.append("2. External MCP Tools (from the registered MCP servers):")
            for t in mcp_tools:
                t_name = str(t.get("name", "")).replace("proxmox-mcp__", "")
                # Un taglio corto nasconde ciò che uno strumento sa: «allerte, terremoti, qualità dell'aria» stava dopo l'ottantesimo
                t_desc = textwrap.shorten(str(t.get("description", "")).strip().split("\n")[0], CAPABILITY_CHARS, placeholder="…")
                if t_name:
                    mcp_lines.append(f"   - {t_name}: {t_desc}")
    except Exception as e:
        logger.warning(f"Errore recupero dinamico tool MCP per il router: {e}")

    if not mcp_lines:
        mcp_lines = [
            "2. External MCP Tools: none answered just now, others may be connected.\n"
        ]

    summary = internal_capabilities + "\n" + "\n".join(mcp_lines)
    _capabilities_cache["summary"] = summary
    _capabilities_cache["timestamp"] = now
    return summary


# Solo per il ripiego senza modello (chiamata del router fallita): con il modello, un piano esplicito lo riconosce lui
_FALLBACK_PLAN_KEYWORDS = (
    "pianifica", "piano per", "crea piano", "prepara sequenza", "workflow", "progetta architettura", "strategia",
    "plan a", "plan for", "plan the", "create a plan", "architecture plan", "migration plan", "multi-step plan",
)


def route_turn(
    user_input: str,
    previous_mode: Optional[str] = None,
    last_tool_used: Optional[str] = None,
    conversation_context: Optional[str] = None,
    force_mode: Optional[str] = None,
    model: Optional[str] = None,
    has_images: bool = False,
    web_search_override: Optional[Any] = None,
    *,
    tag: Tag,
    in_call: bool = False,
    has_earlier_image: bool = False,
) -> RouteDecision:
    """
    Router unificato, intelligente e dinamico:
    Classifica la modalità operativa (chat, ask, act, plan) e determina la necessità di web prefetch
    sfruttando il modello attivo, il contesto multi-turn e le capabilities scoperte dinamicamente.
    """
    if not user_input or not user_input.strip():
        return RouteDecision(mode="chat", web_search_needed=False, reasoning="Empty user input")

    input_lower = user_input.strip().lower()

    # Anche con la modalità e la ricerca web scelte dall'utente il router gira: la difficoltà e i gruppi di tool li decide
    # lui (docs/reasoning/REASONING_EFFORT_DESIGN.md, decisione 3). Nessun'altra scorciatoia a parole chiave: saluti, richieste visive, piani espliciti, comandi sui container e domande
    # concettuali li decide il modello (sotto, il ripiego a parole serve solo se la sua chiamata fallisce)

    # 1. Classificazione via LLM con le capabilities dinamiche
    role = user_roles.current()
    guest = role is not None
    # Il riassunto elenca i server collegati e ciò che l'assistente fa per l'amministratore: chi ha un ruolo sa solo i suoi
    capabilities_str = "\n".join(f"- {name}" for name in sorted(role.tools or ())) if guest else get_dynamic_capabilities_summary()

    extra_instructions = []
    if force_mode and force_mode.lower() in ["chat", "ask", "act", "plan"]:
        extra_instructions.append(f"- NOTE: The operational mode is already preset to '{force_mode.lower()}'. Set 'mode': '{force_mode.lower()}'.")
    if web_search_override is True or web_search_override == "on":
        extra_instructions.append("- NOTE: The user explicitly enabled Web Search. You MUST set 'web_search_needed': true and generate a high-quality, concise 'web_search_query' (3-6 words, no filler words) for this request.")
    elif web_search_override is False or web_search_override == "off":
        extra_instructions.append("- NOTE: Web Search is disabled by user. Set 'web_search_needed': false and 'web_search_query': null.")
    elif in_call:
        # Una ricerca lascia la chiamata in silenzio per una decina di secondi: "in dubbio, cerca" qui non conviene
        extra_instructions.append(
            "- NOTE: The user is on a phone call and waits in silence during a search. This overrides the Web Search Policy: set "
            "'web_search_needed': true only for facts that change over time (news, prices, weather, results, latest versions) or when "
            "the user asks to search. Stable facts, history, definitions and explanations need no search. The words come from speech "
            "recognition: when the user says you misunderstood, the name in the earlier messages was probably misheard, so leave it out "
            "of the query and describe what they mean.")

    groups = [] if guest else tool_groups.router_groups()
    group_names = [g.name for g in groups]
    groups_section = ""
    groups_schema = ""
    if groups:
        groups_section = (
            "\nTool Groups (the assistant's tools, by group):\n" + "\n".join(g.line() for g in groups) + "\n"
            "Tool group policy: tool_groups lists the groups whose tools may be needed for this request (decide from its "
            "meaning, whatever the language), written exactly as above. Use [] when no tool is needed (greetings, general "
            "knowledge, chat). Include a group when in doubt: a missing group costs an extra step, an unneeded one only "
            "some prompt tokens.\n")
        groups_schema = '  "tool_groups": ["group name", ...],\n'

    user_directives = ("\nUser Directives:\n" + "\n".join(extra_instructions) + "\n") if extra_instructions else ""

    system_prompt = f"""You are the Router of the user's personal assistant, which helps with any subject.
Your task is to classify the user request into an operational mode and determine if an external web search prefetch is needed.

System Capabilities Available:
{capabilities_str}

Operational Modes (decide from the meaning of the request, whatever language it is written in):
- 'act': The user wants something read, done or changed with the assistant's tools: calendar events and reminders, notes (also asking to be reminded of something with no day or time), email, files, automations, downloads, home devices, servers and containers (list, status, start, stop, restart, backup, snapshot, commands inside one), DNS, proxy, and any live data that one of the listed tools gives (a route, the weather, the earthquakes of the last days, a paper, a flight).
  CRITICAL CONTINUITY POLICY: In an ongoing chat thread where the previous turn was 'act' (or tools were used), follow-up user requests that modify, continue, refine, delete, or refer to that action (e.g. "la descrizione deve contenere...", "ora eliminalo", "cambia la data a domani", "esegui anche su ct 100", "e per la cartella /root?") MUST remain in 'act'.
- 'ask': External research, conceptual/theoretical explanations of how something works (a technology, a protocol, a concept), history and general knowledge, technology news, modern AI models, software comparisons, documentation lookup, or questions about the agent itself that need information, such as the state or the result of the jobs it is running in the background ("a che punto sei?", "hai finito?"). Stopping one of those jobs or adding a note to it is 'act'.
- 'chat': Casual conversation, chit-chat, greetings, thanks, "who are you" / "what can you do" style questions, or direct image descriptions without tools.
- 'plan': The user explicitly asks for a plan, strategy, roadmap or step sequence, or the request is a complex multi-step migration, architectural redesign, or multi-phase workflow to be designed before execution.

Web Search Policy:
- web_search_needed = true PROACTIVELY for questions about technologies, software libraries, AI models, hardware, tools, tutorials, news, benchmarks, comparisons, releases, or external world facts. When in doubt for informational questions, prefer true to ensure the assistant has fresh and accurate web context.
- web_search_needed = false ONLY when:
  1. The request is about the user's own data, devices and services (calendar, files, automations, servers and containers, home), where web information is irrelevant.
  2. Casual greetings, chit-chat, pleasantries, or questions about the assistant itself.
  3. One of the External MCP Tools listed above gives exactly the data asked for (its description names that kind of data: for example routes, weather, earthquakes, scientific papers, flights, prices of an online shop). Its data is fresher and more precise than web pages: use mode 'act' and include its tool group. If no listed tool names that kind of data, this does not apply.
- web_search_query: If web_search_needed is true, formulate a concise, targeted search query (3-6 words, no filler words). If false, set to null. Work out dates from "Today" in the message ("last week", "this year", "the latest"), never from what you remember; add a year only when it matters.

Intent (in whatever language the user writes):
- 'automation': the user wants to create, schedule or propose a recurring automation, loop or scheduled task (for example "every morning send me the weather").
- 'plan': anything else, including one-off requests.

Image Policy (only when the user message says that images are attached; otherwise image_only is false):
- image_only = true when the request can be answered by looking at the image alone (describe it, read or transcribe its text, say what it shows, colours, positions). Then use mode 'chat' and web_search_needed = false, unless the user asks for something else.
- image_only = false when the user also wants external information about what the image shows (prices, reviews, specifications, manuals, compatibility, where to buy, news) or wants an action performed.

Earlier image Policy (only when the user message says that an image was sent earlier; otherwise earlier_image is false):
- earlier_image = true when the request is about what that image shows and needs another look at it (a detail, one of the things in it, a better or deeper analysis, comparing it with something).
- earlier_image = false when the request is about something else, or what was already said about the image is enough.

Effort (how long the request takes to carry out):
- 'quick': answered in about a minute with a few tool calls (read the calendar, status of a download, one command in a container, add one event, explain something).
- 'long': many steps, a search across several sources, building or writing something large, many edits, or the user asks for it to run in the background.

Difficulty (how much careful thinking the request needs, not how long it takes):
- 'easy': one obvious tool or a known fact, a greeting, a simple lookup, a short direct answer.
- 'normal': a few steps, choosing among tools, or summarising some results.
- 'hard': careful reasoning: maths, code, debugging, comparing many sources, a plan, subtle or ambiguous requests, tools with many arguments.
{groups_section}{user_directives}
Reply EXCLUSIVELY with a JSON object matching this schema:
{{
  "mode": "chat" | "ask" | "act" | "plan",
  "web_search_needed": true | false,
  "web_search_query": "concise query" | null,
  "intent": "automation" | "plan",
  "image_only": true | false,
  "earlier_image": true | false,
  "effort": "quick" | "long",
  "difficulty": "easy" | "normal" | "hard",
{groups_schema}  "reasoning": "one short sentence, at most 15 words"
}}"""

    context_parts = [f"Today: {datetime.now().astimezone().strftime('%A %d %B %Y')}"]
    if conversation_context:
        context_parts.append(f"Recent Conversation Context:\n{conversation_context[-1200:]}")
    if previous_mode:
        context_parts.append(f"Active Thread Mode: {previous_mode.upper()}")
    if last_tool_used:
        context_parts.append(f"Last Tool Used: {last_tool_used}")
    if has_images:
        context_parts.append("Attached images: yes")
    elif has_earlier_image:
        context_parts.append("Attached images: no. An image was sent earlier in this conversation: yes")
    context_parts.append(f"User Request: '{user_input}'")
    user_prompt = "\n\n".join(context_parts)

    parsed = _ask_router_model(system_prompt, user_prompt, model, tag)
    if parsed is not None:
        mode = str(parsed.get("mode", "")).lower().strip()
        if mode not in ["chat", "ask", "act", "plan"]:
            mode = "act" if previous_mode == "act" else "chat"

        web_search_needed = bool(parsed.get("web_search_needed", False))
        web_search_query = parsed.get("web_search_query")
        if web_search_query and isinstance(web_search_query, str):
            web_search_query = web_search_query.strip()
            if web_search_query.lower() in ["null", "none", ""]:
                web_search_query = None

        # Overrides
        if force_mode and force_mode.lower() in ["chat", "ask", "act", "plan"]:
            mode = force_mode.lower()

        if web_search_override is False or web_search_override == "off":
            web_search_needed = False
        elif web_search_override is True or web_search_override == "on":
            web_search_needed = True
            if not web_search_query:
                web_search_query = user_input

        groups_chosen = tool_groups.valid_groups(parsed.get("tool_groups"), group_names) if group_names else None
        if mode == "ask" and not force_mode and any(g.startswith(tool_groups.MCP_PREFIX) for g in groups_chosen or ()):
            # In `ask` i tool dei server MCP non ci sono: "cerca con Scout" risponderebbe che non ha lo strumento
            mode = "act"

        decision = RouteDecision(
            mode=mode,
            web_search_needed=web_search_needed,
            web_search_query=web_search_query,
            reasoning=parsed.get("reasoning"),
            intent=_valid_intent(parsed.get("intent")),
            image_only=parsed.get("image_only") if isinstance(parsed.get("image_only"), bool) and has_images else None,
            tool_groups=groups_chosen,
            effort=_valid_effort(parsed.get("effort")),
            difficulty=valid_difficulty(parsed.get("difficulty")),
            earlier_image=parsed.get("earlier_image") is True if has_earlier_image and not has_images else None,
        )
        logger.info(f"Model router decision: mode={decision.mode}, web_search={decision.web_search_needed}, difficulty={decision.difficulty}, query='{decision.web_search_query}'")
        return decision

    # 2. Fallback semantico resiliente (LLM offline, timeout o risposta vuota)
    # Parole intere: "ct"/"vm" come sottostringhe catturerebbero "project", "select", ...
    local_infra = re.search(r"\b(container|ct|lxc|vm|proxmox|evento|calendario|automazione)\b", input_lower) is not None
    fallback_mode = "chat"
    explicit_plan = any(kw in input_lower for kw in _FALLBACK_PLAN_KEYWORDS)
    if explicit_plan:
        fallback_mode = "plan"
    elif previous_mode == "act":
        fallback_mode = "act"
    elif local_infra:
        fallback_mode = "act"
    elif any(kw in input_lower for kw in ["cerca", "search", "cosa è", "chi è", "perché", "confronta", "differenza", "spiegami", "parlami", "raccontami"]):
        fallback_mode = "ask"

    if force_mode and force_mode.lower() in ["chat", "ask", "act", "plan"]:
        fallback_mode = force_mode.lower()

    web_needed = fallback_mode == "ask" and not local_infra
    if web_search_override is False or web_search_override == "off":
        web_needed = False
    elif web_search_override is True or web_search_override == "on":
        web_needed = True

    return RouteDecision(
        mode=fallback_mode,
        web_search_needed=web_needed,
        web_search_query=user_input if web_needed else None,
        reasoning="Fallback decision due to router timeout/offline"
    )


# La risposta del router è un JSON breve. Un provider che non sa spegnere il ragionamento (un cloud, un motore non
# llama.cpp) può ragionare prima di rispondere, e quei token si contano nello stesso tetto: con il tetto breve un modello
# che ragiona lo esaurisce senza scrivere il JSON (visto con i modelli gratuiti di OpenRouter, 384 token su 384)
ROUTER_MAX_TOKENS = 384
ROUTER_MAX_TOKENS_WITH_REASONING = 1024

PLAN_INTENTS = ("automation", "plan")


def _valid_intent(value: Any) -> Optional[str]:
    """L'intento dichiarato dal modello se è uno dei due ammessi, altrimenti None (nessuna decisione)."""
    intent = str(value).lower().strip() if isinstance(value, str) else ""
    return intent if intent in PLAN_INTENTS else None


EFFORTS = ("quick", "long")


def _valid_effort(value: Any) -> Optional[str]:
    """Lo sforzo dichiarato dal modello se è uno dei due ammessi, altrimenti None (nessuna decisione)."""
    effort = value.lower().strip() if isinstance(value, str) else ""
    return effort if effort in EFFORTS else None


def classify_plan_intent(task: str, model: Optional[str], tag: Tag) -> str:
    """Chiamata breve per le richieste che il router non ha classificato (modalità forzata, scorciatoie, chiamata
    fallita): "automation" o "plan". Se la chiamata fallisce o il campo manca, "plan": un piano si mostra prima di
    eseguirlo, quindi è l'esito prudente."""
    system_prompt = (
        "You classify the intent of a user request, written in any language.\n"
        "- 'automation': the user wants to create, schedule or propose a recurring automation, loop or scheduled task "
        "(for example \"every morning send me the weather\").\n"
        "- 'plan': anything else, including one-off requests.\n"
        "Reply EXCLUSIVELY with a JSON object: {\"intent\": \"automation\" | \"plan\"}"
    )
    try:
        parsed = _ask_router_model(system_prompt, f"User Request: '{task}'", model, tag)
    except Exception as e:
        logger.warning(f"Intento del piano non classificato ({e}): piano normale")
        return "plan"
    return _valid_intent((parsed or {}).get("intent")) or "plan"


def _ask_router_model(system_prompt: str, user_prompt: str, model: Optional[str], tag: Tag) -> Optional[Dict[str, Any]]:
    """Classificazione via provider LLM attivo (JSON mode, senza thinking). None se il modello non risponde.

    `tag`: il router vede solo la richiesta e gli ultimi messaggi, non la memoria: il suo tag è quello di questi."""
    from app.agent.llm_calls import choose_provider
    choice = choose_provider(model, tag, get_provider(), role=roles.ROUTE)
    res = choice.provider.chat(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        tag=tag,
        role=roles.ROUTE,
        model=choice.model,
        **({"fallback": choice.fallback} if choice.fallback else {}),
        # Più spazio se il router ragiona: un provider che non sa spegnerlo, o il livello configurato per il suo ruolo
        max_tokens=ROUTER_MAX_TOKENS if getattr(choice.provider, "reasoning_controls", True) and service_level(roles.ROUTE) == "off"
        else ROUTER_MAX_TOKENS_WITH_REASONING,
        temperature=0.0,
        json_mode=True,
    )
    raw_content = (res.get("content") or "").strip()
    if not raw_content:
        logger.warning("Router LLM senza risposta (offline, timeout o output vuoto): uso il fallback deterministico")
        return None

    # Pulisci eventuali tag think o markdown
    clean_content = re.sub(r'<think>.*?</think>', '', raw_content, flags=re.DOTALL).strip()
    clean_json = re.sub(r'```(?:json)?', '', clean_content).strip()
    try:
        json_match = re.search(r'\{.*\}', clean_json, flags=re.DOTALL)
        return json.loads(json_match.group(0) if json_match else clean_json)
    except Exception:
        return _salvage_router_fields(clean_content)


def _salvage_router_fields(text: str) -> Dict[str, Any]:
    """Recupera mode e web_search_needed da un JSON troncato (max_tokens) o da testo libero."""
    lower = text.lower()
    mode_key = re.search(r'"mode"\s*:\s*"(chat|ask|act|plan)"', lower)
    if mode_key:
        salvaged: Dict[str, Any] = {"mode": mode_key.group(1)}
        web_key = re.search(r'"web_search_needed"\s*:\s*(true|false)', lower)
        salvaged["web_search_needed"] = web_key.group(1) == "true" if web_key else mode_key.group(1) == "ask"
        query_key = re.search(r'"web_search_query"\s*:\s*"([^"]+)"', text)
        if query_key:
            salvaged["web_search_query"] = query_key.group(1)
        image_key = re.search(r'"image_only"\s*:\s*(true|false)', lower)
        if image_key:
            salvaged["image_only"] = image_key.group(1) == "true"
        effort_key = re.search(r'"effort"\s*:\s*"(quick|long)"', lower)
        if effort_key:
            salvaged["effort"] = effort_key.group(1)
        difficulty_key = re.search(r'"difficulty"\s*:\s*"(easy|normal|hard)"', lower)
        if difficulty_key:
            salvaged["difficulty"] = difficulty_key.group(1)
        intent_key = re.search(r'"intent"\s*:\s*"(automation|plan)"', lower)
        if intent_key:
            salvaged["intent"] = intent_key.group(1)
        # Solo una lista chiusa: un elenco troncato non è una scelta (nessuna decisione = tutti i tool)
        groups_key = re.search(r'"tool_groups"\s*:\s*(\[[^\]]*\])', text)
        if groups_key:
            try:
                salvaged["tool_groups"] = json.loads(groups_key.group(1))
            except ValueError:
                pass
        return salvaged
    mode_word = re.search(r'\b(chat|ask|act|plan)\b', lower)
    if mode_word:
        return {"mode": mode_word.group(1), "web_search_needed": mode_word.group(1) == "ask"}
    return {}
