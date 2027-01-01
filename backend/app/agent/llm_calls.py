"""Chiamate LLM del grafo: streaming verso la sessione SSE corrente e output strutturato validato."""
import contextvars
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from app.agent.agent_prompts import RICH_ANSWER_RULE
from app.agent.stream_session import StreamSession, current_session_var, turn_stopped
from app.agent.tool_images import TurnImages
from app.agent.turn_reasoning import service_level
from app.core import image_utils
from app.core.text_utils import strip_thinking
from app.llm import costs, gpu_reservation, llm_errors, roles
from app.llm.providers import (
    STOP_STREAM,
    LLMProvider,
    LLMUnavailableError,
    ProviderUnavailableError,
    accepts_images,
    fallback_provider_name,
    get_provider,
)
from app.llm.reasoning import Level, interleaved_for, resolve
from app.security import provider_grant
from app.security.flows import Destination, Label, Tag, can_flow, join
from app.tasks import gate
from app.users import roles as user_roles

logger = logging.getLogger("graph")

stream_queue = contextvars.ContextVar("stream_queue", default=None)
stream_reasoning_phase_count = contextvars.ContextVar("stream_reasoning_phase_count", default=0)
# Riga di stile del canale da cui arriva il turno (Capabilities.style_hint): None per la Web UI. Impostata dal lavoratore
# del turno (api.agent_runner.start_turn), la riceve ogni chiamata con ruolo `answer`
channel_style_var = contextvars.ContextVar("channel_style_var", default=None)
# True per i turni della Web UI (nessun canale): le risposte ricevono anche la regola sui blocchi `chart` e `mermaid`
# (agent_prompts.RICH_ANSWER_RULE). Impostata dal lavoratore del turno e da quello del task, come `channel_style_var`
rich_answer_var = contextvars.ContextVar("rich_answer_var", default=False)
# Riga in più dei turni nella conversazione di un progetto (app.projects.execution.thread_instruction): None altrove.
# La ricevono le risposte e anche la scelta dei tool e il piano, perché l'agente deve saperlo mentre lavora
turn_instruction_var = contextvars.ContextVar("turn_instruction_var", default=None)
INSTRUCTION_ROLES = (roles.ANSWER, roles.SELECT_TOOL, roles.PLAN)


class LLMCallFailed(LLMUnavailableError):
    """Una chiamata al modello è fallita: `kind` è il `error_kind` del risultato (model_unavailable, parameter_rejected,
    overloaded, server_error; None = generico), che decide la frase per l'utente. `partial`: il testo che l'utente aveva
    già visto quando lo stream è fallito."""

    def __init__(self, reason: str, kind: Optional[str] = None, partial: str = ""):
        super().__init__(reason)
        self.kind = kind
        self.partial = partial


FALLBACK_LABEL = "label"
FALLBACK_BUDGET = "budget"
FALLBACK_GPU = "gpu"


@dataclass(frozen=True)
class ProviderChoice:
    provider: LLMProvider
    model: Optional[str]  # None = il modello predefinito del provider
    fallback: Optional[str] = None  # `label` o `budget` se si è passati al provider di ripiego, `gpu` se dal locale a un cloud
    origin: Optional[str] = None  # il nome del provider da cui si è ripiegato


# Per quanto vale la lista dei modelli del provider locale letta per ROLE_MODELS
ROLE_LISTING_TTL = 60.0
_role_listing: Dict[str, Tuple[float, FrozenSet[str]]] = {}
_role_listing_lock = threading.Lock()


def _listed_models(provider: LLMProvider) -> FrozenSet[str]:
    """I modelli che il provider elenca, riletti al più ogni ROLE_LISTING_TTL secondi; insieme vuoto se non risponde."""
    now = time.monotonic()
    with _role_listing_lock:
        cached = _role_listing.get(provider.name)
        if cached and cached[0] > now:
            return cached[1]
    try:
        models = frozenset(provider.list_models())
    except Exception as e:
        logger.warning(f"Modelli di '{provider.name}' non leggibili per i ruoli di servizio: {e}")
        models = frozenset()
    with _role_listing_lock:
        _role_listing[provider.name] = (now + ROLE_LISTING_TTL, models)
    return models


def _role_choice(role: Optional[str]) -> Optional[ProviderChoice]:
    """Il modello configurato per il ruolo (ROLE_MODELS) sul provider di ripiego, se quel provider c'è e lo elenca."""
    from app.agent.role_config import role_models

    model = role_models().get(role) if role else None
    if not model:
        return None
    try:
        local = get_provider(fallback_provider_name())
    except ProviderUnavailableError:
        return None
    if not isinstance(local, LLMProvider) or model not in _listed_models(local):
        return None
    return ProviderChoice(local, model)


def choose_provider(model: Optional[str], tag: Tag, provider: Optional[LLMProvider] = None, *,
                    allow_fallback: bool = True, role: Optional[str] = None) -> ProviderChoice:
    """Il provider di una chiamata (docs/providers/PROVIDERS_DESIGN.md, 5.5 e 5.8). Si parte dal provider del turno e
    dal modello scelti dall'utente; si passa al provider di ripiego (impostazione, di base `llamacpp`), col suo modello
    predefinito, se:

    1. l'etichetta dei dati (`tag`) supera il livello effettivo del provider del turno: motivo `label`;
    2. altrimenti, la spesa del mese ha raggiunto il tetto del provider o quello totale: motivo `budget`.

    Nel verso opposto, se un gioco occupa la GPU del modello locale: motivo `gpu` (`_while_gpu_is_busy`).

    Se il provider del turno è già quello di ripiego non cambia nulla: l'etichetta troppo alta per lui resta un
    `FlowDenied` di `LLMProvider.chat`, l'ultima guardia. Nessuno dei due motivi vale se l'utente ha chiesto proprio
    questa risposta al provider scelto (app.security.provider_grant). Lo stesso se il ripiego non si può usare: per l'etichetta la
    chiamata resta sul suo provider e `chat` la nega; per il tetto è un LLMUnavailableError.

    `provider`: il provider già scelto da chi chiama direttamente `LLMProvider.chat` (router, titolo, ispezione delle
    immagini); senza, quello del turno. Anche quelle chiamate passano di qui: altrimenti con un provider cloud non
    avrebbero né il ripiego per l'etichetta né il tetto di spesa.

    `role`: con un modello configurato per quel ruolo (ROLE_MODELS) che il provider locale elenca, la chiamata va lì,
    prima di ogni altra regola: il provider locale riceve qualunque etichetta e non ha tetto di spesa. Non vale per chi
    non ammette ripieghi (`allow_fallback` False), che deve usare il modello del turno."""
    if allow_fallback:
        by_role = _role_choice(role)
        if by_role is not None:
            return by_role
    provider = provider if provider is not None else get_provider()
    fallback_name = fallback_provider_name()
    # Solo i provider veri: un'altra cosa passata al posto di un provider (nei test) non ha nome né livello
    if not isinstance(provider, LLMProvider) or provider.name == fallback_name:
        return _while_gpu_is_busy(provider, model, tag, allow_fallback)
    reason = None
    if not can_flow(tag, provider_grant.call_destination(provider.name, provider.destination(), tag)).allowed:
        reason = FALLBACK_LABEL
    elif not provider_grant.granted(provider.name, FALLBACK_BUDGET):
        try:
            if costs.ceiling_reached(provider.name):
                reason = FALLBACK_BUDGET
        except Exception as e:
            # Senza poter leggere la spesa non si può dire che il tetto regga: si resta sul provider di ripiego
            logger.warning(f"Tetto di spesa di '{provider.name}' non verificabile, uso il provider di ripiego: {e}")
            reason = FALLBACK_BUDGET
    if reason is None:
        return ProviderChoice(provider, model)
    if not allow_fallback:
        # Una chiamata che deve usare quel modello (il revisore della modalità auto): niente ripiego, fallisce
        raise LLMUnavailableError(f"Chiamata a '{provider.name}' non possibile ({reason}) e ripiego non ammesso")
    try:
        local = get_provider(fallback_name)
    except ProviderUnavailableError as e:
        if reason == FALLBACK_LABEL:
            logger.warning(f"Ripiego per l'etichetta impossibile ({e}): la chiamata a '{provider.name}' sarà negata")
            return ProviderChoice(provider, model)
        raise LLMUnavailableError(f"Tetto di spesa di '{provider.name}' raggiunto e ripiego non disponibile: {e}") from e
    logger.info(f"Chiamata a '{provider.name}' dirottata su '{local.name}': {reason}")
    return ProviderChoice(local, None, reason, provider.name)


def _user_turn() -> bool:
    """La chiamata serve a un turno che l'utente sta aspettando: non a un task, al lavoro in background o a un ospite."""
    sess = current_session_var.get()
    return sess is not None and sess.is_active() and gate.task_id_var.get() is None and user_roles.current() is None


def _while_gpu_is_busy(provider: LLMProvider, model: Optional[str], tag: Tag, allow_fallback: bool) -> ProviderChoice:
    """Un gioco occupa la GPU: il turno dell'utente passa a un cloud, se può ricevere questi dati e non ha raggiunto il
    tetto. Altrimenti si ferma dicendo perché. Il resto (background, task, ospiti, revisore) resta sul locale, che
    rifiuta col motivo del watchdog: niente spesa che l'utente non vede."""
    if not allow_fallback or not _user_turn() or not gpu_reservation.blocks(provider, model):
        return ProviderChoice(provider, model)
    busy = (gpu_reservation.current() or {}).get("message") or "GPU occupata"
    cloud = gpu_reservation.cloud()
    if cloud is None:
        raise LLMCallFailed(f"{busy}, e non c'è un modello cloud attivo che possa rispondere intanto.", llm_errors.GPU_BUSY)
    if not can_flow(tag, cloud.destination()).allowed:
        raise LLMCallFailed(f"{busy}. Questa richiesta usa dati che '{cloud.name}' non può ricevere: riprova alla fine della partita.", llm_errors.GPU_BUSY)
    try:
        over = costs.ceiling_reached(cloud.name)
    except Exception as e:
        logger.warning(f"Tetto di spesa di '{cloud.name}' non verificabile: {e}")
        over = True
    if over:
        raise LLMCallFailed(f"{busy}, e '{cloud.name}' ha raggiunto il tetto di spesa: riprova alla fine della partita.", llm_errors.GPU_BUSY)
    logger.info(f"GPU occupata: chiamata a '{provider.name}' passata a '{cloud.name}'")
    return ProviderChoice(cloud, None, FALLBACK_GPU, provider.name)


def recall_destination() -> Optional[Destination]:
    """La destinazione che limita la memoria richiamata dal turno (design 9.7): quella del provider del turno, con la
    stessa regola di `choose_provider`, se non può ricevere `private`. None se il provider riceve tutto (il provider di
    ripiego, o uno con livello `private`) o non si può usare: allora la memoria non si filtra."""
    try:
        provider = get_provider()
    except ProviderUnavailableError:
        return None
    if not isinstance(provider, LLMProvider):
        return None
    if provider.name == fallback_provider_name():
        # Con la GPU occupata risponde un cloud: la memoria che non può ricevere fermerebbe il turno
        cloud = gpu_reservation.cloud() if _user_turn() and gpu_reservation.blocks(provider, None) else None
        if cloud is None:
            return None
        provider = cloud
    destination = provider.destination()
    return destination if destination.clearance < Label.PRIVATE else None


def call_llm(
    prompt: str,
    system_prompt: str = None,
    max_tokens: int = 4096,
    temperature: Optional[float] = None,
    thinking: Level = "off",
    model: Optional[str] = None,
    stream_mode: str = "all",  # "all" | "reasoning_only" | "content_only" | "none"
    reasoning_phase: Optional[str] = None,
    images: Optional[List[str]] = None,
    json_schema: Optional[dict] = None,
    history: Optional[List[dict]] = None,
    tools: Optional[List[dict]] = None,
    images_with_history: bool = False,
    tool_images: Optional[TurnImages] = None,
    *,
    tag: Tag,
    role: str,
    fallback: bool = True,
    draft_limit: Optional[int] = None,
) -> dict:
    """`history`: messaggi dei passi precedenti del turno (assistente con `reasoning_content` e `tool_calls`, risultati
    dei tool), dopo il messaggio utente: il template li rende nel formato del modello e ne conserva il pensiero.

    `tools`: le funzioni del catalogo (tool calling nativo, `tool_choice` auto). Il risultato porta `tool_calls` se il
    modello ne chiama, e `tools_unsupported` se il modello o il provider non li accettano (chi chiama ripiega).
    `images_with_history`: la chiamata che scrive anche la risposta guarda l'immagine a ogni passo, non solo senza storico.

    `tool_images`: le immagini restituite dai tool nel turno (app.agent.tool_images). Vanno al posto dei loro segnaposto in
    `history`, o in fondo al messaggio dell'utente se lo storico è testo; un modello che non vede le immagini riceve una
    riga. Portano la loro etichetta nella chiamata. Se il server rifiuta la richiesta per colpa loro, si ripete senza.

    `tag`: sensibilità di tutto ciò che va nel prompt (app.security.flows), obbligatoria come in LLMProvider.chat.

    `role`: scopo della chiamata (app.llm.roles), obbligatorio e passato al provider.

    `fallback`: False per una chiamata che non deve passare al provider di ripiego (etichetta o tetto di spesa): in
    quel caso fallisce con LLMUnavailableError.

    `draft_limit`: il testo di questa chiamata è una bozza che chi chiama butterà. Dopo questi caratteri di prosa senza
    chiamate a tool la generazione si ferma e il risultato ha `cut`. Solo sul motore locale: un provider cloud dice i
    token usati, e quindi la spesa, solo alla fine."""
    messages = []
    if tool_images:
        tag = join(tag, tool_images.tag)

    # `thinking` è il livello della fase (app.agent.turn_reasoning), tradotto dal profilo del modello (app.llm.reasoning).
    # Una chiamata di servizio che non ragiona riceve il livello configurato per il suo ruolo, se c'è
    if thinking == "off":
        thinking = service_level(role)
    choice = choose_provider(model, tag, allow_fallback=fallback, role=role)
    provider = choice.provider
    effective_model = provider.effective_model(choice.model)
    if not getattr(provider, "reasoning_controls", True):
        # Un provider senza profili di ragionamento riceve richieste che non ragionano: niente istruzione né budget
        thinking = "off"
    reasoning = resolve(effective_model, thinking, temperature=temperature)
    if reasoning.enabled:
        thinking_instruction = (
            "IMPORTANTE: Il sistema di inferenza gestisce automaticamente il tuo processo di ragionamento tramite il meccanismo nativo di thinking. "
            "NON includere processi di pensiero, analisi intermedie, note di self-correction o passi di ragionamento nel testo della tua risposta. "
            "La tua risposta deve contenere SOLO il contenuto finale destinato all'utente."
        )
        if system_prompt:
            system_prompt = f"{system_prompt}\n\n{thinking_instruction}"
        else:
            system_prompt = thinking_instruction

    # Una sola riga, aggiunta alla fine del system prompt di ogni risposta all'utente (chat, sintesi, risposta diretta)
    if role == roles.ANSWER:
        for line in (channel_style_var.get(), RICH_ANSWER_RULE if rich_answer_var.get() else None):
            if line:
                system_prompt = f"{system_prompt}\n\n{line}" if system_prompt else line

    instruction = turn_instruction_var.get()
    if instruction and role in INSTRUCTION_ROLES:
        system_prompt = f"{system_prompt}\n\n{instruction}" if system_prompt else instruction

    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    # Multimodal image handling. Il messaggio con l'immagine è l'ultimo: una chiamata con `history` (i passi del turno
    # dopo il messaggio utente) non porta i pixel, vedono l'immagine solo le chiamate che la guardano
    sees_images = bool(images) and accepts_images(provider, effective_model)
    if sees_images and history and not images_with_history:
        logger.warning(f"Chiamata '{role}' con immagini e cronologia: le immagini non vengono inviate")
        images = None
    if images and len(images) > 0:
        if sees_images:
            user_content_parts = [{"type": "text", "text": prompt}]
            for img in images:
                try:
                    normalized_img = image_utils.normalize_image_data_url(img)
                except Exception as e:
                    logger.warning(f"Normalizzazione immagine fallita: {e}")
                    normalized_img = img
                user_content_parts.append({
                    "type": "image_url",
                    "image_url": {"url": normalized_img}
                })
            messages.append({"role": "user", "content": user_content_parts})
        else:
            fallback_text = (
                f"{prompt}\n\n"
                f"[NOTA DI SISTEMA: L'utente ha allegato {len(images)} immagine/i, ma il modello attualmente selezionato "
                f"('{effective_model}') non supporta la visione multimodale. Informa gentilmente l'utente di selezionare un "
                f"modello con supporto alla visione per visualizzare ed analizzare le immagini.]"
            )
            messages.append({"role": "user", "content": fallback_text})
    else:
        messages.append({"role": "user", "content": prompt})
    request = len(messages) - 1

    def _with_steps(show: bool) -> List[dict]:
        """La richiesta con lo storico dei passi e le immagini dei tool (`show`), o le righe che ne tengono il posto."""
        if not tool_images:
            return [*messages, *(history or [])]
        steps, placed = tool_images.in_history(history, show)
        if placed:
            return [*messages, *steps]
        return [*messages[:request], _extended(messages[request], tool_images.in_prompt(show)), *steps]

    shows_tool_images = bool(tool_images) and not tool_images.refused and accepts_images(provider, effective_model)

    q = stream_queue.get()
    stream_callback = None
    if q and stream_mode != "none":
        phase_header_sent = False
        draft = "" if draft_limit and getattr(provider, "local_gpu", False) is True else None

        def _cb(ev: dict):
            nonlocal phase_header_sent, draft
            ev_type = ev.get("type")
            if ev_type == "reasoning":
                if stream_mode in ("all", "reasoning_only"):
                    if reasoning_phase and not phase_header_sent:
                        phase_header_sent = True
                        count = stream_reasoning_phase_count.get()
                        stream_reasoning_phase_count.set(count + 1)
                        header = (
                            f"\n\n---\n\n#### 💡 {reasoning_phase}\n\n"
                            if count > 0
                            else f"#### 🔍 {reasoning_phase}\n\n"
                        )
                        q.put({"type": "reasoning", "delta": header})
                    q.put(ev)
            elif ev_type == "content":
                if stream_mode in ("all", "content_only"):
                    if isinstance(q, StreamSession):
                        q.note_content(tag)
                    q.put(ev)
                if draft is not None:
                    draft += ev.get("delta") or ""
                    # Codice o JSON può essere una chiamata a tool scritta come testo (ISS-28): va letta intera
                    if len(draft) > draft_limit and not draft.lstrip().startswith(("```", "{", "[", "<")):
                        return STOP_STREAM
            elif ev_type == "metrics":
                if stream_mode != "none":
                    q.put(ev)
            return None

        def _new_attempt():
            nonlocal draft
            if draft is not None:
                draft = ""  # il limite della bozza vale per la risposta nuova, non per la somma delle due

        # Il provider riprova dopo un errore del server solo se l'utente non ha ancora visto del testo
        _cb.shows_content = stream_mode in ("all", "content_only")
        _cb.new_attempt = _new_attempt
        stream_callback = _cb

    sess = current_session_var.get()
    if sess and sess.is_stopped():
        return {"content": "", "reasoning_content": "", "metrics": {}}

    if tools and isinstance(provider, LLMProvider) and not provider.supports_tools(effective_model):
        # Modello già segnato senza tool calling (un rifiuto precedente): niente richiesta, chi chiama ripiega subito
        return {"content": "", "reasoning_content": "", "metrics": {}, "tools_unsupported": True}

    if choice.fallback and sess:
        # L'interfaccia può dire "risposta dal modello locale"
        # `granted`: cosa l'utente aveva già concesso, così il pulsante per rifarla chiede anche quello
        granted = provider_grant.reasons()
        sess.put({"type": "provider_fallback", "from": choice.origin, "to": provider.name, "reason": choice.fallback,
                  **({"granted": granted} if granted else {})})

    # Fase 1.1: delega al provider abstraction
    # `max_tokens` è la lunghezza della risposta: il server conta anche i token di ragionamento, che si aggiungono.
    # Strata chiude il ragionamento prima del budget se non resta per la risposta un quarto del totale: la parte della
    # risposta è almeno un terzo del budget, così il tetto vale per intero
    # `fallback` solo quando c'è: chi chiama senza ripiego passa gli stessi argomenti di sempre
    extra = {"fallback": choice.fallback} if choice.fallback else {}
    if tools:
        extra["tools"] = tools

    def _chat(show: bool) -> dict:
        return provider.chat(
            _with_steps(show),
            tag=tag,
            role=role,
            model=effective_model or None,
            max_tokens=(max(max_tokens, -(-reasoning.budget // 3)) + reasoning.budget) if reasoning.enabled else max_tokens,
            reasoning=reasoning,
            stream_callback=stream_callback,
            json_schema=json_schema,
            **extra,
        )

    result = _chat(shows_tool_images)
    if shows_tool_images and result.get("images_refused") and not turn_stopped():
        # Prima delle immagini dei tool questa richiesta riusciva: il turno va avanti senza, e il modello lo sa
        logger.warning(f"Il modello '{effective_model}' non accetta le immagini dei tool ({result.get('error')}): si continua senza")
        tool_images.refused = True
        result = _chat(False)
    return result


def _extended(message: dict, parts: List[dict]) -> dict:
    """Il messaggio dell'utente con altre parti in fondo; resta testo se sono tutte testo."""
    content = message["content"]
    if isinstance(content, str) and all(p["type"] == "text" for p in parts):
        return {**message, "content": "\n\n".join([content, *(p["text"] for p in parts)])}
    return {**message, "content": [*([{"type": "text", "text": content}] if isinstance(content, str) else content), *parts]}


def _grammar_schema(schema_cls: Any) -> dict:
    """Schema per la grammatica del server: con tutti i campi obbligatori il modello non può chiudere l'oggetto dopo il primo."""
    schema = schema_cls.model_json_schema()
    return {**schema, "required": list(schema.get("properties", {}))}

def call_llm_structured(
    prompt: str,
    system_prompt: str,
    schema_cls: Any,
    max_tokens: int = 4096,
    temperature: Optional[float] = 0.10,
    max_retries: int = 3,
    thinking: Level = "off",
    model: Optional[str] = None,
    reasoning_phase: Optional[str] = "Analisi e Selezione Tool",
    images: Optional[List[str]] = None,
    history: Optional[List[dict]] = None,
    tool_images: Optional[TurnImages] = None,
    *,
    tag: Tag,
    role: str,
    fallback: bool = True,
    log_output: bool = True,
) -> Optional[Any]:
    """
    Chiama l'LLM richiedendo output conforme allo schema Pydantic.
    Effettua parsing + validazione con retry mirato ed iniezione dell'errore.
    Isola lo stream del content JSON per non farlo comparire nella chat principale.
    Include il supporto a immagini multimodali (es. per selezione tool basata su immagini).
    Solleva LLMUnavailableError se il server non completa la richiesta: si ritenta solo un output non valido.
    `role`: scopo della chiamata (app.llm.roles), passato a ogni tentativo.
    `log_output` False: ciò che il modello ha scritto non va nei log, nemmeno se non è valido (la trascrizione di una voce).
    """
    json_schema = schema_cls.model_json_schema()
    schema_prompt = (
        f"{system_prompt}\n\n"
        f"Rispondi ESCLUSIVAMENTE con un'istanza JSON valida conforme alla struttura richiesta da questo schema.\n"
        f"NON restituire la definizione del JSON Schema o metadati come 'type': 'object', ma popola i campi concreti dell'oggetto.\n"
        f"JSON Schema di riferimento:\n"
        f"{json.dumps(json_schema, ensure_ascii=False)}\n\n"
        f"Non aggiungere testo fuori dal JSON."
    )

    last_error = None
    grammar = _grammar_schema(schema_cls)
    effective_max_tokens = max_tokens
    MAX_TOKENS_CAP = 16384
    for attempt in range(1, max_retries + 1):
        if turn_stopped():
            return None
        current_prompt = prompt
        if last_error:
            current_prompt = (
                f"{prompt}\n\n"
                f"ATTENZIONE: il tentativo precedente ha fallito la validazione con questo errore:\n"
                f"{last_error}\n"
                f"Correggi e rispondi di nuovo SOLO con il JSON valido."
            )

        raw_res = call_llm(
            current_prompt,
            system_prompt=schema_prompt,
            max_tokens=effective_max_tokens,
            temperature=temperature,
            thinking=thinking,
            model=model,
            stream_mode="reasoning_only",
            reasoning_phase=reasoning_phase,
            images=images,
            json_schema=grammar,
            history=history,
            tool_images=tool_images,
            tag=tag,
            role=role,
            fallback=fallback,
        )
        if not raw_res:
            last_error = "Nessuna risposta dal modello LLM"
            continue
        if raw_res.get("error"):
            # Timeout o errore del server: un nuovo tentativo ripartirebbe da zero sullo stesso server occupato
            raise LLMCallFailed(raw_res["error"], raw_res.get("error_kind"))
        if raw_res.get("server_retry"):
            grammar = None  # il server ha fallito con la generazione vincolata: anche i tentativi dopo ne fanno a meno

        raw = raw_res.get("content", "") if isinstance(raw_res, dict) else ""
        if not raw:
            # Contenuto vuoto = quasi sempre il reasoning che ha esaurito il budget token
            # prima di emettere il JSON (finish_reason=length). Raddoppia max_tokens.
            last_error = f"Risposta testuale vuota (probabile troncamento con max_tokens={effective_max_tokens}): riduci il reasoning ed emetti subito il JSON."
            effective_max_tokens = min(effective_max_tokens * 2, MAX_TOKENS_CAP)
            logger.warning(f"Tentativo {attempt}/{max_retries}: contenuto vuoto, escalation max_tokens a {effective_max_tokens}")
            continue

        clean = strip_thinking(raw.strip())
        clean = strip_thinking(clean)
        clean = re.sub(r'^```(?:json)?', '', clean)
        clean = re.sub(r'```$', '', clean).strip()

        try:
            # Solo il primo oggetto: un modello senza grammatica può continuare a scrivere dopo averlo chiuso
            start = clean.find("{")
            parsed, _ = json.JSONDecoder().raw_decode(clean[start:] if start >= 0 else clean)
            validated = schema_cls.model_validate(parsed)
            if hasattr(validated, "raw_thinking"):
                validated.raw_thinking = raw_res.get("reasoning_content", "") if isinstance(raw_res, dict) else ""
            logger.info(f"Structured output valido al tentativo {attempt}" + (f": {validated.model_dump()}" if log_output else ""))
            return validated
        except Exception as e:
            last_error = str(e)
            logger.warning(f"Tentativo {attempt}/{max_retries} fallito nella validazione structured output: "
                           f"{e if log_output else type(e).__name__}")  # l'errore di pydantic cita il valore ricevuto

    logger.error(f"Structured output fallito dopo {max_retries} tentativi." + (f" Ultimo errore: {last_error}" if log_output else ""))
    return None


def agent_loop_llm_fns(model: Optional[str], state_images: Optional[List[str]]) -> dict:
    """Argomenti LLM per run_agent_loop: risposta in streaming, passo con il tool calling nativo, selezione tool
    strutturata (il ripiego del passo nativo e la riscrittura delle uscite) e se rimandare il pensiero dei passi
    precedenti (profilo del modello). Il livello di ragionamento lo sceglie il loop per fase (app.agent.turn_reasoning)."""
    # `tag`: il loop passa il proprio, che sale a ogni risultato letto; `role`: lo sceglie il loop a ogni chiamata;
    # `tool_images`: le immagini dei tool del turno, solo quando ce ne sono
    def call_llm_fn(p, system_prompt=None, thinking="off", reasoning_phase=None, tool_images=None, *, tag: Tag, role: str):
        return call_llm(p, system_prompt=system_prompt, max_tokens=4096, thinking=thinking, model=model, stream_mode="all",
                        reasoning_phase=reasoning_phase, images=state_images, tool_images=tool_images, tag=tag, role=role)

    def call_llm_native_fn(prompt, system_prompt, tools, history=None, thinking="off", reasoning_phase=None,
                           stream_mode="all", draft_limit=None, max_tokens=4096, tool_images=None, *, tag: Tag, role: str):
        # Una sola chiamata in streaming che sceglie il tool o scrive la risposta: anche i pixel dell'immagine ci sono.
        # `stream_mode` "reasoning_only": il testo non arriva all'utente (la risposta si riscrive a un livello più alto)
        return call_llm(prompt, system_prompt=system_prompt, max_tokens=max_tokens, thinking=thinking, model=model,
                        stream_mode=stream_mode, reasoning_phase=reasoning_phase, images=state_images, history=history,
                        tools=tools, images_with_history=True, draft_limit=draft_limit, tool_images=tool_images,
                        tag=tag, role=role)

    def call_llm_structured_fn(prompt, system_prompt, schema_cls, max_tokens=4096, temperature=0.0, max_retries=2, thinking="off",
                               reasoning_phase="Analisi e Selezione Tool", images=None, history=None, tool_images=None, *, tag: Tag,
                               role: str):
        return call_llm_structured(prompt, system_prompt, schema_cls, max_tokens, temperature, max_retries, thinking=thinking,
                                   model=model, reasoning_phase=reasoning_phase,
                                   images=images if images is not None else state_images, history=history,
                                   tool_images=tool_images, tag=tag, role=role)

    effective_model = get_provider().effective_model(model)
    return {"call_llm_fn": call_llm_fn, "call_llm_structured_fn": call_llm_structured_fn,
            "call_llm_native_fn": call_llm_native_fn, "interleaved": interleaved_for(effective_model)}
