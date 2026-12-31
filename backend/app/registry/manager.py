import contextvars
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from app.agent import tool_catalog
from app.memory import chat_modes
from app.registry import web_search_service
from app.registry.automations_tool import AutomationRegistry
from app.registry.base import BaseToolRegistry, current_thread_var
from app.registry.calendar_tool import CalendarRegistry
from app.registry.code_exec import CodeExecRegistry
from app.registry.email_tool import EmailRegistry
from app.registry.executors_tool import ExecutorsRegistry
from app.registry.mcp import MCPRegistry
from app.registry.memory import MemoryRegistry
from app.registry.notes_tool import NotesRegistry
from app.registry.projects_tool import ProjectsReadRegistry, ProjectsRegistry
from app.registry.tasks_tool import TasksReadRegistry, TasksRegistry
from app.registry.things import ThingsReadRegistry, ThingsRegistry
from app.registry.trips_tool import TripsRegistry
from app.registry.ui_tool import UiRegistry
from app.registry.vision import VisionRegistry
from app.registry.watches_tool import WatchesRegistry
from app.registry.web_search import WebSearchRegistry
from app.security import (
    approvals,
    audit_log,
    auto_review,
    auto_trials,
    detectors,
    flows,
    memory_disclosure,
    network,
    permissions,
    policy,
)
from app.security.auto_mode_config import config as auto_mode_config
from app.security.provenance import Caller, caller_var
from app.tasks import gate
from app.tasks import store as task_store
from app.ui import surfaces
from app.users import grants, roles
from app.users import requests as user_requests

logger = logging.getLogger("registry_manager")

PLACEHOLDER_REFUSED = (f"Not executed: the arguments contain {detectors.REMOVED}, the placeholder of a secret removed from what you "
                       "read. You do not know the real value and must not write the placeholder in its place. Do the rest without "
                       "it, or tell the user what they have to set by hand.")
GUEST_REFUSED = "Not executed: this tool is not available here. Answer with what you have."
NOT_OWN = ("Not executed: this tool acts only on the person you are talking to. Call it with only the arguments it declares, without naming anyone; if they asked for somebody "
           "else, tell them it is not possible.")
USER_REQUEST_SENT = ("Request sent to the administrator; the action has NOT been executed yet. Answer the user now, in their language and in one "
                     "or two sentences: what was asked, that the administrator has to approve it, and that the outcome will appear in "
                     "«Le tue richieste». Do not mention tools or commands, and do not ask for the same thing again in this turn.")
USER_REQUEST_ARGS = ("Not sent: use only the arguments the tool declares, with short and simple values, so that the administrator can read "
                     "all of them.")
USER_REQUESTS_FULL = ("Not sent: this user already has too many requests waiting for the administrator. Tell the user to wait for "
                      "an answer first.")

class ToolRegistryManager:
    def __init__(self):
        self._registries: Dict[str, BaseToolRegistry] = {}
        # Registra i registry ufficiali
        self.register_registry(MCPRegistry())
        self.register_registry(WebSearchRegistry())
        self.register_registry(CodeExecRegistry())
        self.register_registry(MemoryRegistry())
        self.register_registry(VisionRegistry())
        self.register_registry(EmailRegistry())
        self.register_registry(AutomationRegistry())
        self.register_registry(CalendarRegistry())
        self.register_registry(ExecutorsRegistry())
        self.register_registry(ProjectsRegistry())
        self.register_registry(ProjectsReadRegistry())
        self.register_registry(TasksRegistry())
        self.register_registry(TasksReadRegistry())
        self.register_registry(ThingsRegistry())
        self.register_registry(ThingsReadRegistry())
        self.register_registry(NotesRegistry())
        self.register_registry(TripsRegistry())
        self.register_registry(WatchesRegistry())
        self.register_registry(UiRegistry())

    def register_registry(self, registry: BaseToolRegistry):
        self._registries[registry.name] = registry
        logger.info(f"Tool registry registrato: '{registry.name}'")

    def get_tools_by_registry(self, allowed_registries: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """I tool di ogni registry consentito, per nome del registry (solo quelli che hanno tool)."""
        by_registry: Dict[str, List[Dict[str, Any]]] = {}
        for reg_name in allowed_registries:
            reg = self._registries.get(reg_name)
            if reg:
                try:
                    tlist = reg.get_tools()
                    if tlist:
                        by_registry[reg_name] = list(tlist)
                except Exception as e:
                    logger.warning(f"Errore nel recupero tool per registry '{reg_name}': {e}")
        return by_registry

    def get_tools_for_mode(self, allowed_registries: List[str]) -> List[Dict[str, Any]]:
        """Restituisce la lista di tool aggregati per i soli registry consentiti."""
        return [t for tools in self.get_tools_by_registry(allowed_registries).values() for t in tools]

    def execute_tool(self, tool_name: str, args: Dict[str, Any], allowed_registries: List[str],
                     thread_id: Optional[str] = None, mode: Optional[str] = None,
                     security_mode: str = "normal", task: Optional[str] = None,
                     automation_id: Optional[str] = None, run_id: Optional[str] = None,
                     step_run_id: Optional[str] = None, approved_request: Optional[approvals.ApprovalRequest] = None,
                     tag: Optional[Any] = None, clean: bool = False, provenance: Optional[Any] = None,
                     compensation: bool = False, review: Optional[auto_review.ReviewContext] = None) -> Any:
        """Esegue un tool (`_execute`). Nel turno di un ospite (app.users.roles) parte solo un tool del suo ruolo, col
        nome esatto (`altro__web_search` non è `web_search`), e il controllo viene prima di tutto il resto; ciò che
        chiederebbe una conferma è rifiutato, senza crearla."""
        passed = dict(thread_id=thread_id, mode=mode, security_mode=security_mode, task=task, automation_id=automation_id,
                      run_id=run_id, step_run_id=step_run_id, approved_request=approved_request, tag=tag, clean=clean,
                      provenance=provenance, compensation=compensation, review=review)
        role = roles.current_now()
        if role is not None and role.tools is not None:
            access = grants.access(role, tool_name)
            if access is None:
                return self._refused_to_guest(args, thread_id, mode)
            if tool_name in role.fixed:
                tool = next((t for t in self.get_tools_for_mode(["mcp"]) if t["name"] == tool_name), None)
                try:
                    args = grants.own_args(role, tool, args)
                except grants.NotOwn:
                    result = {"error": NOT_OWN, "blocked_by_guardrail": True}
                    audit_log.log_tool_call(tool_name, args, thread_id=thread_id, mode=mode, registry="guest", result=result,
                                            is_error=True, duration_ms=0)
                    return result
            if access == roles.ASK:
                return self._ask_admin(tool_name, args, thread_id, mode, tag)
            # «Libero» in un ruolo è già il sì dell'amministratore per il tool; un'uscita di dati si giudica lo stesso
            passed["approved_request"] = None if tool_name == grants.WEB_SEARCH else approvals.granted(tool_name, args)
        try:
            return self._execute(tool_name, args, allowed_registries, **passed)
        except approvals.NotForGuests:
            return self._refused_to_guest(args, thread_id, mode)

    def _ask_admin(self, tool_name: str, args: Dict[str, Any], thread_id: Optional[str], mode: Optional[str],
                   tag: Optional[Any]) -> Dict[str, Any]:
        """Lo strumento non parte: nasce una richiesta all'amministratore, e il turno va avanti. Un argomento che lo strumento
        non dichiara non passa: la domanda potrebbe leggerlo, lo strumento no."""
        user_id = roles.user_var.get()
        if user_id is None:
            return {"error": GUEST_REFUSED, "blocked_by_guardrail": True}
        tool = next((t for t in self.get_tools_for_mode(["mcp"]) if t["name"] == tool_name), None)
        known = ((tool or {}).get("parameters") or {}).get("properties") or {}
        label = (flows.join(tag) if tag is not None else flows.tag_of(flows.Label.PRIVATE, "senza etichetta")).label.key
        try:
            if tool is None or set(args) - set(known):
                result = {"error": USER_REQUEST_ARGS}
            else:
                user_requests.ask(user_id, roles.chat_var.get(), tool_name, args, label)
                result = {"status": "sent_to_administrator", "executed": False, "message": USER_REQUEST_SENT}
        except user_requests.Full:
            result = {"error": USER_REQUESTS_FULL}
        except user_requests.Unshowable:
            result = {"error": USER_REQUEST_ARGS}
        audit_log.log_tool_call(tool_name, args, thread_id=thread_id, mode=mode, registry="user_request", result=result,
                                is_error="error" in result, duration_ms=0)
        return result

    @staticmethod
    def _refused_to_guest(args: Dict[str, Any], thread_id: Optional[str], mode: Optional[str]) -> Dict[str, Any]:
        refused = {"error": GUEST_REFUSED, "blocked_by_guardrail": True}
        # Il nome l'ha scritto il modello, forse con parole dell'ospite: nell'audit non resta
        audit_log.log_tool_call("tool non consentito", args, thread_id=thread_id, mode=mode, registry="guest", result=refused,
                                is_error=True, duration_ms=0)
        return refused

    def _execute(self, tool_name: str, args: Dict[str, Any], allowed_registries: List[str],
                 thread_id: Optional[str] = None, mode: Optional[str] = None,
                 security_mode: str = "normal", task: Optional[str] = None,
                 automation_id: Optional[str] = None, run_id: Optional[str] = None,
                 step_run_id: Optional[str] = None, approved_request: Optional[approvals.ApprovalRequest] = None,
                 tag: Optional[Any] = None, clean: bool = False, provenance: Optional[Any] = None,
                 compensation: bool = False, review: Optional[auto_review.ReviewContext] = None) -> Any:
        """Individua il registry che possiede il tool, applica i guardrail/approval, esegue e registra l'audit.

        `approved_request`: richiesta già approvata dall'utente. Salta la conferma preventiva (resta il
        blocco Tier 1) e autorizza solo la capability runtime per cui era stata emessa.

        `tag`: sensibilità di ciò che ha scritto gli argomenti (app.security.flows). Se la destinazione del tool non
        può riceverla serve un'approvazione di tipo "uscita di dati", che nessuna modalità di sicurezza salta. Senza tag
        (chiamate interne che non vengono da un modello) il controllo non si applica.

        `clean`: argomenti riscritti dall'agent loop senza i dati riservati del turno (`AgentLoop._clean_call`); un'uscita
        consentita finisce nell'audit come `clean` invece che `allow`, così si vede quante conferme la riscrittura evita.

        `provenance` (app.security.provenance): ciò che il turno ha letto da contenuto non attendibile e ciò che ha
        scritto l'utente. Serve ai guardrail: un permesso già dato non copre un'azione i cui argomenti portano testo
        venuto da quel contenuto.

        `compensation`: una chiamata che annulla (rollback di un piano, ritorno indietro di un task). Può usare i tool
        interni dei registry (`internal_tools`) e non è un effetto.

        **Effetti** (T3_CONTRACT, punto 1). Una chiamata riuscita a un tool che modifica, fatta da un task
        (`gate.task_id_var`) o in un contesto che raccoglie gli effetti (`tool_catalog.collect_effects`), diventa uno o
        più eventi `effect` del task: lo stato di prima (`snapshot`) si legge qui, subito prima di eseguire, e l'inversa
        si calcola subito dopo.

        **Modalità auto** (W15, docs/security/AUTO_MODE_DESIGN.md 12): dove nascerebbe una richiesta di approvazione
        (guardrail e comandi shell, uscita di dati, capability a runtime) la richiesta nasce `reviewing` e la decide prima
        il revisore (`_auto_decide`). `review`: ciò che il chiamante sa del turno per il revisore (richiesta, conversazione,
        modello, budget); senza, `_default_review_context`.
        """
        start_ms = time.monotonic() * 1000
        auto = (security_mode or "").lower().strip() == "auto"
        # Gli argomenti con cui la chiamata riparte se il revisore la approva (la stessa strada di un "Sì" dell'utente)
        call = {"allowed_registries": allowed_registries, "thread_id": thread_id, "mode": mode,
                "security_mode": security_mode, "task": task, "automation_id": automation_id, "run_id": run_id,
                "step_run_id": step_run_id, "tag": tag, "clean": clean, "provenance": provenance,
                "compensation": compensation, "review": review}

        for reg_name in allowed_registries:
            reg = self._registries.get(reg_name)
            if not reg:
                continue

            reg_tools = reg.get_tools() + (reg.internal_tools() if compensation else [])
            tool_names = [t.get("name") for t in reg_tools if isinstance(t, dict)]
            if tool_name in tool_names:
                if not compensation and self._writes_a_placeholder(tool_name, args):
                    audit_log.log_tool_call(tool_name, args, thread_id=thread_id, mode=mode, registry=reg_name,
                                            result={"blocked": "segreto rimosso negli argomenti"}, is_error=True, duration_ms=0,
                                            automation_id=automation_id, run_id=run_id, step_run_id=step_run_id)
                    return {"error": PLACEHOLDER_REFUSED, "blocked_by_guardrail": True}
                # Tool che questa conversazione non ha (chat pulita, isolata, incognito): prima di chiedere una conferma
                refused = chat_modes.refusal(tool_name, thread_id)
                # Uno step di automazione non ha uno schermo, anche se l'ha avviato un turno della Web UI
                if automation_id and tool_name == surfaces.SHOW_UI:
                    refused = surfaces.NO_SCREEN
                if refused:
                    audit_log.log_tool_call(tool_name, args, thread_id=thread_id, mode=mode, registry=reg_name,
                                            result={"blocked": refused}, is_error=True, duration_ms=0,
                                            automation_id=automation_id, run_id=run_id, step_run_id=step_run_id)
                    return {"error": refused, "blocked_by_guardrail": True}
                useless = reg.cannot_run(tool_name, args)
                if useless is not None:
                    audit_log.log_tool_call(tool_name, args, thread_id=thread_id, mode=mode, registry=reg_name, result=useless,
                                            is_error=True, duration_ms=0, automation_id=automation_id, run_id=run_id,
                                            step_run_id=step_run_id)
                    return useless
                # Un segreto non esce con nessun "Sì": per chi chiede sempre conferma non si apre una scheda inutile
                if tool_name in approvals.ALWAYS_ASK:
                    flow = self._flow_decide(tool_name, args, tag, thread_id=thread_id, task=task,
                                             approved_request=approved_request, provenance=provenance)
                    if flow is not None and flow["outcome"] == "deny":
                        refused = {"error": flow["decision"].reason, "blocked_by_guardrail": True, "blocked_by_flow": True}
                        audit_log.log_tool_call(tool_name, args, thread_id=thread_id, mode=mode, registry=reg_name,
                                                result=refused, is_error=True, duration_ms=0, automation_id=automation_id,
                                                run_id=run_id, step_run_id=step_run_id, flow=flow["record"])
                        return refused
                # --- Guardrail + Approval workflow (Fase 3.2) ---
                guard = policy.enforce_guardrails(tool_name, args, thread_id=thread_id, mode=mode, security_mode=security_mode,
                                                  task=task, provenance=provenance, compensation=compensation,
                                                  approved_request_id=approved_request.request_id if approved_request else None,
                                                  tag=tag, automation_id=automation_id)
                if guard is not None:
                    if guard.get("blocked"):
                        audit_log.log_tool_call(
                            tool_name, args, thread_id=thread_id, mode=mode,
                            registry=reg_name, result={"blocked": guard["reason"]},
                            is_error=True, duration_ms=0,
                            automation_id=automation_id, run_id=run_id, step_run_id=step_run_id,
                        )
                        return {"error": guard["reason"], "blocked_by_guardrail": True}
                    if guard.get("approval_required"):
                        audit_log.log_tool_call(
                            tool_name, args, thread_id=thread_id, mode=mode,
                            registry=reg_name, result={"approval_pending": guard["request_id"]},
                            is_error=False, duration_ms=0,
                            automation_id=automation_id, run_id=run_id, step_run_id=step_run_id,
                        )
                        # La stessa chiamata può chiedere anche l'uscita di dati: una scheda sola, con i due motivi
                        flow = self._flow_decide(tool_name, args, tag, thread_id=thread_id, task=task,
                                                 approved_request=approved_request, provenance=provenance)
                        kinds = [auto_review.SHELL if policy.is_shell_tool(tool_name) else auto_review.TOOL]
                        label = None
                        if flow is not None and flow["outcome"] == "ask":
                            guard = approvals.attach_flow(guard, flow["capability"], flow["reason"])
                            audit_log.log_tool_call(
                                tool_name, args, thread_id=thread_id, mode=mode, registry=reg_name,
                                result={"approval_pending": guard["request_id"]}, is_error=False, duration_ms=0,
                                automation_id=automation_id, run_id=run_id, step_run_id=step_run_id, flow=flow["record"],
                            )
                            kinds.append(auto_review.DATA_EXIT)
                            label = flow["tag"].label.key
                        elif flow is not None and flow["outcome"] == "memory_not_disclosed":
                            approvals.mark_flow_verified(guard["request_id"], flow["check_key"])
                        if auto:
                            return self._auto_decide(guard, tool_name, args, kinds, call, label=label)
                        return guard

                flow_record, flow_stop, flow_capability = self._flow_check(
                    tool_name, args, tag, thread_id=thread_id, mode=mode, task=task, approved_request=approved_request,
                    provenance=provenance, reviewing=auto)
                if clean and flow_record and flow_record["flow"] == "allow":
                    flow_record["flow"] = "clean"
                if flow_stop is not None:
                    audit_log.log_tool_call(
                        tool_name, args, thread_id=thread_id, mode=mode, registry=reg_name,
                        result={"approval_pending": flow_stop["request_id"]} if flow_stop.get("request_id") else flow_stop,
                        is_error=not flow_stop.get("request_id"), duration_ms=0,
                        automation_id=automation_id, run_id=run_id, step_run_id=step_run_id, flow=flow_record,
                    )
                    if auto and flow_stop.get("request_id"):
                        return self._auto_decide(flow_stop, tool_name, args, [auto_review.DATA_EXIT], call,
                                                 label=(flow_record or {}).get("label"))
                    return flow_stop

                logger.info(f"Esecuzione tool '{tool_name}' tramite registry '{reg_name}'")
                approved_capability = approved_request.command_prefix if approved_request else None
                if flow_capability:
                    # L'utente ha approvato l'invio verso questo host vedendo l'indirizzo: vale anche come conferma di rete
                    approved_capability = flow_capability
                # Host che la policy dell'automazione in corso dichiara: per http_get e inspect_image valgono come ammessi
                scope_hosts = self._automation_hosts(automation_id)
                call_tag = flows.join(tag) if tag is not None else flows.PUBLIC_TAG
                records = not compensation and self._records_effects(tool_name, args)
                before = tool_catalog.snapshot(tool_name, args) if records else None
                caller = caller_var.set(Caller(provenance, task, tag is not None))
                try:
                    result = self._run(reg, tool_name, args, approved_capability, scope_hosts, call_tag, thread_id)
                except approvals.ApprovalRequired as needed:
                    # Il codice senza sandbox scrive dove leggono le altre conversazioni: da un'isolata o in incognito vale
                    # solo un permesso di quella chat, e il revisore non decide
                    chat_only = (needed.capability == approvals.LOCAL_CODE_FALLBACK
                                 and chat_modes.current(thread_id).isolated)
                    if self._capability_preapproved(tool_name, needed.capability, thread_id, security_mode, approved_request,
                                                    chat_only):
                        logger.info(f"Capability '{needed.capability}' per '{tool_name}' già autorizzata: esecuzione")
                        result = self._run(reg, tool_name, args, needed.capability, scope_hosts, call_tag, thread_id)
                    else:
                        guard = approvals.request_runtime_approval(
                            tool_name, args, needed, thread_id=thread_id, mode=mode, task=task,
                            reviewing=auto and not chat_only
                        )
                        audit_log.log_tool_call(
                            tool_name, args, thread_id=thread_id, mode=mode,
                            registry=reg_name, result={"approval_pending": guard["request_id"]},
                            is_error=False, duration_ms=0,
                            automation_id=automation_id, run_id=run_id, step_run_id=step_run_id,
                        )
                        if auto:
                            return self._auto_decide(guard, tool_name, args, [auto_review.CAPABILITY], call,
                                                     capability=needed.capability)
                        return guard
                except Exception as e:
                    result = {"error": str(e)}
                finally:
                    caller_var.reset(caller)

                duration_ms = int(time.monotonic() * 1000 - start_ms)
                is_error = isinstance(result, dict) and bool(result.get("error"))
                # --- Audit log (Fase 0.4 & Fase M4) ---
                audit_log.log_tool_call(
                    tool_name, args, thread_id=thread_id, mode=mode,
                    registry=reg_name, result=result,
                    is_error=is_error, duration_ms=duration_ms,
                    automation_id=automation_id, run_id=run_id, step_run_id=step_run_id, flow=flow_record,
                )
                if records and not is_error:
                    self._record_effects(tool_name, args, result, before, call_tag)
                return result

        error = f"Tool '{tool_name}' non trovato o non consentito nei registry: {allowed_registries}"
        # Il modello scrive a volte un tool MCP senza il server: gli si dice il nome, non si esegue al suo posto
        meant = [t["name"] for t in self.get_tools_for_mode(allowed_registries) if t["name"].endswith(f"__{tool_name}")]
        if len(meant) == 1:
            error += f". Il nome completo è '{meant[0]}': richiamalo con quello"
        return {"error": error, "tool_not_found": True}

    # --- Modalità auto (W15) ------------------------------------------------------------------------

    def _auto_decide(self, response: Dict[str, Any], tool_name: str, args: Dict[str, Any], kinds: List[str],
                     call: Dict[str, Any], *, capability: Optional[str] = None, label: Optional[str] = None) -> Any:
        """La richiesta appena nata in revisione (`response`) passa dal revisore. Fase `on`: `approve` esegue la chiamata
        con la richiesta approvata (come dopo il "Sì" dell'utente); `deny` e `ask` restituiscono la richiesta con
        `auto_review`, e decide l'utente. Fase `shadow`: sempre la richiesta, con `auto_review`.

        Fail safe (revisione di W15, S4): qualunque errore, anche fuori dalla chiamata al revisore, consegna la richiesta
        all'utente (o, se era già decisa, non esegue nulla) e resta nell'audit. Ogni decisione finisce nell'audit
        (`registry` auto_review)."""
        request_id = response.get("request_id")
        req = approvals.get_approval_request(request_id) if request_id else None
        if req is None or req.status != approvals.REVIEWING:
            return response  # nata fuori revisione (un piano, che il revisore non vede): decide l'utente
        try:
            return self._auto_decide_reviewing(response, request_id, tool_name, args, kinds, call,
                                               capability=capability, label=label)
        except Exception as e:
            logger.error(f"Modalità auto: errore su '{tool_name}' ({request_id}), decide l'utente: {e}", exc_info=True)
            decision = auto_review.ask_result("Il revisore non è disponibile: decidi tu.")
            if approvals.conclude_review(request_id, decision, "ask") is None:
                # Già uscita dalla revisione (decisa o scaduta) prima dell'errore: nessuna esecuzione a nome del revisore
                self._audit_review(tool_name, args, call, request_id, "auto_error", decision)
                return {"error": f"Non eseguito: errore della modalità auto dopo la decisione ({type(e).__name__}).",
                        "blocked_by_guardrail": True}
            self._audit_review(tool_name, args, call, request_id, "auto_asked", decision)
            return {**response, "auto_review": decision}

    def _auto_decide_reviewing(self, response: Dict[str, Any], request_id: str, tool_name: str, args: Dict[str, Any],
                               kinds: List[str], call: Dict[str, Any], *, capability: Optional[str],
                               label: Optional[str]) -> Any:
        thread_id = call["thread_id"]
        cfg = auto_mode_config()
        context = call["review"] or self._default_review_context(call)
        try:
            assessment = auto_review.assess(tool_name, args, kinds, provenance=call["provenance"],
                                            capability=capability, cfg=cfg, call_tag=call["tag"])
            proposal = auto_review.Proposal(tool_name, args, response.get("risk_reason") or "",
                                            response.get("command_preview"), assessment, label)
            decision = auto_review.review(proposal, context, call_tag=call["tag"], thread_id=thread_id, cfg=cfg)
        except Exception as e:
            logger.error(f"Revisore della modalità auto non riuscito su '{tool_name}': decide l'utente ({e})", exc_info=True)
            decision = auto_review.ask_result("Il revisore non è disponibile: decidi tu.", cfg=cfg)
        if self._turn_stopped():
            # Fermato mentre il revisore decideva (revisione di W15, S3): né esecuzione né scheda; la richiesta scade
            approvals.conclude_review(request_id, decision, "stop")
            self._audit_review(tool_name, args, call, request_id, "auto_stopped", decision)
            return {"error": "Not executed: the turn was stopped while the auto reviewer was deciding.",
                    "blocked_by_guardrail": True}
        # Solo un'approvazione si applica da sola: ciò che il revisore ferma, l'utente può approvarlo comunque
        outcome = "approve" if (decision["phase"], decision["decision"]) == ("on", "approve") else "ask"
        concluded = approvals.conclude_review(request_id, decision, outcome)
        if concluded is None:
            # Non più in revisione (scaduta nel frattempo): nessuna esecuzione a nome del revisore
            logger.warning(f"Richiesta '{request_id}' uscita dalla revisione prima della decisione: non eseguita")
            self._audit_review(tool_name, args, call, request_id, "auto_error", decision)
            return {"error": "Not executed: the approval request is no longer open.", "blocked_by_guardrail": True}
        key = "auto_shadow" if decision["phase"] == "shadow" else {
            "approve": "auto_approved", "deny": "auto_denied", "ask": "auto_asked"}[decision["decision"]]
        self._audit_review(tool_name, args, call, request_id, key, decision)
        if outcome == "approve":
            auto_review.note_auto_approved(decision)
            registries = call["allowed_registries"]
            rest = {k: v for k, v in call.items() if k != "allowed_registries"}
            derived = (decision.get("trial") or {}).get("rule") == auto_trials.DERIVED_QUERY
            try:
                with web_search_service.results_only() if derived else nullcontext():
                    return self.execute_tool(tool_name, args, registries, approved_request=concluded, **rest)
            except Exception as e:
                # La chiamata è partita: può aver fatto una parte di ciò che doveva. Non dire "non eseguito"
                logger.error(f"Modalità auto: la chiamata approvata '{tool_name}' ({request_id}) ha sollevato: {e}",
                             exc_info=True)
                self._audit_review(tool_name, args, call, request_id, "auto_error", decision)
                return {"error": (f"Outcome unknown: the call approved by the auto reviewer raised during execution "
                                  f"({type(e).__name__}) and may have run in part. Check its effects before retrying."),
                        "blocked_by_guardrail": True}
        return {**response, "auto_review": decision,
                "message": f"{response.get('message', '')} {auto_review.note(decision)}".strip()}

    @staticmethod
    def _audit_review(tool_name: str, args: Dict[str, Any], call: Dict[str, Any], request_id: str, key: str,
                      decision: Dict[str, Any]) -> None:
        audit_log.log_tool_call(
            tool_name, args, thread_id=call["thread_id"], mode=call["mode"], registry=audit_log.AUTO_REVIEW_REGISTRY,
            result={key: request_id, "decision": decision["decision"], "reason": decision["reason"],
                    "rule": decision["rule"], "model": decision["model"], "class": decision["class"],
                    "phase": decision["phase"]},
            is_error=key in ("auto_error",), duration_ms=0, automation_id=call["automation_id"], run_id=call["run_id"],
            step_run_id=call["step_run_id"])

    @staticmethod
    def _turn_stopped() -> bool:
        """La sessione del turno (o del task) è stata fermata."""
        from app.agent.stream_session import current_session_var
        sess = current_session_var.get()
        return bool(sess is not None and sess.is_stopped())

    @staticmethod
    def _default_review_context(call: Dict[str, Any]) -> auto_review.ReviewContext:
        """Il contesto del revisore per un chiamante che non ne dà uno: la richiesta è `task`, i messaggi dell'utente
        sono quelli della chat (non per un'automazione, il cui thread non è una conversazione dell'utente), il budget
        della run è il task o la run dell'automazione. Il budget del turno ha la chiave della run o del task, se c'è
        (revisione di W15, M2: non un turno nuovo a ogni chiamata); altrimenti ogni chiamata è un turno a sé."""
        run_id = call["run_id"] or gate.task_id_var.get()
        kwargs = {"turn_id": f"run:{run_id}"} if run_id else {}
        return auto_review.ReviewContext(
            run_id=run_id, request=call["task"] or "",
            conversation_id=None if call["automation_id"] else call["thread_id"], **kwargs)

    @staticmethod
    def _writes_a_placeholder(tool_name: str, args: Dict[str, Any]) -> bool:
        """Un'azione che scriverebbe il segnaposto di un segreto al posto del segreto. Il modello ha letto il segnaposto e
        non sa cosa c'era: una password impostata così chiuderebbe fuori l'utente. Leggere o cercare il segnaposto non fa
        danni."""
        if detectors.REMOVED not in json.dumps(args, ensure_ascii=False, default=str):
            return False
        try:
            return tool_catalog.is_modifying(tool_name, args)
        except Exception as e:
            logger.warning(f"Non so se '{tool_name}' modifica qualcosa: con un segnaposto negli argomenti non parte ({e})")
            return True

    @staticmethod
    def _records_effects(tool_name: str, args: Dict[str, Any]) -> bool:
        """Gli effetti si registrano per i task e per chi li raccoglie, solo per i tool che modificano."""
        if not gate.task_id_var.get() and tool_catalog.current_collector() is None:
            return False
        try:
            return tool_catalog.is_modifying(tool_name, args)
        except Exception as e:
            logger.error(f"Non so se '{tool_name}' modifica qualcosa: lo tratto come una modifica ({e})")
            return True

    @staticmethod
    def _record_effects(tool_name: str, args: Dict[str, Any], result: Any, before: Any, tag: Any) -> None:
        """Gli eventi `effect` del task, e la copia per chi li raccoglie. Non blocca la chiamata: è già avvenuta."""
        try:
            effects = tool_catalog.effects_for(tool_name, args, result, before, tag)
            task_id = gate.task_id_var.get()
            collector = tool_catalog.current_collector()
            if collector is not None:
                collector.recorded = True
            for effect in effects:
                event_id = task_store.add_event(task_id, "effect", effect) if task_id else None
                if collector is not None:
                    collector.items.append({"effect": effect, "event_id": event_id})
        except Exception as e:
            logger.error(f"Effetto di '{tool_name}' non registrato: {e}", exc_info=True)

    @staticmethod
    def _flow_decide(tool_name: str, args: Dict[str, Any], tag: Optional[Any], *, thread_id: Optional[str],
                     task: Optional[str], approved_request: Optional[approvals.ApprovalRequest],
                     provenance: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """Che cosa farebbe il controllo dei flussi, senza creare richieste. None se non si applica (nessun tag o
        nessuna destinazione); altrimenti `outcome` (allow, approved, memory_not_disclosed, deny, ask), la riga per
        l'audit (`record`) e, secondo l'esito, `capability`, `net_capability`, `reason`, `decision`, `check_key`.
        Nell'audit un'uscita coperta da un permesso già dato per la chat è `permitted`, una approvata rispondendo alla
        sua conferma è `approved` (design 9.9: la quota di conferme approvate senza modifiche).

        Un'uscita già approvata vale se l'approvazione è stata emessa per lei: come richiesta a sé (`command_prefix`) o
        insieme all'approvazione del tool (`flow_capability`, la scheda unica). Un permesso per la chat non vale in un
        turno che ha letto contenuto non attendibile (decisione 6). Un'uscita fermata solo dai ricordi richiamati passa
        se il modello locale dice che gli argomenti non li rivelano (design 9.8), e in un turno non attendibile solo se
        gli argomenti non portano testo esterno (`memory_disclosure.untrusted_text_absent`). Dal 7/12/2026 (W12, design
        9.9) la verifica vale per ogni parte riservata di cui si conosce il testo, e solo per i tool di sola lettura."""
        # Ciò che manda il server (un viaggio) conta anche se la chiamata non dice che cosa la ha scritta
        sent = flows.sent_tag(tool_name)
        if tag is None and sent is None:
            return None
        tag = flows.join(tag, sent)
        dest = flows.destination_for_tool(tool_name, args)
        if dest is None:
            return None
        decision = flows.can_flow(tag, dest)
        record = {"label": tag.label.key, "destination": dest.id, "flow": "allow"}
        out: Dict[str, Any] = {"record": record, "outcome": "allow", "decision": decision, "dest": dest, "tag": tag}
        if decision.allowed:
            return out
        if tag.label == flows.Label.SECRET:
            record["flow"] = out["outcome"] = "deny"
            return out

        capability = flows.flow_capability(dest, tag)
        out["capability"] = capability
        out["net_capability"] = network.capability_for(dest.id.split(":", 1)[1]) if dest.kind == "http" else None
        if approved_request is not None and capability in (approved_request.command_prefix, approved_request.flow_capability):
            record["flow"] = out["outcome"] = "approved"
            return out
        if not tag.untrusted and permissions.is_command_preapproved(tool_name, capability, thread_id=thread_id):
            # Un permesso dato prima per la chat: non è la risposta a una conferma (la metrica del rumore li separa)
            out["outcome"] = "approved"
            record["flow"] = "permitted"
            return out
        # Fermata solo da parti riservate di cui si conosce il testo (ricordi, risposte rilette, risultati attendibili):
        # se il modello locale dice che gli argomenti non le rivelano, l'uscita parte con il livello che avrebbe senza
        # (design 9.8, 9.9). Mai per un tool che non è di sola lettura: lì decide l'utente con gli argomenti veri.
        # Nessuna conferma di rete: l'utente non ha visto l'indirizzo
        if policy.classify_tool(tool_name, args) == "safe" and memory_disclosure.can_relax(tag, dest):
            key = memory_disclosure.check_key(tag, dest, args, task)
            # La verifica fatta quando è nata la richiesta approvata, per la stessa uscita: non si ripete
            verified = approved_request is not None and approved_request.flow_verified == key
            if verified or memory_disclosure.memory_not_disclosed(tag, dest, args, task, provenance=provenance):
                record["flow"] = out["outcome"] = "memory_not_disclosed"
                out["check_key"] = key
                out["net_capability"] = None
                return out

        record["flow"] = out["outcome"] = "ask"
        reason = decision.reason
        if tag.untrusted:
            reason += (" Il turno ha letto contenuto non attendibile (web, posta, file): un'autorizzazione già data per "
                       "questa chat non vale, serve una conferma esplicita.")
        out["reason"] = reason
        return out

    def _flow_check(self, tool_name: str, args: Dict[str, Any], tag: Optional[Any], *, thread_id: Optional[str],
                    mode: Optional[str], task: Optional[str], approved_request: Optional[approvals.ApprovalRequest],
                    provenance: Optional[Any] = None, reviewing: bool = False,
                    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[str]]:
        """(riga per l'audit, risposta che sostituisce l'esecuzione, capability di rete concessa dall'approvazione).

        Un flusso negato chiede conferma mostrando il testo che uscirebbe. "Sempre" non esiste per un'uscita di dati:
        alzare un livello ammesso si fa dalle impostazioni. Le regole sono in `_flow_decide`."""
        flow = self._flow_decide(tool_name, args, tag, thread_id=thread_id, task=task,
                                 approved_request=approved_request, provenance=provenance)
        if flow is None:
            return None, None, None
        record, outcome = flow["record"], flow["outcome"]
        if outcome in ("allow", "memory_not_disclosed"):
            return record, None, None
        if outcome == "approved":
            return record, None, flow["net_capability"]
        if outcome == "deny":
            return record, {"error": flow["decision"].reason, "blocked_by_guardrail": True, "blocked_by_flow": True}, None
        dest, label = flow["dest"], flow["tag"].label
        req = approvals.create_approval_request(
            tool_name, args, thread_id=thread_id, mode=mode, risk_reason=flow["reason"], task=task,
            command_preview=flows.outgoing_preview(tool_name, args, dest), command_prefix=flow["capability"],
            reviewing=reviewing,
        )
        return record, approvals.approval_response(
            req, f"Uscita di dati: '{tool_name}' invierebbe a {dest.id} dati {label.key}. Controlla il testo e decidi."), None

    @staticmethod
    def _run(reg: BaseToolRegistry, tool_name: str, args: Dict[str, Any], capability: Optional[str],
             scope_hosts: List[str], call_tag: Any = None, thread_id: Optional[str] = None) -> Any:
        """Il tool, con la capability autorizzata (se c'è), gli host ammessi in più della policy dell'automazione, il
        tag di chi l'ha chiamato (per i tool che a loro volta chiamano un modello, come inspect_image) e il thread."""
        token = current_thread_var.set(thread_id)
        try:
            return flows.run_with_call_tag(
                call_tag or flows.PUBLIC_TAG, network.run_with_scope_hosts,
                scope_hosts, approvals.run_with_approved_capability, capability, reg.execute_tool, tool_name, args)
        finally:
            current_thread_var.reset(token)

    @staticmethod
    def _automation_hosts(automation_id: Optional[str]) -> List[str]:
        """`allowed_hosts` della policy dell'automazione, letti a ogni chiamata: una modifica vale dal passo successivo."""
        if not automation_id:
            return []
        try:
            from app.automations.db.definitions import get_definition
            definition = get_definition(automation_id) or {}
        except Exception as e:
            logger.warning(f"Policy dell'automazione '{automation_id}' non leggibile: {e}")
            return []
        policy_def = definition.get("permission_policy") or {}
        hosts = policy_def.get("allowed_hosts") if isinstance(policy_def, dict) else None
        return list(hosts) if isinstance(hosts, list) else []

    @staticmethod
    def _capability_preapproved(tool_name: str, capability: str, thread_id: Optional[str],
                                security_mode: str, approved_request: Optional[approvals.ApprovalRequest],
                                chat_only: bool = False) -> bool:
        if chat_only:
            return permissions.is_command_preapproved(tool_name, capability, thread_id=thread_id, always=False)
        # Un'approvazione emessa per l'esecuzione normale del tool non vale per la capability runtime
        if approved_request is None and (security_mode or "").lower() in ("dangerous", "bypass-dangerous", "bypass"):
            return True
        return permissions.is_command_preapproved(tool_name, capability, thread_id=thread_id)

    def execute_approved_tool(self, request_id: str) -> Dict[str, Any]:
        """Esegue un tool dopo approvazione utente (Fase 3.2)."""
        req = approvals.get_approval_request(request_id)
        if req is None:
            return {"error": f"Richiesta di approvazione '{request_id}' non trovata."}
        if req.status == "denied":
            return {"error": "Richiesta negata dall'utente.", "status": "denied"}
        if req.status == "expired":
            return {"error": "Richiesta scaduta.", "status": "expired"}
        if req.status != "approved":
            return {"error": "Richiesta non ancora approvata.", "status": req.status}

        logger.info(f"Esecuzione tool approvato '{req.tool_name}' (richiesta {request_id})")
        all_registries = list(self._registries.keys())
        return self.execute_tool(req.tool_name, req.arguments, all_registries,
                                 thread_id=req.thread_id, mode=req.mode, approved_request=req)

    def execute_tools_parallel(self, calls: List[Dict[str, Any]], allowed_registries: List[str],
                               thread_id: Optional[str] = None, mode: Optional[str] = None,
                               security_mode: str = "normal", max_workers: int = 4, task: Optional[str] = None,
                               tag: Optional[Any] = None, review: Optional[auto_review.ReviewContext] = None,
                               **audit: Optional[str]) -> List[Any]:
        """Esegue in parallelo più tool read-only (Fase 3.3). Ordine dei risultati = ordine delle chiamate.

        `audit`: automation_id, run_id, step_run_id, come per execute_tool. Ogni tool gira in una copia del contesto
        di chi chiama: un tool che chiama un modello (inspect_image) usa il provider del turno, la sessione e il tag."""
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(contextvars.copy_context().run, self.execute_tool, c["tool_name"], c.get("arguments", {}),
                            allowed_registries, thread_id=thread_id, mode=mode, security_mode=security_mode,
                            task=task, tag=tag, review=review, **audit)
                for c in calls
            ]
            return [f.result() for f in futures]

@lru_cache(maxsize=1)
def get_registry_manager() -> ToolRegistryManager:
    return ToolRegistryManager()
