import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.agent import llm_calls
from app.agent import mode_router as router
from app.agent.agent_loop import user_message_for_llm_error
from app.agent.agent_prompts import current_time
from app.agent.mode_policy import get_mode_policy
from app.agent.nodes.act import execute_plan_node
from app.agent.state import AgentState
from app.agent.stream_session import turn_stopped
from app.agent.turn_reasoning import TurnReasoning
from app.llm import roles
from app.memory import chat_modes
from app.security import flows
from app.security.flows import Tag

logger = logging.getLogger("graph")


def _plan_tools() -> List[Dict[str, Any]]:
    """Il piano viene eseguito con il catalogo di act."""
    from app.registry.manager import get_registry_manager

    return chat_modes.offered_tools(get_registry_manager().get_tools_for_mode(get_mode_policy("act").allowed_registries))


def plan_system_prompt() -> str:
    """Stesura del piano: con il catalogo, così il ragionamento ad alto budget pianifica con i tool che verranno eseguiti."""
    from app.agent.tool_catalog import format_catalog_for_prompt
    from app.registry.search_security import UNTRUSTED_CONTEXT_POLICY

    return (
        "You are the Homelab AI Management Agent (mode: PLAN).\n"
        "Language Directive: English is your internal instruction language. ALWAYS detect and respond in the language used by the user in their message (e.g. if the user writes in Italian, respond in natural and fluent Italian; if in English, respond in English), unless explicitly instructed otherwise.\n"
        "Generate a numbered step-by-step action plan (maximum 5 steps) specifically tailored to fulfill the user's request.\n"
        "Each step is one call to a tool of this catalog: name the tool with its exact name and say which arguments it needs.\n"
        f"Catalog of available tools:\n{format_catalog_for_prompt(_plan_tools())}\n\n"
        f"{UNTRUSTED_CONTEXT_POLICY}\n"
        "Reply ONLY with the numbered list of execution steps."
    )


def draft_plan(user_prompt: str, system_prompt: str, model: Optional[str] = None,
               reasoning: Optional[TurnReasoning] = None, images: Optional[List[str]] = None, stream_mode: str = "all",
               *, tag: Tag) -> Dict[str, Any]:
    """Piano in testo, al livello di ragionamento `plan`: è la fase che ragiona di più. `reasoning`: gli ingressi del
    turno (difficoltà e scelta dell'utente); senza, il livello di partenza."""
    return llm_calls.call_llm(user_prompt, system_prompt=system_prompt, max_tokens=4096, temperature=0.2,
                              thinking=(reasoning or TurnReasoning(mode="plan")).plan(), model=model,
                              stream_mode=stream_mode, reasoning_phase="Pianificazione Strategica", images=images, tag=tag, role=roles.PLAN)


def generate_plan_structure(task: str, user_prompt: str, plan_text: Optional[str] = None,
                            model: Optional[str] = None, *, tag: Tag) -> Optional[Dict[str, Any]]:
    """Piano strutturato (passi con tool del catalogo, argomenti e dipendenze), o None se il modello non ne produce
    uno valido: in quel caso il piano resta solo testuale e l'esecuzione passa all'agent loop.

    Con `plan_text` (il piano steso con il ragionamento) la chiamata lo traduce invece di ripianificare: il piano
    eseguito è quello che l'utente ha letto.
    """
    from app.agent.tool_catalog import format_catalog_for_prompt
    from app.registry.search_security import UNTRUSTED_CONTEXT_POLICY

    tools = _plan_tools()
    if plan_text:
        instruction = (f"Convert the drafted plan at the end of the user message into a structured JSON plan for the user task: '{task}'.\n"
                       "Keep its steps and their order, one step per tool call; fix a tool name only to match the catalog.\n")
        user_prompt = f"{user_prompt}\n\nDrafted plan:\n{plan_text}"
    else:
        instruction = f"Generate a structured JSON plan for the following user task: '{task}'.\n"
    json_prompt = (
        instruction +
        f"{UNTRUSTED_CONTEXT_POLICY}\n"
        "Use ONLY tools from this catalog, with their exact names:\n"
        f"{format_catalog_for_prompt(tools)}\n\n"
        "Reply EXCLUSIVELY with valid JSON matching this schema:\n"
        "{\n"
        "  \"steps\": [\n"
        "    {\n"
        "      \"id\": 1,\n"
        "      \"description\": \"Step description\",\n"
        "      \"tool\": \"exact_tool_name\",\n"
        "      \"args\": {},\n"
        "      \"depends_on\": null,\n"
        "      \"output_var\": \"variable_name\"\n"
        "    }\n"
        "  ]\n"
        "}\n"
        "args holds only the parameters listed for that tool in the catalog ({} when it has none or they come from earlier steps)."
    )
    # Grammatica: solo nomi del catalogo e un unico oggetto, senza ragionamento (consumava i token prima del JSON)
    schema = {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "description": {"type": "string"},
                        "tool": {"type": "string", "enum": [t["name"] for t in tools]},
                        "args": {"type": "object"},
                        "depends_on": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                        "output_var": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    },
                    "required": ["id", "description", "tool", "args", "depends_on", "output_var"],
                },
            }
        },
        "required": ["steps"],
    }
    res = llm_calls.call_llm(user_prompt, system_prompt=json_prompt, max_tokens=2048, temperature=0.1,
                             model=model, stream_mode="none", json_schema=schema, tag=tag, role=roles.PLAN)
    content = res.get("content", "") if isinstance(res, dict) else ""
    clean = re.sub(r"```(?:json)?", "", content).strip()
    start = clean.find("{")
    if start < 0:
        logger.warning("Piano strutturato assente nella risposta del modello")
        return None
    try:
        # Solo il primo oggetto: il modello può continuare a scrivere dopo averlo chiuso
        parsed, _ = json.JSONDecoder().raw_decode(clean[start:])
    except ValueError as e:
        logger.warning(f"Piano strutturato non valido: {e}")
        return None
    steps = parsed.get("steps") if isinstance(parsed, dict) else None
    if not isinstance(steps, list) or not steps or not all(isinstance(st, dict) and st.get("tool") for st in steps):
        logger.warning("Piano strutturato senza passi validi")
        return None
    return {"steps": steps}


def _interrupted(draft: str, reasoning: Optional[str] = None) -> AgentState:
    """Il turno fermato mentre il piano si scriveva: resta il testo scritto, senza piano da eseguire."""
    return {"plan": {"mode": "plan", "tool_needed": False, "direct_answer": draft}, "final_response": draft,
            "reasoning_content": reasoning}


def plan_graph_node(state: AgentState) -> AgentState:
    """Subgraph for detailed multi-step planning (simulation/dry-run & JSON plan generation)."""
    task = state.get("task", "")
    memory_context = state.get("memory_context") or ""
    model = state.get("model")
    prefetch_data = state.get("web_prefetch_data")

    from app.registry.search_security import UNTRUSTED_CONTEXT_POLICY, wrap_untrusted_web_evidence

    now_str = current_time()
    # L'intento (automazione o piano) lo decide il modello: il router lo scrive nella decisione del turno; se manca
    # (modalità forzata, scorciatoia, chiamata fallita) lo chiede una chiamata breve, e senza risposta il piano è normale
    intent = (state.get("route_decision") or {}).get("intent")
    if intent not in router.PLAN_INTENTS:
        intent = router.classify_plan_intent(task, model, flows.join(state.get("routing_tag") or state.get("tag")))
    if turn_stopped():
        return _interrupted("")
    is_automation_request = intent == "automation"

    if is_automation_request:
        system_prompt = (
            "You are the Homelab AI Management Agent (mode: PLAN - AUTOMATION PROPOSAL).\n"
            "Language Directive: English is your internal instruction language. ALWAYS detect and respond in the language used by the user in their message (e.g. if the user writes in Italian, respond in natural and fluent Italian; if in English, respond in English), unless explicitly instructed otherwise.\n"
            "The user wants to create, schedule, or propose an automation/loop.\n"
            "Explain your proposal clearly to the user, and include an exact ```automation_proposal fenced code block containing a valid JSON object matching this schema:\n"
            "{\n"
            '  "id": "auto_id_univoco_snake_case",\n'
            '  "name": "Nome Descrittivo Automazione",\n'
            '  "description": "Descrizione chiara del task",\n'
            '  "triggers": [{"id": "trg_1", "type": "cron", "cron_expression": "0 8 * * *"}],\n'
            '  "workflow": {\n'
            '    "initial_step_id": "step_1",\n'
            '    "steps": [\n'
            '      {\n'
            '        "step_id": "step_1",\n'
            '        "name": "Nome Step",\n'
            '        "type": "deterministic_action",\n'
            '        "action_or_tool": "nome_tool",\n'
            '        "parameters": {}\n'
            '      }\n'
            '    ]\n'
            '  },\n'
            '  "permission_policy": {\n'
            '    "allowed_tools": ["nome_tool"],\n'
            '    "allowed_registries": ["mcp", "email", "code"]\n'
            '  },\n'
            '  "budget": {\n'
            '    "max_duration_seconds": 120,\n'
            '    "max_tokens": 10000\n'
            '  }\n'
            "}\n"
            f"{UNTRUSTED_CONTEXT_POLICY}\n"
            "Inform the user that they can inspect the proposal, run a safe Dry-Run test, or activate the automation with one click."
        )
    else:
        system_prompt = plan_system_prompt()

    prompt_sections = []
    if memory_context:
        prompt_sections.append(f"Conversational memory context:\n{memory_context}")
    prompt_sections.append(f"Current System Date and Time: {now_str}")

    if prefetch_data and prefetch_data.get("summary_text"):
        wrapped_evidence = wrap_untrusted_web_evidence(
            query=prefetch_data.get("query", task),
            formatted_content=prefetch_data.get("summary_text", ""),
            sources=prefetch_data.get("sources", [])
        )
        prompt_sections.append(wrapped_evidence)

    prompt_sections.append(f"User Request: '{task}'")
    user_prompt = "\n\n".join(prompt_sections)

    turn_tag = flows.join(state.get("tag"))
    llm_plan_res = draft_plan(user_prompt, system_prompt, model=model, reasoning=TurnReasoning.from_state(state, "plan"),
                              images=state.get("images"), tag=turn_tag)
    if isinstance(llm_plan_res, dict) and llm_plan_res.get("error"):
        # Il modello non ha scritto il piano: il turno si chiude con la frase di errore, non con un piano vuoto
        error = str(llm_plan_res["error"])
        message = user_message_for_llm_error(error, llm_plan_res.get("error_kind"))
        return {"plan": {"mode": "plan", "tool_needed": False, "direct_answer": message}, "final_response": message,
                "reasoning_content": llm_plan_res.get("reasoning_content") or None, "error": error}
    llm_plan = llm_plan_res.get("content", "") if isinstance(llm_plan_res, dict) else ""
    reasoning = llm_plan_res.get("reasoning_content") if isinstance(llm_plan_res, dict) else None
    if turn_stopped():
        return _interrupted(llm_plan, reasoning)
    plan_steps = []
    if llm_plan:
        for line in llm_plan.split("\n"):
            line = line.strip()
            if line and (line[0].isdigit() or line.startswith("-") or line.startswith("*")):
                cleaned = re.sub(r'^\d+[\.\)]\s*|^[-*]\s*', '', line).strip()
                if cleaned:
                    plan_steps.append(cleaned)

    plan_structure = generate_plan_structure(task, user_prompt, plan_text=llm_plan, model=model, tag=turn_tag)
    if turn_stopped():
        return _interrupted(llm_plan, reasoning)

    if not plan_steps and plan_structure:
        plan_steps = [s.get("description", "") for s in plan_structure["steps"] if s.get("description")]

    formatted_steps_str = "\n".join(f"{i+1}. {step}" for i, step in enumerate(plan_steps))
    formatted_plan = f"Piano multi-step generato per: '{task}'\n\nPassaggi di esecuzione:\n{formatted_steps_str}"
    formatted_plan += "\n\nNota: Stato 'dry-run' completato. In attesa di conferma per l'esecuzione dei tool in sequenza."

    if is_automation_request:
        direct_answer = llm_plan or "Ho generato la proposta di automazione richiesta."
    else:
        direct_answer = "Ho generato un piano di esecuzione. Scegli se eseguirlo o modificarlo."

    plan = {
        "mode": "plan",
        "tool_needed": False,
        "direct_answer": direct_answer,
        "multi_step": True,
        "plan_steps": plan_steps,
        "plan_structure": plan_structure,
        "is_automation": is_automation_request,
    }

    if state.get("execute"):
        return execute_plan_node(state)

    return {
        "plan": plan,
        "plan_structure": plan_structure,
        "final_response": plan["direct_answer"],
        "reasoning_content": reasoning
    }
