"""Motore di esecuzione a stati finiti (Durable Step Runner) per Automations & Loops.

Esegue workflow sequenziali salvando su DB ogni step, si ferma in WAITING_APPROVAL senza
bloccare e riprende alla conferma. La logica dei singoli tipi di step sta in `automations/steps/`,
il rendering dei template in `automations/templating.py`.

Notifiche (C3, docs/tasks/T2_CONTRACT.md punto 4): alla fine di una run, e quando aspetta un'approvazione, il runner
legge la `NotificationPolicy` e chiama il hub dei canali (mai un canale direttamente) per ogni canale della policy che è
registrato. Il contenuto passa il controllo con il tag della run; una run di prova non notifica.
"""
import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.agent import turn_checkpoints
from app.automations.circuit_breaker import CircuitBreakerManager
from app.automations.db import approvals as approvals_db
from app.automations.db import definitions as definitions_db
from app.automations.db import runs as runs_db
from app.automations.models import (
    AutomationDefinition,
    AutomationRun,
    Budget,
    RunStatus,
    StepRun,
    TriggerType,
    WorkflowStepDefinition,
)
from app.automations.run_secrets import collect_secrets
from app.automations.steps import Outcome, StepContext, select_handler, select_resume_handler
from app.observability.turns import observe_turn
from app.registry.manager import get_registry_manager
from app.security import approvals, detectors, flows
from app.security.flows import Tag

logger = logging.getLogger("automations.runner")

FINAL_STATUSES = (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.BLOCKED)
# Esito della run nelle metriche: approvazione, pausa e annullamento sono interruzioni, non errori
_TURN_STATUS = {
    RunStatus.COMPLETED: "ok",
    RunStatus.FAILED: "error",
    RunStatus.BLOCKED: "error",
    RunStatus.EXHAUSTED: "error",
}


def _effective_inputs(auto_def: AutomationDefinition, run: AutomationRun) -> Dict[str, Any]:
    """Parametri di default dell'automazione sovrascritti dal payload del trigger (anche `inputs`/`parameters`)."""
    payload = dict(run.trigger_payload or {})
    overrides: Dict[str, Any] = {}
    for key in ("inputs", "parameters"):
        if isinstance(payload.get(key), dict):
            overrides.update(payload[key])
    return {**dict(auto_def.parameters or {}), **payload, **overrides}


def _budget_exceeded(budget: Budget, elapsed_sec: float, total_tokens: int) -> Optional[str]:
    if elapsed_sec > budget.max_duration_seconds:
        return f"Timeout globale run superato: {elapsed_sec:.1f}s > {budget.max_duration_seconds}s"
    if total_tokens > budget.max_tokens:
        return f"Tetto massimo token superato: {total_tokens} > {budget.max_tokens}"
    return None


def _next_step_id(steps: List[WorkflowStepDefinition], current_step_id: str) -> Optional[str]:
    ids = [s.step_id for s in steps]
    if current_step_id not in ids:
        return None
    idx = ids.index(current_step_id)
    return ids[idx + 1] if idx + 1 < len(ids) else None



def _trigger_tag(run: AutomationRun) -> Tag:
    """Un webhook porta dati scritti da altri: `internal` e non attendibili (design, tabella 4.1)."""
    trigger = str(getattr(run.trigger_type, "value", run.trigger_type) or "")
    if trigger == "webhook" and run.trigger_payload:
        return flows.tag_of(flows.Label.INTERNAL, "automazione:webhook", untrusted=True)
    return flows.PUBLIC_TAG


def _step_tag(step_run: Any) -> Tag:
    """Tag di uno step completato, ricavato da ciò che è salvato: i tool chiamati e l'etichetta della risposta."""
    tags = [flows.result_tag(c.get("tool_name", ""), c.get("args") or {}, c.get("result"))
            for c in (step_run.tool_calls or []) if isinstance(c, dict) and c.get("tool_name") and not c.get("dry_run")]
    output = step_run.output_payload if isinstance(step_run.output_payload, dict) else {}
    if output.get("sensitivity"):
        tags.append(flows.join(output["sensitivity"]))
    return flows.join(*tags)

SUCCESS_TEXT = "Automazione «{name}»: fatta."
FAILURE_TEXT = "Automazione «{name}»: non riuscita — {error}."
FAILURE_SHORT = "Automazione «{name}»: non riuscita."
EXPIRED_ONCE = "Nessuna conferma in tempo: l'azione non è stata eseguita. Riavvia l'automazione per chiederla di nuovo"
OUTPUT_PREVIEW = 1500
_FAILED = (RunStatus.FAILED, RunStatus.BLOCKED, RunStatus.EXHAUSTED)


def _run_tag(run: AutomationRun) -> Tag:
    """Il tag della run per ciò che esce verso un canale: il trigger e ogni step eseguito (anche quello fallito)."""
    return flows.join(_trigger_tag(run), *(_step_tag(s) for s in run.step_runs))


def _checkpoint_tag(request_id: str) -> Optional[Dict[str, Any]]:
    """Il tag del loop o del piano sospeso sulla richiesta (uno step agentico): gli argomenti li ha scritti lui."""
    checkpoint = turn_checkpoints.load(request_id)
    if not checkpoint:
        return None
    state = checkpoint.get("state") or {}
    return state.get("tag") if checkpoint.get("kind") == "plan" else (state.get("constructor") or {}).get("tag")


def _shorten(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _final_output(run: AutomationRun) -> str:
    """L'output dell'ultimo step completato, come testo accorciato e senza segreti."""
    done = [s for s in run.step_runs if s.status == RunStatus.COMPLETED]
    output = done[-1].output_payload if done else None
    if isinstance(output, dict) and isinstance(output.get("text"), str):
        text = output["text"]
    elif isinstance(output, str):
        text = output
    elif output is None:
        return ""
    else:
        text = json.dumps(output, ensure_ascii=False, default=str)
    return detectors.redact_secrets(_shorten(text, OUTPUT_PREVIEW))[0]


class AutomationRunner:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path
        self.registry_manager = get_registry_manager()
        self.circuit_breaker = CircuitBreakerManager(db_path=self.db_path)

    # --- caricamento ----------------------------------------------------------

    def _load_run(self, run_id: str) -> AutomationRun:
        run_dict = runs_db.get_run(run_id, db_path=self.db_path)
        if not run_dict:
            raise ValueError(f"Run '{run_id}' non trovata.")
        return AutomationRun(**run_dict)

    def _load_definition(self, automation_id: str) -> Optional[AutomationDefinition]:
        definition = definitions_db.get_definition(automation_id, db_path=self.db_path)
        return AutomationDefinition(**definition) if definition else None

    # --- ciclo di vita della run ----------------------------------------------

    def start_run(
        self,
        automation_id: str,
        trigger_type: TriggerType = TriggerType.MANUAL,
        trigger_payload: Optional[Dict[str, Any]] = None,
        dry_run: bool = False,
        associated_thread_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        trigger_id: Optional[str] = None,
    ) -> AutomationRun:
        """Crea ed inizializza una nuova run su database in stato PENDING (o BLOCKED dal circuit breaker)."""
        payload = dict(trigger_payload or {})
        if trigger_id and "trigger_id" not in payload:
            payload["trigger_id"] = trigger_id

        auto_def = self._load_definition(automation_id)
        if not auto_def:
            raise ValueError(f"Automazione '{automation_id}' non trovata.")
        if not auto_def.enabled and trigger_type != TriggerType.MANUAL:
            raise ValueError(f"Automazione '{automation_id}' è disabilitata.")

        idemp_key = idempotency_key or f"{automation_id}_{time.time()}_{uuid.uuid4().hex[:6]}"
        existing = runs_db.get_run_by_idempotency_key(idemp_key, db_path=self.db_path)
        if existing and existing["status"] in ("pending", "running", "completed"):
            logger.info(f"Run con idempotency_key '{idemp_key}' già registrata. Ritorno istanza esistente.")
            return self._load_run(existing["run_id"])

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        run_data = {
            "run_id": run_id,
            "automation_id": automation_id,
            "version_applied": auto_def.version,
            "trigger_type": trigger_type.value if hasattr(trigger_type, "value") else str(trigger_type),
            "trigger_payload": payload,
            "status": RunStatus.PENDING.value,
            "current_step_id": auto_def.workflow.initial_step_id,
            "is_dry_run": dry_run,
            "idempotency_key": idemp_key,
            "associated_thread_id": associated_thread_id,
        }

        allowed, reason = self.circuit_breaker.check_execution_allowed(automation_id, budget=auto_def.budget)
        if not allowed:
            logger.warning(f"Esecuzione automazione '{automation_id}' bloccata dal circuit breaker: {reason}")
            run_data.update({"status": RunStatus.BLOCKED.value, "error_message": reason})
        else:
            logger.info(f"Run '{run_id}' creata per automazione '{automation_id}' (dry_run={dry_run})")

        runs_db.create_run(run_data, db_path=self.db_path)
        return AutomationRun(**run_data)

    def execute_run(self, run_id: str, resume: Optional[Dict[str, Any]] = None) -> AutomationRun:
        """Esegue sequenzialmente gli step della run fino a completamento, blocco o approval, misurandola come un turno.
        `resume`: la decisione su una richiesta di approvazione dello step corrente, che riparte da lì."""
        before = self._stored_status(run_id)
        with observe_turn(run_id, "automation") as turn:
            run = self._execute_steps(run_id, resume)
            turn.mode = run.automation_id
            turn.status = _TURN_STATUS.get(run.status, "stopped")
        # Una run già finita prima di questa chiamata non notifica di nuovo
        if before not in {s.value for s in FINAL_STATUSES}:
            self._notify(run_id)
        return run

    def _execute_steps(self, run_id: str, resume: Optional[Dict[str, Any]] = None) -> AutomationRun:
        run = self._load_run(run_id)
        if run.status in FINAL_STATUSES:
            return run

        auto_def = self._load_definition(run.automation_id)
        if not auto_def:
            raise ValueError(f"Definizione '{run.automation_id}' mancante per run '{run_id}'.")

        runs_db.update_run_status(run_id, RunStatus.RUNNING.value, db_path=self.db_path)
        run.status = RunStatus.RUNNING

        default_params = dict(auto_def.parameters or {})
        data: Dict[str, Any] = {
            "inputs": _effective_inputs(auto_def, run),
            "config": default_params,
            "secrets": collect_secrets(auto_def, db_path=self.db_path),
            "steps": {s.step_id: {"output": s.output_payload} for s in run.step_runs if s.status == RunStatus.COMPLETED},
            "is_dry_run": run.is_dry_run,
            "run_id": run_id,
            "automation_id": run.automation_id,
        }
        # Sensibilità della run: i valori scritti nella definizione sono una scelta dell'autore (public); salgono i
        # dati letti dagli step (risultati dei tool, risposte degli step agentici) e il payload di un webhook
        data["tag"] = flows.join(_trigger_tag(run), *(_step_tag(s) for s in run.step_runs
                                                      if s.status == RunStatus.COMPLETED)).to_dict()
        steps_map = {s.step_id: s for s in auto_def.workflow.steps}
        current_step_id = run.current_step_id or auto_def.workflow.initial_step_id
        start_time = time.monotonic()
        total_tokens = run.total_tokens

        while current_step_id:
            # Pausa e annullamento sono cooperativi: l'API cambia lo stato su DB, il runner lo legge tra uno step e l'altro
            db_status = (runs_db.get_run(run_id, db_path=self.db_path) or {}).get("status")
            if db_status == RunStatus.PAUSED.value:
                logger.info(f"Run '{run_id}' congelata in PAUSA prima dello step '{current_step_id}'.")
                runs_db.update_run_status(run_id, RunStatus.PAUSED.value, current_step_id=current_step_id, db_path=self.db_path)
                run.status, run.current_step_id = RunStatus.PAUSED, current_step_id
                return run
            if db_status == RunStatus.CANCELLED.value:
                logger.info(f"Run '{run_id}' annullata dall'utente.")
                run.status = RunStatus.CANCELLED
                return run

            step_def = steps_map.get(current_step_id)
            if not step_def:
                logger.error(f"Step '{current_step_id}' non trovato nel workflow.")
                runs_db.update_run_status(run_id, RunStatus.FAILED.value, error_message=f"Step '{current_step_id}' mancante", db_path=self.db_path)
                run.status = RunStatus.FAILED
                break

            exceeded = _budget_exceeded(auto_def.budget, time.monotonic() - start_time, total_tokens)
            if exceeded:
                logger.warning(f"Run '{run_id}': {exceeded}")
                runs_db.update_run_status(run_id, RunStatus.EXHAUSTED.value, error_message=exceeded, db_path=self.db_path)
                run.status = RunStatus.EXHAUSTED
                break

            already_done = next((s for s in run.step_runs if s.step_id == current_step_id and s.status == RunStatus.COMPLETED), None)
            if already_done:
                data["steps"][current_step_id] = {"output": already_done.output_payload}
                current_step_id = _next_step_id(auto_def.workflow.steps, current_step_id)
                continue

            step_run = self._run_step(run, step_def, data, auto_def, resume)
            resume = None
            total_tokens += step_run.tokens_consumed

            if step_run.status == RunStatus.WAITING_APPROVAL:
                logger.info(f"Run '{run_id}' sospesa su step '{current_step_id}' in attesa di approvazione.")
                runs_db.update_run_status(
                    run_id, RunStatus.WAITING_APPROVAL.value,
                    current_step_id=current_step_id, total_tokens=total_tokens, db_path=self.db_path,
                )
                return self._load_run(run_id)

            if step_run.status == RunStatus.FAILED:
                logger.warning(f"Run '{run_id}' fallita su step '{current_step_id}': {step_run.error_message}")
                self.circuit_breaker.record_failure(auto_def.id, step_run.error_message or "Fallimento step")
                runs_db.update_run_status(
                    run_id, RunStatus.FAILED.value,
                    current_step_id=current_step_id,
                    error_message=step_run.error_message,
                    total_tokens=total_tokens,
                    total_duration_ms=int((time.monotonic() - start_time) * 1000),
                    db_path=self.db_path,
                )
                return self._load_run(run_id)

            data["steps"][current_step_id] = {"output": step_run.output_payload}
            data["tag"] = flows.join(data["tag"], _step_tag(step_run)).to_dict()
            current_step_id = _next_step_id(auto_def.workflow.steps, current_step_id)

        if run.status not in (RunStatus.FAILED, RunStatus.EXHAUSTED, RunStatus.BLOCKED):
            # Un annullamento arrivato durante l'ultimo step non va sovrascritto da `completed` (ISS-44)
            if (runs_db.get_run(run_id, db_path=self.db_path) or {}).get("status") == RunStatus.CANCELLED.value:
                logger.info(f"Run '{run_id}' annullata dall'utente durante l'ultimo step: resta annullata.")
                run.status = RunStatus.CANCELLED
                return self._load_run(run_id)
            self.circuit_breaker.record_success(auto_def.id)
            total_duration_ms = int((time.monotonic() - start_time) * 1000)
            runs_db.update_run_status(
                run_id, RunStatus.COMPLETED.value,
                current_step_id=None, total_tokens=total_tokens, total_duration_ms=total_duration_ms, db_path=self.db_path,
            )
            logger.info(f"Run '{run_id}' completata con successo ({total_duration_ms}ms, {total_tokens} tokens).")

        return self._load_run(run_id)

    def _run_step(
        self,
        run: AutomationRun,
        step_def: WorkflowStepDefinition,
        data: Dict[str, Any],
        auto_def: AutomationDefinition,
        resume: Optional[Dict[str, Any]] = None,
    ) -> StepRun:
        """Esegue uno step registrando su DB lo StepRun prima (RUNNING) e dopo (esito)."""
        step_run = StepRun(
            step_run_id=f"sr_{run.run_id}_{step_def.step_id}",
            run_id=run.run_id,
            step_id=step_def.step_id,
            status=RunStatus.RUNNING,
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        runs_db.save_step_run(step_run.model_dump(mode="json"), db_path=self.db_path)
        runs_db.update_run_status(run.run_id, RunStatus.RUNNING.value, current_step_id=step_def.step_id, db_path=self.db_path)

        try:
            outcome = self._execute_step(step_def, data, auto_def, run, resume)
        except Exception as e:
            logger.error(f"Errore esecuzione step '{step_def.step_id}': {e}", exc_info=True)
            outcome = {"status": RunStatus.FAILED, "error_message": str(e), "tokens": 0, "output": None}

        step_run.status = outcome.get("status", RunStatus.COMPLETED)
        step_run.completed_at = datetime.now(timezone.utc).isoformat()
        step_run.output_payload = outcome.get("output")
        step_run.error_message = outcome.get("error_message")
        step_run.tool_calls = outcome.get("tool_calls", [])
        step_run.tokens_consumed = outcome.get("tokens", 0)
        step_run.approval_request_id = outcome.get("approval_request_id")
        runs_db.save_step_run(step_run.model_dump(mode="json"), db_path=self.db_path)
        return step_run

    def _execute_step(
        self,
        step_def: WorkflowStepDefinition,
        data: Dict[str, Any],
        auto_def: AutomationDefinition,
        run: AutomationRun,
        resume: Optional[Dict[str, Any]] = None,
    ) -> Outcome:
        ctx = StepContext(step=step_def, automation=auto_def, run=run, data=data,
                          registry_manager=self.registry_manager, db_path=self.db_path, resume=resume)
        return (select_resume_handler(step_def) if resume else select_handler(step_def))(ctx)

    # --- notifiche (C3) -------------------------------------------------------

    def _stored_status(self, run_id: str) -> Optional[str]:
        """Lo stato salvato della run prima di eseguirla: una run già finita non notifica di nuovo."""
        try:
            return (runs_db.get_run(run_id, db_path=self.db_path) or {}).get("status")
        except sqlite3.Error as e:
            logger.warning(f"Stato della run '{run_id}' non letto: {e}")
            return None

    def _notify(self, run_id: str) -> None:
        """L'esito della run, o la sua richiesta di approvazione, ai canali della policy (C3), letti da ciò che è
        salvato. Un errore qui non tocca la run."""
        try:
            run = self._load_run(run_id)
            if run.is_dry_run:
                return
            auto_def = self._load_definition(run.automation_id)
            if auto_def is not None:
                self._notify_channels(run, auto_def)
        except Exception as e:
            logger.error(f"Notifica della run '{run_id}' non inviata: {e}", exc_info=True)

    def _notify_channels(self, run: AutomationRun, auto_def: AutomationDefinition) -> None:
        from app.channels.hub import get_hub

        policy = auto_def.notification_policy
        hub = get_hub()
        # `ui_inbox` e i canali non configurati non sono registrati nel hub: si saltano
        channels = [c for c in dict.fromkeys(policy.channels) if hub.get(c) is not None]
        if not channels:
            return
        tag = _run_tag(run)
        name = auto_def.name
        if run.status == RunStatus.WAITING_APPROVAL:
            if not policy.on_approval_needed:
                return
            request_id = run.pending_approval_id or next(
                (s.approval_request_id for s in reversed(run.step_runs)
                 if s.status == RunStatus.WAITING_APPROVAL and s.approval_request_id), None)
            if not request_id:
                return
            details = approvals_db.get_automation_approval(request_id, db_path=self.db_path)
            tag = flows.join(tag, _checkpoint_tag(request_id))
            for channel in channels:
                hub.ask_approval(channel, None, request_id, tag, run_id=run.run_id, details=details)
            return
        if run.status == RunStatus.COMPLETED and policy.on_success:
            output = _final_output(run)
            text = SUCCESS_TEXT.format(name=name) + (f"\n\n{output}" if output else "")
            withheld = SUCCESS_TEXT.format(name=name)
        elif run.status in _FAILED and policy.on_failure:
            error = _shorten(run.error_message or "errore sconosciuto", OUTPUT_PREVIEW).rstrip(".")
            text = FAILURE_TEXT.format(name=name, error=detectors.redact_secrets(error)[0])
            withheld = FAILURE_SHORT.format(name=name)
        else:
            return
        for channel in channels:
            hub.notify(channel, None, text, tag, run_id=run.run_id, withheld=withheld)

    # --- approvazioni e pausa -------------------------------------------------

    def resume_run(self, run_id: str, approval_id: str, action: str = "approve", resolved_by: str = "user") -> AutomationRun:
        """Risolve l'approvazione pendente e riprende la run dallo step in attesa."""
        self._load_run(run_id)

        resolved = approvals_db.resolve_automation_approval(approval_id, action, resolved_by=resolved_by, db_path=self.db_path)
        if not resolved:
            raise ValueError(f"Approvazione '{approval_id}' non trovata o già risolta.")

        # Anche la richiesta del guardrail in memoria, se c'è: non deve restare tra le pendenti della chat
        approvals.resolve_approval(approval_id, action=action, resolved_by=resolved_by)

        denied = action.lower() in ("deny", "false", "refuse")
        # Uno step agentico sospeso riprende anche dopo un rifiuto: il modello lo vede e può proseguire senza quel tool
        if denied and not turn_checkpoints.load(approval_id):
            runs_db.update_run_status(
                run_id, RunStatus.BLOCKED.value, error_message=f"Azione negata dall'utente ({resolved_by})", db_path=self.db_path,
            )
            self._notify(run_id)
            return self._load_run(run_id)

        logger.info(f"Approvazione '{approval_id}' {'negata' if denied else 'concessa'}. Ripresa esecuzione run '{run_id}'...")
        return self.execute_run(run_id, {"request_id": approval_id, "approved": not denied, "resolved_by": resolved_by})

    def expire_waiting(self) -> List[str]:
        """Le run ferme su una richiesta che vale una volta sola (`approvals.is_once`) e che è scaduta: finiscono, e la
        notifica dice perché. Due minuti passano in fretta, e una run in attesa di una richiesta scaduta non si potrebbe
        più approvare. Le altre richieste hanno 24 ore e restano come sono."""
        ended = []
        for row in runs_db.list_runs(status=RunStatus.WAITING_APPROVAL.value, limit=500, db_path=self.db_path):
            run = self._load_run(row["run_id"])
            request_id = next((s.approval_request_id for s in reversed(run.step_runs)
                               if s.status == RunStatus.WAITING_APPROVAL and s.approval_request_id), None)
            request = approvals_db.get_automation_approval(request_id, db_path=self.db_path) if request_id else None
            if not request or not approvals.is_once(request.get("command_prefix")):
                continue
            if not approvals.expire_if_past_deadline(request_id):
                continue
            turn_checkpoints.delete(request_id)
            runs_db.update_run_status(run.run_id, RunStatus.FAILED.value, error_message=EXPIRED_ONCE, db_path=self.db_path)
            self._notify(run.run_id)
            ended.append(run.run_id)
        return ended

    def pause_run(self, run_id: str) -> Dict[str, Any]:
        """Richiede la messa in pausa cooperativa di una run in corso."""
        run = self._load_run(run_id)
        if run.status not in (RunStatus.RUNNING, RunStatus.PENDING):
            raise ValueError(f"Impossibile mettere in pausa una run in stato '{run.status.value}'.")

        runs_db.update_run_status(run_id, RunStatus.PAUSED.value, db_path=self.db_path)
        logger.info(f"Stato della run '{run_id}' impostato a PAUSED.")
        return {"paused": True, "run_id": run_id, "status": RunStatus.PAUSED.value}

    def resume_paused_run(self, run_id: str) -> AutomationRun:
        """Riprende l'esecuzione di una run precedentemente messa in pausa."""
        run = self._load_run(run_id)
        if run.status != RunStatus.PAUSED:
            raise ValueError(f"La run '{run_id}' non è in pausa (stato attuale: {run.status.value}).")

        runs_db.update_run_status(run_id, RunStatus.RUNNING.value, db_path=self.db_path)
        logger.info(f"Ripresa esecuzione della run in pausa '{run_id}'...")
        return self.execute_run(run_id)
