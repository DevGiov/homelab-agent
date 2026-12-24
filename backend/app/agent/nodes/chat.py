from app.agent import llm_calls
from app.agent.agent_loop import user_message_for_llm_error
from app.agent.agent_prompts import current_time
from app.agent.identity import opening
from app.agent.state import AgentState
from app.agent.turn_reasoning import TurnReasoning
from app.core.text_utils import clean_synthesis_content
from app.llm import roles
from app.security import flows


def chat_graph_node(state: AgentState) -> AgentState:
    """Subgraph for free conversation & fast queries with direct LLM response (non-agentic, 0 tools)."""
    task = state.get("task", "")
    memory_context = state.get("memory_context") or ""

    model = state.get("model")
    prefetch_data = state.get("web_prefetch_data")

    from app.registry.search_security import UNTRUSTED_CONTEXT_POLICY, wrap_untrusted_web_evidence

    system_prompt = (
        f"{opening('mode: CHAT')}"
        "In your other modes you use the connected tools: you act on the user's services, analyse images and charts, search the web, run code in a sandbox and keep scheduled automations ('Automazioni' in the UI). If asked who you are or what you can do, say so in your own words.\n"
        "You have no tools in this mode: answer directly in conversational natural language, using your knowledge, the image if there is one, and the web prefetch data if provided.\n"
        f"{UNTRUSTED_CONTEXT_POLICY}"
    )

    prompt_sections = []
    if memory_context:
        prompt_sections.append(f"Contesto memoria conversazionale:\n{memory_context}")
    prompt_sections.append(f"Data e ora correnti: {current_time()}")

    if prefetch_data and prefetch_data.get("summary_text"):
        wrapped_evidence = wrap_untrusted_web_evidence(
            query=prefetch_data.get("query", task),
            formatted_content=prefetch_data.get("summary_text", ""),
            sources=prefetch_data.get("sources", [])
        )
        prompt_sections.append(wrapped_evidence)

    prompt_sections.append(f"Richiesta Utente: '{task}'")
    user_prompt = "\n\n".join(prompt_sections)

    ans_res = llm_calls.call_llm(user_prompt, system_prompt=system_prompt, max_tokens=4096, thinking=TurnReasoning.from_state(state, "chat").answer(), model=model, stream_mode="all", reasoning_phase="Elaborazione Risposta", images=state.get("images"),
                                tag=flows.join(state.get("tag")), role=roles.ANSWER)
    error = None
    if isinstance(ans_res, dict) and ans_res.get("error"):
        # Una richiesta solo visiva non passa dal loop: la stessa frase, altrimenti la chat resta vuota
        error = str(ans_res["error"])
        ans = user_message_for_llm_error(error, ans_res.get("error_kind"), ans_res.get("partial_content", ""))
        reasoning = ans_res.get("reasoning_content", "") or ""
    else:
        raw_ans = ans_res.get("content", "") if isinstance(ans_res, dict) else (ans_res or "")
        reasoning = ans_res.get("reasoning_content", "") if isinstance(ans_res, dict) else ""
        ans = clean_synthesis_content(raw_ans) or raw_ans

    plan = {"mode": "chat", "tool_needed": False, "direct_answer": ans, "execution_log": []}
    return {
        "plan": plan,
        "execution_trace": [],
        "final_response": ans,
        "reasoning_content": reasoning,
        "error": error,
    }
