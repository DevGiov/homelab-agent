"""Step deterministico: un tool del registry con parametri risolti, sotto guardrail e audit."""
import json
from typing import Any

from app.automations.steps.base import Outcome, StepContext, completed, failed, waiting_approval
from app.automations.templating import resolve_parameters
from app.security import approvals, auto_review, flows
from app.security.flows import Label
from app.security.provenance import RUN_DATA_ORIGIN, Provenance

# Nomi con cui i template e gli LLM chiedono il salvataggio di un report: tutti equivalgono a save_artifact
ARTIFACT_TOOL_ALIASES = {"file_write", "write_file", "save_file", "save_report", "save_briefing_artifact"}


def allowed_tools(policy_tools) -> set:
    allowed = set(policy_tools or [])
    if allowed & (ARTIFACT_TOOL_ALIASES | {"save_artifact"}):
        allowed |= ARTIFACT_TOOL_ALIASES | {"save_artifact"}
    return allowed


def review_request(automation: Any, step: Any) -> str:
    """La richiesta per il revisore della modalità auto (W15): la definizione dell'automazione e dello step come è
    salvata, mai i dati letti dagli step precedenti (pagine, email, risultati), che il revisore non deve vedere."""
    parts = [f"Automazione '{automation.name}'"]
    if automation.description:
        parts.append(f"Descrizione: {automation.description}")
    parts.append(f"Step '{step.name}'")
    if step.prompt_template:
        parts.append(f"Istruzioni dello step: {step.prompt_template}")
    elif step.action_or_tool:
        params = json.dumps(step.parameters or {}, ensure_ascii=False, default=str)
        parts.append(f"Tool dello step: {step.action_or_tool} con parametri {params}")
    return "\n".join(parts)


def written_by_user(automation: Any) -> bool:
    """La definizione l'ha scritta l'utente (Web UI, API, codice), non il modello con i tool delle automazioni."""
    source = getattr(automation.source_type, "value", automation.source_type)
    return source != "agent" and automation.created_by != "agent"


# Etichetta della definizione di un'automazione per il revisore: configurazione dell'utente (revisione di W15, M6)
DEFINITION_TAG = flows.tag_of(Label.INTERNAL, "automazione:definizione")
# Quanto testo dei dati della run (output degli step, payload del trigger) entra nel confronto della provenienza
MAX_DATA_CHARS = 200_000


def step_provenance(ctx: StepContext) -> Provenance:
    """La provenienza degli argomenti di uno step (revisione di W15, S1): i parametri risolti dai template portano i dati
    della run (output degli step precedenti, payload del trigger), che non sono dell'utente; è dell'utente la
    definizione dello step. Così un permesso già dato non copre una modifica con testo venuto da quei dati, e in
    modalità auto la classe è `untrusted_args`."""
    data = {k: v for k, v in (ctx.data or {}).items() if k != "tag"}
    text = json.dumps(data, ensure_ascii=False, default=str)[:MAX_DATA_CHARS]
    return Provenance(untrusted=((RUN_DATA_ORIGIN, text),), trusted=(review_request(ctx.automation, ctx.step),))


def run(ctx: StepContext) -> Outcome:
    step, automation, run_ = ctx.step, ctx.automation, ctx.run
    tool_name = step.action_or_tool
    if not tool_name:
        raise ValueError(f"Step '{step.step_id}' non specifica 'action_or_tool'.")
    if tool_name in ARTIFACT_TOOL_ALIASES:
        tool_name = "save_artifact"

    policy = automation.permission_policy
    if policy.allowed_tools and tool_name not in allowed_tools(policy.allowed_tools):
        raise PermissionError(f"Tool '{tool_name}' non autorizzato dalla policy dell'automazione.")

    params = resolve_parameters(step.parameters, ctx.data)
    params.update({"run_id": run_.run_id, "step_run_id": ctx.step_run_id,
                   "_run_id": run_.run_id, "_step_run_id": ctx.step_run_id})

    if run_.is_dry_run:
        return completed({"dry_run": True, "simulated_tool": tool_name, "parameters": params},
                         [{"tool_name": tool_name, "args": params, "dry_run": True}])

    # L'utente ha già approvato questo step (gate o richiesta del guardrail): resta solo il blocco Tier 1
    approved_request = None
    if ctx.resume:
        approved_request = approvals.approved_request_for(ctx.resume["request_id"], tool_name, params, run_.associated_thread_id, "act")

    res = ctx.registry_manager.execute_tool(
        tool_name,
        params,
        allowed_registries=policy.allowed_registries,
        thread_id=run_.associated_thread_id,
        mode="act",
        security_mode=policy.security_mode,
        task=f"Automation {automation.name} Step {step.name}",
        automation_id=automation.id,
        run_id=run_.run_id,
        step_run_id=ctx.step_run_id,
        approved_request=approved_request,
        tag=ctx.data.get("tag"),
        provenance=step_provenance(ctx),
        review=auto_review.ReviewContext(run_id=run_.run_id, request=review_request(automation, step),
                                         provider=automation.provider, model=automation.model,
                                         request_kind="automation", request_trusted=written_by_user(automation),
                                         request_tag=DEFINITION_TAG),
    )
    tool_calls = [{"tool_name": tool_name, "args": params, "result": res}]

    if isinstance(res, dict):
        if res.get("approval_required"):
            approvals.bind_to_run(res.get("request_id"), run_.run_id, ctx.step_run_id, db_path=ctx.db_path)
            return waiting_approval(res.get("request_id"), res, tool_calls)
        if res.get("blocked_by_guardrail"):
            return failed(f"Azione bloccata categoricamente dal guardrail di sicurezza: {res.get('error')}", res, tool_calls)
        if res.get("error"):
            return failed(f"Errore esecuzione tool '{tool_name}': {res.get('error')}", res, tool_calls)
    return completed(res, tool_calls)
