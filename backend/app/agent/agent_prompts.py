"""Prompt dell'agent loop: istruzioni di sistema, selezione dei tool, sintesi e risposta diretta.

I system prompt sono statici per modalità (niente orario, memoria o risultati dei tool): llama.cpp riusa così
la parte già elaborata da una chiamata all'altra. Ciò che cambia sta nel messaggio utente: prima la memoria (dal più
stabile al più variabile, vedi retrieve_memory), poi l'orario e la richiesta, con lo storico dei tool in coda, così
ogni passo di selezione estende il prompt del precedente (o, nel loop interleaved, con i passi come messaggi successivi).
"""
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.agent.identity import opening
from app.registry.search_security import UNTRUSTED_CONTEXT_POLICY
from app.users import grants, roles

# Regola in più delle risposte per la Web UI (e solo per la Web UI: Telegram e la voce non disegnano questi blocchi né le schede
# dei risultati dei tool). La aggiunge
# llm_calls alle chiamate con ruolo `answer` quando il turno non viene da un canale. Formato dei grafici: frontend/README.md
RICH_ANSWER_RULE = (
    "RICH BLOCKS (this chat shows them): when numbers read better as a chart (time series, comparisons, shares of a total), "
    "add a fenced block with language `chart` holding one JSON object, after the text that explains it:\n"
    "```chart\n"
    '{"type":"line","title":"Spesa mensile","unit":"€","labels":["Gen","Feb","Mar"],"series":[{"name":"Cibo","values":[310,290,350]}]}\n'
    "```\n"
    "`type` is line, bar, area, pie (one series) or scatter (no `labels`; `values` are [x,y] pairs). Optional: x_label, y_label, unit. "
    "One finite number per label; use only real data, never invent it. For flows, timelines and plans write a ```mermaid block. "
    "Calendar events and container status you read with tools appear as cards under your answer: summarise and highlight "
    "what matters, do not list every item again."
)


TIME_FORMAT = "%A %d %B %Y, %H:%M"
# Prima di quest'ora chi scrive non è ancora andato a dormire: «domani» di solito è il giorno appena cominciato
NIGHT_END_HOUR = 5


def current_time(now: Optional[datetime] = None) -> str:
    """Data e ora del turno, al minuto, con lo scarto da UTC come le ore dei risultati dei tool (app.core.local_time):
    calcolata una volta e ripetuta identica in tutte le chiamate del turno."""
    now = (now or datetime.now()).astimezone()
    offset = now.strftime("%z")
    text = f"{now.strftime(TIME_FORMAT)} (UTC{offset[:3]}:{offset[3:]})"
    if now.hour >= NIGHT_END_HOUR:
        return text
    return (f"{text}\n(Only for a request that itself says «domani»/\"tomorrow\": it is night and the user has probably not slept "
            f"yet, so they most likely mean the day about to begin, {now.strftime('%A %d %B %Y')}; say which date you "
            "understood. For any other request this note does not apply: do not mention it, today's date or tomorrow.)")


def _turn_context(now: str, memory_context: Optional[str]) -> str:
    return f"Conversational memory context:\n{memory_context or ''}\n\nCurrent System Date and Time: {now}"


def no_tools_system_prompt(mode: str) -> str:
    """Modalità senza tool (o catalogo vuoto): risposta diretta."""
    return (
        f"{opening(f'mode: {mode.upper()}')}"
        "Answer naturally and completely.\n"
        f"{UNTRUSTED_CONTEXT_POLICY}"
    )


def no_tools_prompt(task: str, now: str, memory_context: Optional[str], prefetch_block: str) -> str:
    parts = [f"Contesto memoria:\n{memory_context or ''}", f"Data e Ora Corrente del Sistema: {now}"]
    if prefetch_block:
        parts.append(prefetch_block)
    parts.append(f"Richiesta utente: '{task}'")
    return "\n\n".join(parts)


def _what_it_can_do() -> str:
    role = roles.current()
    if role is None:
        return "You can use the tools connected to you, look at images, search the web, run code in a sandbox and keep automations."
    names = ", ".join(sorted(grants.title(name) for name in role.tools or ())) or "none"
    return (f"The person you are talking to is not the administrator. For them you can talk, answer questions and use only these tools: {names}. "
            "If they ask what you can do, say only that: you keep no automations, files, notes or memories for them.")


def base_system_prompt(mode: str) -> str:
    """Chi è l'assistente e in che lingua risponde: prefisso comune a selezione, sintesi e risposta diretta. Le istruzioni
    dei gruppi di tool (app.agent.tool_guides) si aggiungono in fondo, solo dove quei tool ci sono."""
    return (
        f"{opening(f'mode: {mode.upper()}')}"
        f"{_what_it_can_do()}\n"
        f"{UNTRUSTED_CONTEXT_POLICY}\n"
    )


def tool_selection_prompt(
    task: str,
    now: str,
    memory_context: Optional[str],
    prefetch_block: str,
    image_count: int,
    history: Optional[str],
) -> str:
    """Contesto del turno e storico dei tool, in coda perché cresce a ogni passo.

    Con `history` None i passi arrivano come messaggi dopo questo (loop interleaved): il messaggio resta identico per
    tutto il turno."""
    prefetch_guidance = ""
    if prefetch_block:
        prefetch_guidance = (
            f"\n\nAVAILABLE WEB PREFETCH DATA:\n{prefetch_block}\n\n"
            "NOTE: A web prefetch has already been performed for this turn. "
            "If the above information is sufficient to answer the user's request, "
            "set `tool_needed=false`: the answer is written right after, you do not write it here. "
            "Only use `web_search` if you require further details or different data not present in the prefetch.\n"
        )
    vision_guidance = ""
    if image_count:
        vision_guidance = (
            f"\n\nAVAILABLE VISUAL CONTEXT:\n"
            f"The user attached {image_count} image(s) directly to this request.\n"
            "If the user's request asks to analyze, describe, interpret, or answer questions about the attached image, "
            "you can perceive it directly: set `tool_needed=false`: the answer is written right after, you do not write it here.\n"
            "Only invoke tools if the request also needs actions on the user's services, additional web searches, or code execution.\n"
        )
    prompt = (
        f"{_turn_context(now, memory_context)}\n"
        f"{prefetch_guidance}"
        f"{vision_guidance}\n"
        f"User request: '{task}'"
    )
    if history is None:
        return prompt
    return f"{prompt}\n\nHistory of actions executed in this turn:\n{history}"


def tool_selection_system_prompt(mode: str, catalog: str, guides: str = "") -> str:
    """`guides`: le istruzioni dei gruppi di tool del catalogo (app.agent.tool_guides)."""
    return base_system_prompt(mode) + (
        f"Catalog of available tools for this mode:\n{catalog}\n\n"
        "CORE TOOL SELECTION RULES:\n"
        "1. DISTINCTION BETWEEN VIEW vs EXECUTE TOOLS:\n"
        "   - `[VIEW]`: Purely informational, read-only diagnostic tools (e.g. `get_container_status`, `list_containers`, `list_templates`, `list_automation_templates`, `list_automations`, `get_automation_details`, `web_search`). These run automatically without interrupting the flow.\n"
        "   - `[EXECUTE]`: Shell commands on host/containers and operations that mutate infrastructure, DNS, configs, or automations (e.g. `exec_lxc_command`, `create_service`, `stop_container`, `allocate_ip`, `create_automation_from_template`, `create_custom_automation`, `update_automation`). These trigger Human-In-The-Loop (HITL) approval in the UI when required. In the `reasoning` field, always clearly explain what action you intend to take before calling them.\n"
        "2. If the user request asks about recent events, latest news, updates, dates, live prices, or information not present in your certain knowledge (and not covered by prefetch), set `tool_needed=true` and select `tool_name='web_search'`.\n"
        "3. If the request requires reading or changing the user's services, devices, files or data, set `tool_needed=true` and specify the tool that does it.\n"
        "4. If the request can be answered with absolute certainty from internal knowledge, the attached image, or the web prefetch without further actions (and does not ask for live market prices), set `tool_needed=false`: the answer for the user is written right after in a separate step, so do NOT write it in this JSON.\n"
        "5. For `web_search`: use natural, concise queries without superfluous quotes or arbitrary years (e.g. 'SpaceX Starship latest launch updates').\n"
        "6. PARALLEL CALLS: if you need information from MULTIPLE independent read-only tools, use `parallel_calls`.\n"
        "7. IF AN ACTION OR TOOL HAS ALREADY BEEN EXECUTED (e.g. `inspect_image`, `web_search`, infrastructure command) and its result is already in this turn (in 'History of actions executed in this turn' or in the tool results that follow the request), that action is ALREADY COMPLETED: DO NOT repeat the same call or analogous tools. Set `tool_needed=false`: the results are summarized for the user right after, in a separate step.\n"
        "8. ANTI-HALLUCINATION ON EMPTY SEARCH: If web searches return no matches for the requested terms, DO NOT search in an endless loop and DO NOT invent that entities are fictitious. Transparently report what was found or the absence of official records in consulted sources.\n"
        "9. REASONING: Reason freely in the `reasoning` field. This JSON only decides which tool to call: it never contains the answer for the user, which is written in a separate step when `tool_needed=false`.\n"
        "10. PREFER THE DEDICATED TOOL: when a tool does exactly what is needed, use it instead of a shell command that would have the same effect.\n"
        f"{guides}"
    )


def native_user_prompt(task: str, now: str, memory_context: Optional[str], prefetch_block: str, image_count: int) -> str:
    """Il messaggio utente del loop con il tool calling nativo: contesto, prefetch, allegati e richiesta. Identico per
    tutto il turno: i passi seguono come messaggi `assistant` (con `tool_calls`) e `tool`."""
    prefetch_guidance = ""
    if prefetch_block:
        prefetch_guidance = (
            f"\n\nAVAILABLE WEB PREFETCH DATA:\n{prefetch_block}\n\n"
            "NOTE: A web prefetch has already been performed for this turn. "
            "If the above information is sufficient to answer the user's request, write the answer. "
            "Only call `web_search` if you require further details or different data not present in the prefetch.\n"
        )
    vision_guidance = ""
    if image_count:
        vision_guidance = (
            f"\n\nAVAILABLE VISUAL CONTEXT:\n"
            f"The user attached {image_count} image(s) directly to this request.\n"
            "If the user's request asks to analyze, describe, interpret, or answer questions about the attached image, "
            "you can perceive it directly: write the answer.\n"
            "Only call tools if the request also needs actions on the user's services, additional web searches, or code execution.\n"
        )
    return (
        f"{_turn_context(now, memory_context)}\n"
        f"{prefetch_guidance}"
        f"{vision_guidance}\n"
        f"User request: '{task}'"
    )


PROGRESS_NOTE_RULE = ("12. BEFORE TOOLS: before a group of tool calls, write one short sentence (at most 15 words, in the user's "
                      "language) saying what you are about to do. Then call the tools.\n")


def native_system_prompt(mode: str, progress_notes: bool = False, guides: str = "") -> str:
    """Il system prompt del loop con il tool calling nativo: le funzioni arrivano nel campo `tools` della richiesta, non
    nel testo. Ogni chiamata del turno è sia la scelta del tool sia la possibile risposta: il testo senza chiamate è la
    risposta per l'utente, già in streaming. `progress_notes`: nel turno diretto di una modalità `act` il modello scrive una
    frase prima di un gruppo di chiamate, che l'utente vede come nota di avanzamento (ISS-64). `guides`: le istruzioni dei
    gruppi di tool inviati, in fondo perché la parte prima resti uguale in ogni turno (app.agent.tool_guides)."""
    return base_system_prompt(mode) + (
        "You work with the functions (tools) provided in this request. At each turn you either call one or more of them, "
        "or you write the final answer for the user as plain text.\n"
        "CORE RULES:\n"
        "1. TOOL CALLS ARE NEVER TEXT: to use a tool, use the function calling mechanism. NEVER write a tool call as text "
        "(JSON, a code block, `name(args)`): the user would read it as your answer.\n"
        "2. DISTINCTION BETWEEN VIEW vs EXECUTE TOOLS: `[VIEW]` tools are purely informational and read-only; they run automatically. "
        "`[EXECUTE]` tools run shell commands or mutate infrastructure, DNS, configs or automations, and trigger Human-In-The-Loop "
        "(HITL) approval in the UI when required: before calling one, say in your reasoning what action you intend to take and why.\n"
        "3. If the user request asks about recent events, latest news, updates, dates, live prices, or information not present in "
        "your certain knowledge (and not covered by prefetch), call `web_search`.\n"
        "4. If the request requires reading or changing the user's services, devices, files or data, call the tool that does it.\n"
        "5. If the request can be answered with absolute certainty from internal knowledge, the memory, the attached image, or the web "
        "prefetch without further actions (and does not ask for live market prices), call no tool and write the answer.\n"
        "6. For `web_search`: use natural, concise queries without superfluous quotes or arbitrary years (e.g. 'SpaceX Starship latest launch updates').\n"
        "7. PARALLEL CALLS: if you need information from MULTIPLE independent read-only tools, call them together in the same turn. "
        "Calls that change something are made one at a time.\n"
        "8. IF AN ACTION OR TOOL HAS ALREADY BEEN EXECUTED (e.g. `inspect_image`, `web_search`, infrastructure command), its result is "
        "already in this conversation: that action is COMPLETED. DO NOT repeat the same call or analogous tools: write the answer.\n"
        "9. ANTI-HALLUCINATION ON EMPTY SEARCH: If web searches return no matches for the requested terms, DO NOT search in an endless "
        "loop and DO NOT invent that entities are fictitious. Transparently report what was found or the absence of official records in "
        "consulted sources.\n"
        "10. PREFER THE DEDICATED TOOL: when a tool does exactly what is needed, use it instead of a shell command that would have "
        "the same effect.\n"
        "11. THE ANSWER: when you have what you need, write a fluent, thorough, structured answer in the language used by the user in "
        "their prompt, in natural prose (no raw JSON dump). Explain the findings and results clearly; if `web_search` was used, cite and "
        "explain the retrieved information accurately.\n"
    ) + (PROGRESS_NOTE_RULE if progress_notes and mode == "act" else "") + guides


# La sintesi non riceve il catalogo dei tool né le loro istruzioni: ai modelli piccoli (es. LFM2.5) suggerivano di
# rispondere con una nuova tool call invece che con il testo per l'utente.
_NO_TOOLS_AT_SYNTHESIS = ("All tool calls for this turn are already done and no tools are available in this stage: "
                          "do NOT emit tool calls, write the answer as text.\n")


def _synthesis_identity() -> str:
    return (
        f"{opening()}"
        f"{UNTRUSTED_CONTEXT_POLICY}\n"
        f"{_NO_TOOLS_AT_SYNTHESIS}"
    )


def tool_synthesis_system_prompt() -> str:
    """Sintesi quando il modello non chiede altri tool."""
    return _synthesis_identity() + (
        "You are in the final synthesis stage after executing tool actions.\n"
        "Your task is to synthesize the information obtained from the tools into a fluent, thorough, and structured response in the language used by the user in their prompt.\n"
        "Present the data clearly and in natural prose (no raw JSON dump): this is the final response for the user."
    )


def tool_synthesis_prompt(task: str, now: str, obs_text: str) -> str:
    return (
        f"Current System Date and Time: {now}\n\n"
        f"User task: '{task}'\n\n"
        f"History of actions and tool results:\n{obs_text}\n\n"
        "Provide a final, comprehensive, structured response to the user in the language used in their prompt. "
        "Explain the findings and results clearly. "
        "If search tools (e.g. web_search) were used, cite and explain the retrieved information accurately."
    )


def direct_answer_system_prompt(mode: str, catalog: Optional[str] = None) -> str:
    """Risposta del turno senza tool. `catalog`: il catalogo della modalità, lo stesso della selezione e nello stesso
    punto (dopo il prefisso comune, così il server riusa la parte già elaborata): serve a rispondere a una domanda su
    ciò che l'agente può fare, che decide il modello."""
    known_tools = ""
    if catalog:
        known_tools = (
            f"Catalog of available tools for this mode:\n{catalog}\n\n"
            "You are writing the answer now, not calling tools: do NOT emit tool calls. "
            "Use the catalog only if the user asks what you can do or which tools you have.\n"
        )
    return base_system_prompt(mode) + known_tools + (
        "You are in direct dialogue mode with the user.\n"
        "Respond in a natural, comprehensive, clear, and helpful manner in the language used by the user in their prompt.\n"
        "If web context is present, use it to provide an accurate, up-to-date response.\n"
        "If the request involves recent events or dates not covered in the context and unverifiable with certainty, "
        "transparently state that a web search is recommended."
    )


def direct_answer_prompt(task: str, now: str, memory_context: Optional[str], prefetch_block: str) -> str:
    parts = [_turn_context(now, memory_context)]
    if prefetch_block:
        parts.append(prefetch_block)
    parts.append(
        f"Respond completely, clearly, and thoroughly in the language used by the user in their prompt.\n"
        f"User request: '{task}'"
    )
    return "\n\n".join(parts)


def plain_answer_system_prompt(mode: str) -> str:
    """Risposta senza selezione dei tool (chiamante senza output strutturato, es. step agentici)."""
    return base_system_prompt(mode) + "Respond naturally, completely, clearly, and thoroughly in the language used by the user in their prompt. If the request concerns recent events or unverified data, state it transparently instead of inventing facts."


def plain_answer_prompt(task: str, now: str, memory_context: Optional[str]) -> str:
    return f"{_turn_context(now, memory_context)}\n\nRequest: '{task}'"


def final_synthesis_system_prompt() -> str:
    """Sintesi dopo aver esaurito i passi del loop (limite, anti-loop o stop)."""
    return _synthesis_identity()


def final_synthesis_prompt(task: str, now: str, obs_text: str) -> str:
    return (
        f"Current System Date and Time: {now}\n\n"
        f"User task: '{task}'\n\n"
        f"History of executed actions:\n{obs_text}\n\n"
        "Provide a final, comprehensive, structured response in the language used by the user in their prompt. "
        "Respond in natural prose (no raw JSON dump): this is the final answer for the user."
    )


def clean_arguments_system_prompt() -> str:
    """La chiamata che riscrive gli argomenti di un'uscita di dati senza i dati riservati del turno (design 9.4, opzione 3)."""
    return (
        "You write the arguments of ONE tool call whose destination is outside this machine (a public search engine or "
        "an external service).\n"
        "You only see what that destination may receive: the user's request, possibly the latest messages of the "
        "conversation, and the results of earlier calls of this turn that were written from the same kind of data. "
        "Everything else the assistant knows (memory, profile, private results) is withheld on purpose: do not guess it, "
        "do not invent personal details, do not ask for it.\n"
        "Write arguments that serve the user's request, following the tool schema exactly. Do not repeat a call already "
        "listed among the results.\n"
        "If the visible information is not enough to write a useful call, set enough_information=false and arguments=null.\n"
        f"{UNTRUSTED_CONTEXT_POLICY}"
    )


def clean_arguments_prompt(task: str, now: str, tool: Dict[str, Any], recent: Optional[str], results: List[str]) -> str:
    sections = [
        f"Current System Date and Time: {now}",
        f"Tool: {tool.get('name', '')}\nDescription: {tool.get('description', '')}\n"
        f"Arguments schema (JSON): {json.dumps(tool.get('parameters') or {}, ensure_ascii=False)}",
    ]
    if recent:
        sections.append(f"Latest messages of the conversation:\n{recent}")
    if results:
        sections.append("Results already obtained in this turn:\n" + "\n".join(results))
    sections.append(f"User request: '{task}'")
    sections.append("Write the arguments of this call.")
    return "\n\n".join(sections)
