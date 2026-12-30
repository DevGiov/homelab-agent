import json
import logging
import threading
from typing import Any

from app.agent import answer_repair, background_gate
from app.agent.procedure_distillation import distill
from app.agent.state import AgentState
from app.agent.stream_session import current_session_var, turn_stopped
from app.channels.base import VOICE
from app.llm import providers
from app.memory import chat_modes
from app.memory.episodes import remember_episode
from app.security import flows

logger = logging.getLogger("graph")

# La risposta di un turno fermato prima di aver scritto qualcosa, e la nota che lo stop lascia nella conversazione
INTERRUPTED_NOTE = "[Esecuzione interrotta dall'utente]"
# Quanto il thread della memoria aspetta che la risposta sia stata consegnata prima di partire comunque
DELIVERY_WAIT_SECONDS = 120.0


def _format_tool_result(tool_name: str, result: Any) -> str:
    if isinstance(result, dict) and "error" in result:
        return f"❌ **Errore nell'esecuzione del tool `{tool_name}`**:\n```\n{result['error']}\n```"

    raw_data = result
    if isinstance(result, dict) and "content" in result and isinstance(result["content"], list):
        text_parts = []
        for item in result["content"]:
            if isinstance(item, dict) and item.get("type") == "text":
                text_parts.append(item.get("text", ""))
        if text_parts:
            raw_text = "\n".join(text_parts)
            try:
                raw_data = json.loads(raw_text)
            except Exception:
                raw_data = raw_text

    if isinstance(raw_data, str):
        try:
            raw_data = json.loads(raw_data)
        except Exception:
            pass

    if "list_containers" in str(tool_name) and isinstance(raw_data, list):
        lines = [
            f"**Esito elaborazione tool**: `{tool_name}`\n",
            "Ecco l'elenco dei container LXC rilevati sul server Proxmox:\n",
            "| VMID | Nome | Stato | CPU (Cores) | RAM Allocata | Tipo |",
            "| :--- | :--- | :---: | :---: | :---: | :---: |"
        ]
        for c in sorted(raw_data, key=lambda x: int(x.get("vmid", 0)) if str(x.get("vmid", "0")).isdigit() else 0):
            vmid = c.get("vmid", "N/A")
            name = c.get("name", "Unnamed")
            status = str(c.get("status", "")).lower()
            status_icon = "🟢 `running`" if status == "running" else ("🔴 `stopped`" if status == "stopped" else f"`{status}`")
            cpus = c.get("cpus", "-")
            maxmem = c.get("maxmem", 0)
            mem_mb = int(maxmem / (1024 * 1024)) if isinstance(maxmem, (int, float)) and maxmem > 0 else "-"
            c_type = c.get("type", "lxc")
            lines.append(f"| **{vmid}** | {name} | {status_icon} | {cpus} | {mem_mb} MB | {c_type} |")
        return "\n".join(lines)

    if "list_templates" in str(tool_name) and isinstance(raw_data, list):
        lines = [
            f"**Esito elaborazione tool**: `{tool_name}`\n",
            "Ecco i template di servizio disponibili:\n"
        ]
        for t in raw_data:
            if isinstance(t, dict):
                key = t.get("key", "")
                desc = t.get("description", "")
                vmid = t.get("source_vmid", "")
                tags = ", ".join(t.get("tags", [])) if isinstance(t.get("tags"), list) else str(t.get("tags", ""))
                lines.append(f"- **{key}** (VMID `{vmid}`): {desc} *(Tags: {tags})*")
            else:
                lines.append(f"- {t}")
        return "\n".join(lines)

    if isinstance(raw_data, (dict, list)):
        pretty = json.dumps(raw_data, indent=2, ensure_ascii=False)
        return f"**Esito elaborazione tool**: `{tool_name}`\n\n```json\n{pretty}\n```"

    return f"**Esito elaborazione tool**: `{tool_name}`\n\n{raw_data}"


def remember_turn(state: AgentState, task: str, thread_id: str, learn: bool = True) -> None:
    """Salva l'episodio di esecuzione del turno e, con `learn`, l'eventuale procedura che insegna, come proposta. Non
    bloccante: un errore si registra e basta. Di una conversazione isolata (anche di un suo task) non si salva nulla."""
    try:
        if chat_modes.of_thread(thread_id).isolated:
            return
        turn_tag = flows.join(state.get("tag"))
        if remember_episode(task, state["mode"], state["execution_trace"], thread_id, sensitivity=turn_tag.label.key):
            logger.info(f"Memoria: episodio di esecuzione salvato dal thread '{thread_id}'")
            if learn and distill(task, state["execution_trace"], thread_id, model=state.get("model"), tag=turn_tag):
                logger.info(f"Memoria: procedura proposta dall'esecuzione nel thread '{thread_id}'")
    except Exception as e:
        logger.warning(f"Salvataggio dell'episodio non riuscito (non bloccante): {e}")


def _remember_after_delivery(state: AgentState, task: str, thread_id: str) -> None:
    """L'episodio e la procedura (una chiamata al modello, `distill`) si salvano in un thread a parte, come il titolo, dopo
    che la risposta è stata consegnata: il turno non aspetta la memoria (ISS-47). Il thread parte appena la sessione ha
    consegnato `final`, `error` o la sentinella; senza sessione (turno sincrono nei test) parte subito. Il salvataggio
    vero aspetta poi che nessun turno stia streamando (`background_gate`)."""
    sess = current_session_var.get()
    provider = providers.turn_provider_var.get()
    snapshot = dict(state)
    # Un turno fermato resta un episodio, ma non chiama il modello per ricavarne una procedura da un lavoro a metà
    learn = not turn_stopped()

    def work():
        if sess is not None:
            sess.delivered.wait(DELIVERY_WAIT_SECONDS)
        # Dopo la consegna il salvataggio passa dal gate: parte quando nessun turno sta streamando, uno alla volta.
        # Il thread del gate non è quello del turno: il provider va rimesso nel lavoro, la sessione no (le chiamate della
        # memoria non devono scrivere sullo stream di un turno già finito). Il thread resta vivo fino alla fine del
        # lavoro: chi lo aspetta (`remember-turn`) vede l'episodio già salvato.
        done = threading.Event()

        def remember():
            try:
                providers.turn_provider_var.set(provider)
                remember_turn(snapshot, task, thread_id, learn)
            finally:
                done.set()

        background_gate.run_when_idle(remember, name="remember-turn")
        done.wait()

    threading.Thread(target=work, name="remember-turn", daemon=True).start()


def respond_node(state: AgentState) -> AgentState:
    """Formats final response if not already set and, for act/plan turns that ran tools, saves the execution episode
    and any procedure it teaches, as a proposal. The message itself is saved by the caller in thread_store; its facts
    reach long-term memory later, through consolidation (app.agent.memory_consolidation)."""
    # L'episodio di un task appartiene alla conversazione da cui è nato
    thread_id = state.get("context_thread_id") or state.get("thread_id") or "default_thread"
    task = state.get("task", "")

    formatted = state.get("final_response")
    if not formatted and turn_stopped():
        formatted = INTERRUPTED_NOTE
    elif not formatted:
        plan = state.get("plan", {})
        mode = state.get("mode", "chat")

        if plan.get("tool_needed"):
            tool_name = plan.get("tool_name")
            result = state.get("tool_result")
            formatted_result = _format_tool_result(str(tool_name), result)
            formatted = f"[Mode: {mode.upper()}]\n{formatted_result}"
        else:
            direct_ans = plan.get("direct_answer", "")
            formatted = f"[Mode: {mode.upper()}]\n{direct_ans}"

    incognito = state.get("incognito", False)

    # Caratteri di un'altra scrittura nella risposta scritta: a voce non si corregge (il risultato di un lavoro chiesto in una
    # chiamata però si legge nella chat), e nemmeno ciò che non è una risposta
    if (state.get("channel") != VOICE or state.get("task_id")) and not (state.get("error") or state.get("approval_required") or turn_stopped()):
        formatted = answer_repair.repair(formatted, request=task, sources=answer_repair.sources_of(state),
                                         tag=flows.join(state.get("tag")), model=state.get("model"))
        state = {**state, "final_response": formatted}

    if not incognito:
        # Un turno sospeso su un'approvazione diventa un episodio quando finisce. Il turno che crea un task ha modalità
        # `task` e non ha eseguito nulla: l'episodio lo salva il task
        if state.get("mode") in ("act", "plan") and state.get("execution_trace") and not state.get("approval_required"):
            _remember_after_delivery(state, task, thread_id)
    else:
        logger.info(f"Modalità Incognito attiva per thread '{thread_id}': episodio non salvato.")

    return {
        "final_response": formatted,
        "error": state.get("error"),
        "web_prefetch_data": state.get("web_prefetch_data"),
        "web_prefetch_metadata": state.get("web_prefetch_metadata"),
        "approval_required": state.get("approval_required"),
        "request_id": state.get("request_id"),
        "approval_prompt": state.get("approval_prompt"),
        "command_preview": state.get("command_preview"),
        "command_prefix": state.get("command_prefix"),
        "risk_reason": state.get("risk_reason"),
        "expires_at": state.get("expires_at"),
        "auto_review": state.get("auto_review"),
        "security_mode": state.get("security_mode") or "auto",
        "tag": flows.join(state.get("tag")).to_dict(),
    }
