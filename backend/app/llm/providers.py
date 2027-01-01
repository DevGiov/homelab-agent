"""Provider abstraction per LLM (Fase 1.1).

Interfaccia comune chat/stream per llama.cpp, OpenAI e Ollama.
Tutti gli adapter restituiscono {"content": str, "reasoning_content": str}
e supportano streaming verso una callback di eventi.
"""
import contextvars
import json
import logging
import re
import threading
import time
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple, Union
from urllib.parse import quote, urlparse

import httpx

from app.agent.stream_session import current_llm_role_var, current_session_var
from app.llm import llm_errors, roles, sigv4
from app.llm.cloud_rules import SAMPLING_PARAMS, sampling_for
from app.llm.costs import TOTAL_SCOPE
from app.llm.model_availability import availability_fields, unavailable_reason
from app.llm.reasoning import Reasoning, resolve
from app.llm.roles import check_role
from app.observability.turns import record_llm_call
from app.registry.search_security import internal_host_reason
from app.security import provider_grant
from app.security.flows import Destination, FlowDenied, Label, Tag, can_flow, provider_destination
from app.tasks import gate
from app.users import roles as user_roles

logger = logging.getLogger("providers")

# Quanto la richiesta in corso ha aspettato il caricamento del modello; None: non c'è stato. Lo scrive
# `ensure_model_loaded`, lo legge `chat` per le metriche
_load_wait_ms: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar("load_wait_ms", default=None)


class _LocalCalls:
    """Le chiamate in corso al modello locale, per dire di ciascuna se è partita da sola (metriche, `concurrent`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = 0

    @contextmanager
    def running(self, local: bool) -> Iterator[None]:
        """Conta la chiamata per la durata del blocco; un provider non locale non si conta."""
        if not local:
            yield
            return
        with self._lock:
            self._running += 1
        try:
            yield
        finally:
            with self._lock:
                self._running -= 1

    def others(self) -> int:
        """Le altre in corso, per chi è dentro `running`."""
        with self._lock:
            return self._running - 1


_LOCAL_CALLS = _LocalCalls()

StreamCallback = Callable[[Dict[str, str]], Any]
# Lo restituisce la callback a un pezzo di testo quando il resto non serve: la generazione si ferma (solo il motore
# locale lo guarda) e il risultato ha `cut`. Non vale se il modello ha già cominciato una chiamata a tool
STOP_STREAM = object()

# Tentativi di connessione: si ritenta solo se la richiesta non ha raggiunto il server
CONNECT_ATTEMPTS = 2

# Secondi di attesa della richiesta che avvia un caricamento: un modello già pronto risponde subito
LOAD_REQUEST_WAIT = 2.0

# Stati dei processi di llama-swap tradotti nello stato del modello; gli altri valgono `unloaded`
_MODEL_STATUS_BY_STATE = {"ready": "loaded", "starting": "loading"}

# Parametri di una richiesta che un 400 può nominare (campo strutturato `error.param`) per dire che il modello non fa
# tool calling nativo; `tool_choice` ha lo stesso effetto di `tools`
TOOL_PARAMS = ("tools", "tool_choice")
# (provider, modello) che hanno rifiutato `tools`: ricordati fino al riavvio, anche se il provider viene ricostruito
_TOOLS_REJECTED: set = set()


def mark_tools_unsupported(provider: str, model: str) -> None:
    """Segna il modello come senza tool calling nativo: l'agent loop usa la selezione strutturata (stesso effetto di un
    400 su `tools`). Lo ricorda fino al riavvio."""
    _TOOLS_REJECTED.add((provider, model or ""))


class LLMUnavailableError(RuntimeError):
    """Il server LLM non ha completato la richiesta (timeout, errore HTTP, connessione)."""


def _reasoning_tokens(usage: Optional[Dict[str, Any]], completion_tokens: int, reasoning: str, content: str) -> Optional[int]:
    """Token di ragionamento della risposta: quelli dichiarati dal server (`completion_tokens_details`), altrimenti una
    stima, la quota dei token generati pari alla quota di caratteri del ragionamento (llama.cpp non li separa)."""
    details = (usage or {}).get("completion_tokens_details") or {}
    declared = details.get("reasoning_tokens")
    if isinstance(declared, int) and not isinstance(declared, bool):
        return declared
    if not reasoning:
        return 0
    return round(completion_tokens * len(reasoning) / (len(reasoning) + len(content)))


def _reused_tokens(timings: Optional[Dict[str, Any]], usage: Optional[Dict[str, Any]]) -> int:
    """Token del prompt riusati dalla cache. llama.cpp li dava in `timings.cache_n`; alcune build non lo mandano più
    (`timings.prompt_n` sono allora i soli token elaborati) e li dicono in `usage`: `prompt_tokens_details.cached_tokens`
    o, in mancanza, la differenza tra il prompt intero e quelli elaborati."""
    timings, usage = timings or {}, usage or {}
    cache_n = timings.get("cache_n")
    if isinstance(cache_n, int) and not isinstance(cache_n, bool):
        return max(cache_n, 0)
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if isinstance(cached, int) and not isinstance(cached, bool):
        return max(cached, 0)
    total, processed = usage.get("prompt_tokens"), timings.get("prompt_n")
    if isinstance(total, int) and isinstance(processed, int) and total > processed:
        return total - processed
    return 0


def _failed(reason: str, kind: Optional[str] = None, **extra: Any) -> Dict[str, Any]:
    """Il risultato di una chiamata fallita. `error_kind`: la classe dell'errore (app.llm.llm_errors), per la frase
    che vede l'utente."""
    return {"content": "", "reasoning_content": "", "metrics": {}, "error": reason, "error_kind": kind, **extra}


# Motivo distinto da «HTTP 502»: la chat lo traduce nella frase sulla memoria della GPU
GPU_MEMORY_REASON = "gpu-memory"
# Gli stati con cui un server rifiuta una richiesta con immagini che senza potrebbe accettare (un modello che non le vede,
# troppe, troppo grandi): il risultato ha `images_refused`. llama.cpp senza proiettore risponde 500
IMAGE_REFUSALS = frozenset({400, 413, 415, 422, 500})


# Chi chiama per queste fasi non scrive nei log ciò che passa (`log_output` False): sono parole ascoltate, o la risposta
_QUIET_ROLES = frozenset({roles.HEARING, roles.GATE, roles.EXTRACT, roles.REPAIR})


def _quiet_call() -> bool:
    """La richiesta in corso porta parole ascoltate o è un lavoro di fondo: ciò che il server risponde a un errore può
    ripeterle, e non va nei log, nel motivo dell'errore (che finisce nelle eccezioni e nelle metriche) né altrove."""
    return gate.background_var.get() is not None or current_llm_role_var.get() in _QUIET_ROLES


def _error_labels(body: str) -> str:
    """`type` e `code` del corpo di un errore, tra parentesi e solo se sono etichette: il resto può citare la richiesta."""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    error = data.get("error", data) if isinstance(data, dict) else None
    fields = error if isinstance(error, dict) else {}
    labels = [str(v) for v in (fields.get("type"), fields.get("code"))
              if v is not None and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", str(v))]
    return f" ({' '.join(labels)})" if labels else ""


def _status_detail(status: int, body: str) -> str:
    """La parte di una riga di log su una risposta HTTP non riuscita."""
    return f"{status}{_error_labels(body)}" if _quiet_call() else f"{status}: {body[:300]}"


def _stopped(sess: Any) -> bool:
    """Il turno è stato fermato. Le chiamate interne di un turno (giudice, riparazione) non hanno la sua sessione: per un
    ospite, che lascia il posto subito, lo dice la funzione del suo turno."""
    if sess is not None and sess.is_stopped():
        return True
    aborted = gate.background_var.get() if user_roles.current() is not None else None
    return bool(aborted and aborted())


def _exception_text(e: Exception) -> str:
    """Di un'eccezione: il messaggio, o solo il tipo se può ripetere la richiesta o la risposta."""
    return type(e).__name__ if _quiet_call() else str(e)


def _carries_image(messages: List[Dict[str, Any]]) -> bool:
    """La richiesta contiene un'immagine (parte `image_url` di un messaggio multimodale)."""
    return any(
        isinstance(m.get("content"), list) and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
        for m in messages
    )


def server_root(base_url: str) -> str:
    """URL del server senza il suffisso /v1 dell'API OpenAI."""
    return re.sub(r'/v1/?$', '', base_url.rstrip('/'))


def model_status(state: Optional[str]) -> str:
    return _MODEL_STATUS_BY_STATE.get(state or "", "unloaded")


def model_status_changes(line: str, known: Dict[str, str]) -> List[Dict[str, str]]:
    """Cambi di stato contenuti in una riga di /api/events di llama-swap, come {'model', 'status'}.

    Ogni evento modelStatus elenca tutti i modelli: `known` ricorda l'ultimo stato per riportare solo le differenze.
    """
    if not line.startswith("data:"):
        return []
    try:
        event = json.loads(line[5:])
        if event.get("type") != "modelStatus":
            return []
        models = json.loads(event["data"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    changes = []
    for m in models:
        status = model_status(m.get("state"))
        if status != known.get(m["id"], "unloaded"):
            known[m["id"]] = status
            changes.append({"model": m["id"], "status": status})
    return changes


class LLMProvider(ABC):
    """Interfaccia base per i provider LLM OpenAI-compatible."""

    name: str = "base"
    # DEFAULT_MODEL: il modello delle richieste che non ne indicano uno. Vuoto = lo sceglie `effective_model`
    default_model: str = ""
    # False per i provider che non traducono il ragionamento (nessun profilo nei loro modelli): le fasi lo chiedono spento
    reasoning_controls: bool = True
    # Il livello effettivo (docs/providers/PROVIDERS_DESIGN.md, 5.8.3), fissato quando il provider viene costruito dalla
    # sua configurazione. None = quello che il registro conosce per il suo nome
    clearance: Optional[Label] = None

    def destination(self) -> Destination:
        """La destinazione dei dati di questo provider: il suo livello, o quello del registro per il suo nome."""
        if self.clearance is not None:
            return Destination(f"provider:{self.name}", "model", self.clearance)
        return provider_destination(self.name)

    def in_house(self) -> bool:
        """Il modello gira in casa, senza costi: solo lui serve gli ospiti (app.users.roles). Falso di base, e per un
        provider cloud."""
        return False

    def _address_in_house(self, base_url: str) -> bool:
        """Un indirizzo della rete locale a cui l'amministratore affida dati privati: il livello serve perché un
        indirizzo locale può essere un proxy verso un servizio cloud."""
        host = urlparse(base_url).hostname
        return bool(host) and internal_host_reason(host) is not None and self.destination().clearance >= Label.PRIVATE

    def effective_model(self, model: Optional[str] = None) -> str:
        """Il modello di una richiesta: quello chiesto, altrimenti DEFAULT_MODEL, altrimenti uno di quelli che il
        server offre (`_server_model`). Stringa vuota se non se ne conosce nessuno: la richiesta parte comunque ed è
        il server a dire perché fallisce."""
        return model or self.default_model or self._server_model()

    def _server_model(self) -> str:
        """Un modello scelto tra quelli del server, per chi non ha configurato DEFAULT_MODEL."""
        return ""

    def supports_tools(self, model: Optional[str] = None) -> bool:
        """Se la richiesta può portare `tools` (tool calling nativo). Falso di base: lo dichiara l'adapter che li invia."""
        return False

    def transcribe(self, wav: bytes, *, model: str, tag: Tag, language: Optional[str] = None) -> str:
        """Il testo di un audio WAV. Vale la stessa regola di `chat` sui dati che la destinazione può ricevere;
        LLMUnavailableError se il provider non trascrive o la richiesta non riesce."""
        destination = self.destination()
        decision = can_flow(tag, destination)
        if not decision.allowed:
            logger.warning(f"Trascrizione a {destination.id} negata: {decision.reason}")
            raise FlowDenied(decision)
        return self._transcribe(wav, model, language)

    def _transcribe(self, wav: bytes, model: str, language: Optional[str]) -> str:
        raise LLMUnavailableError(f"il provider '{self.name}' non trascrive l'audio")

    def speak(self, text: str, *, model: str, tag: Tag, voice: Optional[str] = None) -> bytes:
        """Il testo letto ad alta voce, come WAV. Stesse regole di `transcribe`."""
        destination = self.destination()
        decision = can_flow(tag, destination)
        if not decision.allowed:
            logger.warning(f"Sintesi vocale a {destination.id} negata: {decision.reason}")
            raise FlowDenied(decision)
        return self._speak(text, model, voice)

    def _speak(self, text: str, model: str, voice: Optional[str]) -> bytes:
        raise LLMUnavailableError(f"il provider '{self.name}' non legge ad alta voce")

    def chat(
        self,
        messages: List[Dict[str, str]],
        *,
        tag: Tag,
        role: str,
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: Optional[float] = None,
        reasoning: Optional[Reasoning] = None,
        stream_callback: Optional[StreamCallback] = None,
        json_mode: bool = False,
        json_schema: Optional[Dict[str, Any]] = None,
        fallback: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Esegue una chat completion. Ritorna {'content', 'reasoning_content', 'metrics'}; se la richiesta fallisce
        il contenuto è vuoto e 'error' ne riporta il motivo. Ogni chiamata finisce nelle metriche di osservabilità.

        json_mode chiede al server un output JSON valido (response_format / format=json); json_schema lo vincola a
        uno schema: il server genera solo un oggetto conforme e si ferma quando lo chiude.

        `reasoning` (vedi app.llm.reasoning) dice se e quanto ragionare e con che campionamento; senza, la richiesta
        non ragiona e usa `temperature`.

        `tag` (obbligatorio): la sensibilità del prompt (app.security.flows). Ogni chiamata dichiara cosa sta inviando;
        se il provider non può riceverlo la richiesta non parte (FlowDenied). Con i provider locali capita solo con un
        segreto: le scelte vere si fanno prima, scegliendo il provider.

        `role` (obbligatorio): a quale scopo serve la chiamata (app.llm.roles); un ruolo sconosciuto è un ValueError.
        Finisce nelle metriche.

        `fallback`: il motivo per cui questo provider non è quello che l'utente aveva scelto (`label`, `budget`, `gpu`),
        se la chiamata è un ripiego (app.agent.llm_calls.choose_provider). Finisce nelle metriche.

        Se il server fallisce a metà dello stream il risultato ha `error_kind` `server_error`, dopo un solo nuovo
        tentativo senza `response_format` (`server_retry`: True). Non si riprova se del testo è già arrivato a
        `stream_callback` (di base lo si presume visto; `shows_content` False sulla callback dice di no): allora è in
        `partial_content`, mai in `content`.

        `tools` (funzioni OpenAI) e `tool_choice` (di base `auto`): tool calling nativo. Le chiamate di tool arrivano nel
        risultato come `tool_calls`: [{"id", "name", "arguments": stringa JSON}]. Se il modello non li supporta (segnato
        così, o un 400 con `param` uguale a `tools` o `tool_choice`) il risultato ha `tools_unsupported`: True e il
        modello resta segnato fino al riavvio. Non va usato insieme a `json_schema`.

        Le chiamate al provider di ripiego (quello locale) passano dal semaforo di app.tasks.gate: quella di un task
        aspetta che la conversazione non stia usando il modello; se intanto il task viene fermato non parte ('error').
        """
        check_role(role)
        guest = user_roles.current()
        if guest is not None and not self.in_house():
            # Vale per ogni chiamata del turno, ripieghi e modelli dei ruoli compresi: un ospite non spende
            raise LLMUnavailableError(f"il provider '{self.name}' non è in casa: un ospite non lo può usare")
        own = self.destination()
        destination = provider_grant.call_destination(self.name, own, tag)
        decision = can_flow(tag, destination)
        if not decision.allowed:
            logger.warning(f"Chiamata a {destination.id} negata: {decision.reason}")
            raise FlowDenied(decision)
        if destination is not own:
            messages = provider_grant.without_secrets(messages)
            provider_grant.record_exit(self.name, destination, tag)
        start = time.monotonic()
        model = self.effective_model(model)
        if reasoning is None:
            # Una chiamata diretta al provider è di servizio (il router): il livello configurato per il suo ruolo, se c'è
            from app.agent.turn_reasoning import service_level
            reasoning = resolve(model, service_level(role) if self.reasoning_controls else "off", temperature=temperature)
        if guest is not None:
            if (stopped := gate.background_var.get()) and stopped():
                return _failed("turno dell'ospite fermato")  # nemmeno le chiamate di servizio partono più
            if guest.max_answer_tokens:
                max_tokens = min(max_tokens, guest.max_answer_tokens + (reasoning.budget if reasoning.enabled else 0))
        # Il contesto del turno (W23): la forma del prompt e il ruolo della chiamata, per `context_usage` delle metriche
        sess = current_session_var.get()
        if sess is not None:
            try:
                sess.context.note_prompt(role, messages, tools)
            except Exception as e:
                logger.debug(f"Forma del prompt non registrata: {e}")

        local = self.name == fallback_provider_name()
        concurrent: Optional[int] = None  # None: provider non locale, o chiamata mai partita

        def account(result: Dict[str, Any], started: float) -> None:
            """Contesto, ragionamento e metriche di un tentativo: un nuovo tentativo si conta a parte."""
            metrics = result.get("metrics") or {}
            first_word_at = result.pop("first_word_at", None)
            error_type = result.pop("error_type", None)
            if result.get("error"):
                error_type = error_type or llm_errors.TYPE_OTHER
            elif _stopped(sess):
                error_type = llm_errors.TYPE_STOPPED
            if sess is not None and metrics.get("prompt_tokens"):
                # Anche i provider che non passano le metriche dalla sessione (il massimo non cambia se già registrato)
                try:
                    sess.context.note_prompt_tokens(metrics["prompt_tokens"], role)
                except Exception as e:
                    logger.debug(f"Prompt della chiamata non registrato: {e}")
            # Una chiamata con i tool che ne chiede è un passo di selezione, anche quando il chiamante la fa con il ruolo
            # della risposta (il passo nativo dell'agent loop scrive la risposta quando smette di chiedere tool)
            recorded_role = roles.SELECT_TOOL if tools and result.get("tool_calls") else role
            sent = self.sent_reasoning(model, reasoning)
            # Il JSON che ricopia il piano steso non è la fase del piano
            if sess is not None and not result.get("error") and not (role == roles.PLAN and json_schema):
                sess.reasoning_used.note(recorded_role, reasoning.level, sent, metrics.get("reasoning_tokens"))
            record_llm_call(
                provider=self.name,
                model=model,
                role=recorded_role,
                effort=reasoning.level,
                effort_sent=sent,
                reasoning_tokens=metrics.get("reasoning_tokens"),
                duration_ms=int((time.monotonic() - started) * 1000),
                prompt_tokens=metrics.get("prompt_tokens", 0),
                cached_tokens=metrics.get("cached_tokens", 0),
                completion_tokens=metrics.get("completion_tokens", 0),
                prompt_ms=metrics.get("prompt_ms"),
                completion_ms=metrics.get("completion_ms"),
                error=result.get("error"),
                label=tag.label.key,
                destination=destination.id,
                fallback=fallback,
                first_token_ms=None if first_word_at is None else int((first_word_at - started) * 1000),
                load_ms=_load_wait_ms.get(),
                concurrent=concurrent,
                error_type=error_type,
            )

        # Il testo arriva a chi guarda? Lo dice la callback (app.agent.llm_calls); senza indicazioni si presume di sì
        visible = stream_callback is not None and getattr(stream_callback, "shows_content", True)
        partial = ""
        role_token = current_llm_role_var.set(role)
        _load_wait_ms.set(None)
        try:
            # Sul provider locale la conversazione passa davanti ai task (app.tasks.gate).
            # La durata registrata è quella della chiamata, senza l'attesa al semaforo
            with gate.provider_call(local, lambda: self.parallel_slots(model), model or self.default_model), _LOCAL_CALLS.running(local):
                start = time.monotonic()
                concurrent = _LOCAL_CALLS.others() if local else None
                # Solo chi chiede i tool li riceve: gli adapter che non li conoscono non cambiano firma
                extra = {"tools": tools, "tool_choice": tool_choice or "auto"} if tools else {}
                if tools and not self.supports_tools(model):
                    result = {**_failed("tool calling nativo non supportato dal modello"), "tools_unsupported": True}
                else:
                    request = {"model": model, "max_tokens": max_tokens, "reasoning": reasoning,
                               "stream_callback": stream_callback, **extra}
                    result = self._chat(messages, json_mode=json_mode, json_schema=json_schema, **request)
                    # `partial_content` c'è solo se è fallito lo stream: conta solo se il testo è stato mostrato
                    stream_failed = "partial_content" in result
                    text = result.pop("partial_content", "")
                    partial = text if visible else ""
                    retry = result.get("error_kind") == llm_errors.SERVER_ERROR and not partial
                    if stream_failed:
                        again = "nuovo tentativo" + (" senza response_format" if json_mode or json_schema else "")
                        logger.warning(f"[{self.name}] stream fallito (modello '{model}', fase '{role}'): "
                                       f"{result['error']}; {again if retry else 'nessun altro tentativo'}")
                    if retry:
                        account(result, start)
                        if _stopped(sess):
                            # Fermato tra l'errore e il nuovo tentativo: uno stop non è un errore
                            return {"content": "", "reasoning_content": result["reasoning_content"],
                                    "metrics": result["metrics"]}
                        getattr(stream_callback, "new_attempt", lambda: None)()
                        if stream_callback and result["reasoning_content"]:
                            stream_callback({"type": "reasoning", "delta": "\n\n"})
                        start = time.monotonic()
                        concurrent = _LOCAL_CALLS.others() if local else None
                        _load_wait_ms.set(None)
                        # Senza vincolo sull'output: la generazione vincolata è la causa probabile, e chi vuole un JSON
                        # lo chiede già nel prompt e lo valida
                        result = self._chat(messages, json_mode=False, json_schema=None, **request)
                        stream_failed = "partial_content" in result
                        text = result.pop("partial_content", "")
                        partial = text if visible else ""
                        result["server_retry"] = True
                        if stream_failed:
                            logger.warning(f"[{self.name}] stream fallito anche al secondo tentativo (modello '{model}', "
                                           f"fase '{role}'): {result['error']}")
        except gate.GateAborted:
            result = _failed("task fermato prima della chiamata al modello", error_type=llm_errors.TYPE_STOPPED)
        finally:
            current_llm_role_var.reset(role_token)
        if tools and result.get("error_param") in TOOL_PARAMS:
            # La struttura dell'errore dice che il rifiuto è dei tool: da qui in poi niente tool per questo modello
            mark_tools_unsupported(self.name, model)
            result["tools_unsupported"] = True
        if partial:
            result["partial_content"] = partial
        account(result, start)
        return result

    def sent_reasoning(self, model: Optional[str], reasoning: Reasoning) -> Optional[str]:
        """Il controllo di ragionamento che la richiesta porta davvero al server, per le metriche (None: nessuno)."""
        return reasoning.sent()

    @abstractmethod
    def _chat(self, messages: List[Dict[str, str]], *, model: Optional[str], max_tokens: int, reasoning: Reasoning,
              stream_callback: Optional[StreamCallback], json_mode: bool,
              json_schema: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Chiamata al server, senza metriche: la implementa ogni provider."""
        ...

    @abstractmethod
    def health(self) -> bool:
        """Ping rapido del provider."""
        ...

    @abstractmethod
    def list_models(self) -> List[str]:
        """Lista dei modelli disponibili per questo provider."""
        ...

    def list_models_with_details(self) -> List[Dict[str, Any]]:
        """Lista dettagliata dei modelli con capability (es. vision)."""
        return [{"id": m, "is_vision": self.accepts_images(m)} for m in self.list_models()]

    # Vero se il server dichiara per modello cosa accetta e `_refresh_capabilities` sa leggerlo
    reads_model_metadata: bool = False

    def accepts_images(self, model: Optional[str] = None) -> bool:
        """Se il modello accetta immagini. Prima di tutto quello che il server ne dichiara (senza mai caricare un
        modello); solo se non lo dichiara, o non risponde, l'ipotesi dal nome."""
        model = model or self.default_model
        if not model:
            return False
        if self.reads_model_metadata and _CAPABILITIES.is_stale(self.name):
            self._refresh_capabilities()
        declared = _CAPABILITIES.get(self.name, model)
        return declared if declared is not None else guess_vision_from_name(model)

    def _refresh_capabilities(self) -> None:
        """Rilegge cosa il server dichiara dei suoi modelli: ce l'ha chi ha `reads_model_metadata`."""
        raise NotImplementedError

    def load_model(self, model: str) -> Dict[str, Any]:
        """Carica un modello in memoria (se supportato dal provider)."""
        return {"status": "unsupported"}

    def ensure_model_loaded(self, model: Optional[str] = None, timeout: float = 180.0) -> bool:
        """Assicura che il modello sia caricato in VRAM prima di procedere."""
        return True

    def parallel_slots(self, model: Optional[str] = None) -> int:
        """Quante richieste insieme serve il modello adesso; 1 se non è caricato o il server non lo dice."""
        return 1


_VISION_MODEL_KEYWORDS = (
    # Hosted / universal
    "gpt-4o", "gpt-4.1", "gpt-4.5", "gpt-4-vision", "claude", "gemini",
    # Open / Local
    "qwen3.6", "qwen2.5-vl", "qwen3-vl", "qwen-vl", "vl", "vision", "multimodal",
    "llava", "bakllava", "moondream", "pixtral", "minicpm",
    "internvl", "cogvlm", "gemma-4", "gemma4", "gemma-3", "gemma3",
    "llama-4", "llama4", "phi-4-multimodal"
)
_VISION_VL_RE = re.compile(r'(?<![a-z])vl(?![a-z])|vlm', re.IGNORECASE)


def guess_vision_from_name(model_name: Optional[str]) -> bool:
    """Ipotesi dal nome del modello: l'ultima risorsa, per chi non dichiara cosa accetta (vedi `accepts_images`)."""
    if not model_name:
        return False
    m = model_name.lower()
    if any(kw in m for kw in _VISION_MODEL_KEYWORDS):
        return True
    return bool(_VISION_VL_RE.search(m))


# Cosa dice il server dei suoi modelli: validità di una lista letta, attesa prima di riprovare dopo un errore, tempo
# massimo della lettura fatta durante un turno
CAPABILITY_TTL = 300.0
CAPABILITY_RETRY = 60.0
CAPABILITY_TIMEOUT = 3.0


def declared_input_modalities(entry: Mapping[str, Any]) -> Optional[List[str]]:
    """Le modalità di ingresso che una voce di `GET /v1/models` dichiara (`architecture.input_modalities`), o None."""
    architecture = entry.get("architecture")
    modalities = architecture.get("input_modalities") if isinstance(architecture, dict) else None
    if isinstance(modalities, list) and modalities:
        return [str(x).lower() for x in modalities]
    return None


def declared_vision(entry: Mapping[str, Any]) -> Optional[bool]:
    """Se una voce di `GET /v1/models` dichiara che il modello accetta immagini: `capabilities.vision` o la modalità
    `image` tra quelle di ingresso. None se la voce non dichiara niente (lo decide il nome, in `accepts_images`)."""
    caps = entry.get("capabilities")
    flag = caps.get("vision") if isinstance(caps, dict) else None
    modalities = declared_input_modalities(entry)
    verdicts = [flag] if isinstance(flag, bool) else []
    if modalities is not None:
        verdicts.append("image" in modalities)
    return any(verdicts) if verdicts else None


def declared_tools(entry: Mapping[str, Any]) -> Optional[bool]:
    """Se una voce di `GET /v1/models` dichiara il tool calling nativo: `tools` tra i `supported_parameters` (OpenRouter
    li elenca per modello). None se la voce non ha l'elenco."""
    params = entry.get("supported_parameters")
    if isinstance(params, list):
        return "tools" in params
    return None


def declared_persistent(entry: Mapping[str, Any]) -> bool:
    """Se una voce di `GET /v1/models` è un modello che resta accanto agli altri (`watchdog.persistent` nei metadati di
    llama-swap), per esempio uno piccolo su una seconda GPU: non occupa il posto del modello principale."""
    node: Any = entry
    for key in ("meta", "llamaswap", "watchdog"):
        node = node.get(key) if isinstance(node, Mapping) else None
    return isinstance(node, Mapping) and node.get("persistent") is True


def listing_tools(entries: List[Mapping[str, Any]]) -> Dict[str, bool]:
    """Quali modelli di una lista di `GET /v1/models` fanno tool calling nativo, per quelli che lo dichiarano."""
    declared = {m["id"]: declared_tools(m) for m in entries if m.get("id")}
    return {model: flag for model, flag in declared.items() if flag is not None}


# Dal più leggero al più pesante: i valori di `reasoning.effort` di OpenRouter
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def declared_effort_floor(entry: Mapping[str, Any]) -> Optional[str]:
    """Lo sforzo di ragionamento più basso da chiedere a un modello che non deve ragionare, da come una voce di
    `GET /v1/models` descrive il suo ragionamento (`reasoning`: `mandatory`, `supported_efforts`, `default_enabled`,
    come lo dichiara OpenRouter). `none` se il ragionamento si può spegnere ed è acceso di base; il più basso tra gli
    sforzi dichiarati se è obbligatorio; None se non c'è niente da chiedere (spento di base, o non regolabile)."""
    reasoning = entry.get("reasoning")
    if not isinstance(reasoning, dict):
        return None
    if reasoning.get("mandatory") is True:
        efforts = reasoning.get("supported_efforts")
        known = [e for e in REASONING_EFFORTS if isinstance(efforts, list) and e in efforts and e != "none"]
        return known[0] if known else None
    return "none" if reasoning.get("default_enabled") is True else None


def listing_effort_floors(entries: List[Mapping[str, Any]]) -> Dict[str, str]:
    floors = {m["id"]: declared_effort_floor(m) for m in entries if m.get("id")}
    return {model: effort for model, effort in floors.items() if effort}


def listing_vision(entries: List[Mapping[str, Any]]) -> Dict[str, Optional[bool]]:
    """Se ogni modello di una lista di `GET /v1/models` accetta immagini. Un server che dichiara le capacità di almeno un
    modello (llama-swap lo fa per quelli con `--mmproj`) le dichiara per tutti: un modello senza dichiarazione lì è solo
    testo, non un caso da decidere dal nome. Solo se nessuna voce dichiara niente resta None (decide il nome)."""
    declared = {m["id"]: declared_vision(m) for m in entries if m.get("id")}
    if any(v is not None for v in declared.values()):
        return {k: bool(v) for k, v in declared.items()}
    return declared


def _positive_int(value: Any) -> Optional[int]:
    """Un numero intero positivo (anche un float senza decimali), altrimenti None: un booleano o un testo non sono finestre."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = int(value)
    return number if number > 0 and number == value else None


def declared_context_window(entry: Mapping[str, Any]) -> Optional[int]:
    """La finestra di contesto che una voce di `GET /v1/models` dichiara, in token: `context_length`, altrimenti
    `context_window`, altrimenti `meta.n_ctx` (llama-server). None se non la dichiara."""
    meta = entry.get("meta")
    for candidate in (entry.get("context_length"), entry.get("context_window"),
                      meta.get("n_ctx") if isinstance(meta, dict) else None):
        window = _positive_int(candidate)
        if window:
            return window
    return None


def listing_windows(entries: List[Mapping[str, Any]]) -> Dict[str, int]:
    """La finestra di ogni modello di una lista di `GET /v1/models` che la dichiara."""
    windows = {m["id"]: declared_context_window(m) for m in entries if m.get("id")}
    return {model: window for model, window in windows.items() if window}


# Finestre note per famiglia di modelli, per i provider cloud il cui elenco non le dà (Bedrock: ListFoundationModels non
# ha la lunghezza del contesto). La prima regola che combacia col nome vince; un modello che non combacia con nessuna è
# sconosciuto. Il nome può avere un prefisso di regione (`eu.`, `us.`, `global.`) e una versione (`-v1:0`)
KNOWN_CONTEXT_WINDOWS: Tuple[Tuple["re.Pattern[str]", int], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), window) for pattern, window in (
        (r"claude", 200_000),
        (r"nova-(?:pro|lite|premier)", 300_000),
        (r"nova-micro", 128_000),
        (r"llama-?3[-.]?[123](?!\d)", 128_000),  # Llama 3.1, 3.2 e 3.3; il Llama 3 di base ha 8k e resta sconosciuto
        (r"mistral-large|pixtral-large", 128_000),
        (r"deepseek", 128_000),
        (r"gpt-oss", 128_000),
        (r"command-r", 128_000),
        (r"jamba", 256_000),
    ))


def known_context_window(model: Optional[str]) -> Optional[int]:
    """La finestra nota della famiglia del modello (`KNOWN_CONTEXT_WINDOWS`), o None."""
    if not model:
        return None
    return next((window for pattern, window in KNOWN_CONTEXT_WINDOWS if pattern.search(model)), None)


class _Capabilities:
    """Quali modelli accettano immagini secondo il server che li serve, per provider e modello. Con la stessa lettura
    della lista, e con la stessa scadenza, si ricorda anche la finestra di contesto di ogni modello.

    Una lista letta vale CAPABILITY_TTL secondi (le voci spariscono da sole); dopo un errore non si riprova per
    CAPABILITY_RETRY secondi, così un server spento non costa un timeout a ogni chiamata. Le voci `permanent` vengono da
    un elenco che non si rilegge a ogni turno (la ricerca dei modelli Bedrock) e non scadono."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: Dict[Tuple[str, str], Tuple[bool, Optional[float]]] = {}  # → (vision, scadenza o None)
        self._windows: Dict[Tuple[str, str], Tuple[int, Optional[float]]] = {}  # → (token, scadenza o None)
        self._tools: Dict[Tuple[str, str], Tuple[bool, float]] = {}  # → (tool calling nativo, scadenza)
        self._efforts: Dict[Tuple[str, str], Tuple[str, float]] = {}  # → (sforzo minimo di ragionamento, scadenza)
        self._retry_at: Dict[str, float] = {}
        self._warned: set = set()

    def get(self, provider: str, model: str) -> Optional[bool]:
        with self._lock:
            entry = self._entries.get((provider, model))
            if entry is None or (entry[1] is not None and entry[1] <= self._clock()):
                return None
            return entry[0]

    def is_stale(self, provider: str) -> bool:
        with self._lock:
            return self._retry_at.get(provider, 0.0) <= self._clock()

    def window(self, provider: str, model: str) -> Optional[int]:
        with self._lock:
            entry = self._windows.get((provider, model))
            if entry is None or (entry[1] is not None and entry[1] <= self._clock()):
                return None
            return entry[0]

    def tools(self, provider: str, model: str) -> Optional[bool]:
        with self._lock:
            entry = self._tools.get((provider, model))
            if entry is None or entry[1] <= self._clock():
                return None
            return entry[0]

    def effort_floor(self, provider: str, model: str) -> Optional[str]:
        with self._lock:
            entry = self._efforts.get((provider, model))
            if entry is None or entry[1] <= self._clock():
                return None
            return entry[0]

    def store_listing(self, provider: str, declared: Mapping[str, Optional[bool]],
                      windows: Optional[Mapping[str, int]] = None, tools: Optional[Mapping[str, bool]] = None,
                      efforts: Optional[Mapping[str, str]] = None) -> None:
        """Una lista appena letta sostituisce le voci del provider; i modelli senza dichiarazione non hanno voce.
        `windows`: la finestra di contesto dei modelli che la dichiarano; `tools`: il tool calling nativo, idem."""
        with self._lock:
            now = self._clock()
            self._entries = {k: v for k, v in self._entries.items() if k[0] != provider or v[1] is None}
            for model, vision in declared.items():
                if vision is not None:
                    self._entries[(provider, model)] = (vision, now + CAPABILITY_TTL)
            self._windows = {k: v for k, v in self._windows.items() if k[0] != provider or v[1] is None}
            for model, window in (windows or {}).items():
                self._windows[(provider, model)] = (window, now + CAPABILITY_TTL)
            self._tools = {k: v for k, v in self._tools.items() if k[0] != provider}
            for model, flag in (tools or {}).items():
                self._tools[(provider, model)] = (flag, now + CAPABILITY_TTL)
            self._efforts = {k: v for k, v in self._efforts.items() if k[0] != provider}
            for model, effort in (efforts or {}).items():
                self._efforts[(provider, model)] = (effort, now + CAPABILITY_TTL)
            self._retry_at[provider] = now + CAPABILITY_TTL
            self._warned.discard(provider)

    def store_permanent(self, provider: str, declared: Mapping[str, bool]) -> None:
        with self._lock:
            for model, vision in declared.items():
                self._entries[(provider, model)] = (vision, None)

    def store_permanent_windows(self, provider: str, windows: Mapping[str, int]) -> None:
        with self._lock:
            for model, window in windows.items():
                self._windows[(provider, model)] = (window, None)

    def mark_failed(self, provider: str) -> bool:
        """Registra una lettura fallita; True la prima volta dopo l'ultima riuscita (chi chiama la scrive nel log)."""
        with self._lock:
            self._retry_at[provider] = self._clock() + CAPABILITY_RETRY
            first = provider not in self._warned
            self._warned.add(provider)
            return first

    def invalidate(self, provider: str, *, everything: bool = False) -> None:
        """Il provider è cambiato: la prossima richiesta rilegge la lista. `everything` toglie anche le voci permanenti."""
        with self._lock:
            self._retry_at.pop(provider, None)
            self._warned.discard(provider)
            self._entries = {k: v for k, v in self._entries.items()
                             if k[0] != provider or (v[1] is None and not everything)}
            self._windows = {k: v for k, v in self._windows.items()
                             if k[0] != provider or (v[1] is None and not everything)}
            self._tools = {k: v for k, v in self._tools.items() if k[0] != provider}
            self._efforts = {k: v for k, v in self._efforts.items() if k[0] != provider}


_CAPABILITIES = _Capabilities()


def accepts_images(provider: Union[str, "LLMProvider", None], model: Optional[str]) -> bool:
    """Se il modello di quel provider accetta immagini. L'unico punto che lo decide.

    `provider`: il provider stesso, il suo nome, o None per quello del turno (`turn_provider_var`). Risponde il server
    (`LLMProvider.accepts_images`); un provider che non si può usare (la ricerca dei modelli gira prima che ne abbia)
    vale quello che un elenco ufficiale ne ha detto, altrimenti il nome del modello."""
    if provider is None or isinstance(provider, str):
        name = provider or turn_provider_name()
        try:
            provider = get_provider(name)
        except ProviderUnavailableError:
            declared = _CAPABILITIES.get(name, model or "")
            return declared if declared is not None else guess_vision_from_name(model)
    return bool(provider.accepts_images(model))


def context_window(provider: Union[str, "LLMProvider", None], model: Optional[str]) -> Optional[int]:
    """La finestra di contesto del modello di quel provider, in token; None se non si conosce. L'unico punto che la decide.

    Viene dalla lista dei modelli del server (`context_length`, `context_window` o `meta.n_ctx`), la stessa lettura e la
    stessa cache delle capacità (`accepts_images`): nessuna richiesta in più e nessun modello caricato. Un provider
    cloud che non la dà (Bedrock) vale la tabella delle famiglie note; un altro, o un modello sconosciuto, None."""
    if provider is None or isinstance(provider, str):
        name = provider or turn_provider_name()
        try:
            provider = get_provider(name)
        except ProviderUnavailableError:
            return _CAPABILITIES.window(name, model or "")
    model = model or provider.default_model
    if not model:
        return None
    if provider.reads_model_metadata and _CAPABILITIES.is_stale(provider.name):
        provider._refresh_capabilities()
    window = _CAPABILITIES.window(provider.name, model)
    if window:
        return window
    return known_context_window(model) if getattr(provider, "known_context_windows", False) else None


def record_declared_context_windows(provider: str, windows: Mapping[str, int]) -> None:
    """Ricorda le finestre che un elenco ufficiale dei modelli dichiara (la ricerca dei modelli di un provider cloud)."""
    _CAPABILITIES.store_permanent_windows(provider, windows)


def record_listing(provider: str, entries: List[Mapping[str, Any]]) -> None:
    """Una lista di `GET /v1/models` appena letta dall'indirizzo salvato del provider (la ricerca dei modelli): vale
    come la lettura del provider stesso, che così non la ripete."""
    _CAPABILITIES.store_listing(provider, listing_vision(entries), listing_windows(entries), listing_tools(entries),
                                listing_effort_floors(entries))


def record_declared_vision(provider: str, declared: Mapping[str, bool]) -> None:
    """Ricorda cosa un elenco ufficiale dei modelli dice delle immagini (per Bedrock, ListFoundationModels)."""
    _CAPABILITIES.store_permanent(provider, declared)


# Ragionamento scritto dentro il testo: <think> (Ollama, llama.cpp senza parser) e <reasoning> (Bedrock, gpt-oss e altri)
_INLINE_REASONING_TAGS = ("think", "reasoning")
_INLINE_REASONING_RE = re.compile(r"<(think|reasoning)>(.*?)(?:</\1>|$)", flags=re.DOTALL | re.IGNORECASE)


def _extract_think_blocks(content: str) -> tuple[str, str]:
    """Estrae i blocchi <think>...</think> o <reasoning>...</reasoning> dal content: (testo, ragionamento)."""
    if not content:
        return "", ""
    parts = [m.group(2).strip() for m in _INLINE_REASONING_RE.finditer(content)]
    if not parts:
        return content, ""
    return _INLINE_REASONING_RE.sub("", content).strip(), "\n\n".join(p for p in parts if p)


class _InlineReasoningSplitter:
    """Durante lo streaming separa un blocco di ragionamento all'inizio del testo (`<think>` o `<reasoning>`): le sue
    parti escono come `reasoning`, il resto come `content`. Trattiene solo i pochi caratteri che potrebbero essere
    l'inizio di un tag spezzato tra due chunk."""

    def __init__(self):
        self.state = "start"  # start: prima del testo; inside: nel blocco; after: testo normale
        self.buf = ""
        self.close = ""

    def feed(self, text: str) -> List[Tuple[str, str]]:
        self.buf += text
        out: List[Tuple[str, str]] = []
        while self.buf:
            if self.state == "start":
                stripped = self.buf.lstrip()
                if not stripped:
                    return out
                match = re.match(r"<(think|reasoning)>", stripped, flags=re.IGNORECASE)
                if match:
                    self.state, self.close = "inside", f"</{match.group(1).lower()}>"
                    self.buf = stripped[match.end():]
                    continue
                if any(f"<{t}>".startswith(stripped.lower()) for t in _INLINE_REASONING_TAGS):
                    return out  # forse l'inizio del tag: aspetta il chunk dopo
                self.state = "after"
            elif self.state == "inside":
                idx = self.buf.lower().find(self.close)
                if idx >= 0:
                    if idx:
                        out.append(("reasoning", self.buf[:idx]))
                    self.buf = self.buf[idx + len(self.close):].lstrip()
                    self.state = "after"
                    continue
                keep = len(self.close) - 1
                ready, self.buf = (self.buf[:-keep], self.buf[-keep:]) if len(self.buf) > keep else ("", self.buf)
                if ready:
                    out.append(("reasoning", ready))
                return out
            else:
                out.append(("content", self.buf))
                self.buf = ""
        return out

    def flush(self) -> List[Tuple[str, str]]:
        """A fine stream: quello che era trattenuto."""
        rest, self.buf = self.buf, ""
        if not rest:
            return []
        return [("reasoning" if self.state == "inside" else "content", rest)]


def _accumulate_tool_calls(acc: Dict[int, Dict[str, str]], deltas: List[Dict[str, Any]]) -> None:
    """Un chunk dello stream con `delta.tool_calls`: ogni elemento porta `index` e, a pezzi, `id`, `function.name` e
    `function.arguments` (la stringa JSON arriva spezzata). Un server che non manda `index` manda ogni chiamata intera:
    una con `id` è nuova, una senza continua l'ultima."""
    for item in deltas:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if not isinstance(index, int):
            index = len(acc) if (item.get("id") or not acc) else max(acc)
        call = acc.setdefault(index, {"id": "", "name": "", "arguments": ""})
        if item.get("id"):
            call["id"] = str(item["id"])
        function = item.get("function") or {}
        name = function.get("name")
        if name and name != call["name"]:
            call["name"] += name
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        if arguments:
            call["arguments"] += str(arguments)


def _finish_tool_calls(acc: Dict[int, Dict[str, str]]) -> List[Dict[str, str]]:
    """Le chiamate accumulate, in ordine di indice, con un id dove il server non l'ha dato. Una senza nome non è una
    chiamata."""
    return [{"id": call["id"] or f"call_{uuid.uuid4().hex[:12]}", "name": call["name"], "arguments": call["arguments"]}
            for _, call in sorted(acc.items()) if call["name"]]


class OpenAICompatProvider(LLMProvider):
    """Adapter generico per endpoint OpenAI-compatible (llama.cpp server, vLLM, LM Studio).

    `llama_cpp` (vero per llama-swap e llama-server): avanzamento del prompt, caricamento dei modelli, watchdog delle
    risorse e campi del ragionamento di llama.cpp. Falso per un altro motore (vLLM, LM Studio): solo i campi standard
    delle Chat Completions, nessun caricamento, ragionamento spento. `api_key`: facoltativa, inviata come `Bearer`."""

    # Il server gira su una GPU che il processo condivide col modello: un 502 durante un'immagine è la VRAM esaurita
    local_gpu = True
    # `GET /models` dichiara per modello se accetta immagini (`capabilities.vision`, `architecture.input_modalities`)
    reads_model_metadata = True

    def in_house(self) -> bool:
        return self._address_in_house(self.base_url)

    def __init__(self, base_url: str, default_model: str, name: str = "openai-compat", timeout: float = 120.0, *,
                 api_key: str = "", llama_cpp: bool = True):
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.name = name
        self.timeout = timeout
        self.api_key = api_key
        self.llama_cpp = llama_cpp
        if not llama_cpp:
            self.reasoning_controls = False
            self.local_gpu = False

    def _auth_headers(self) -> Dict[str, str]:
        return {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _get_kwargs(self) -> Dict[str, Any]:
        """Argomenti delle richieste GET al server: l'header di autenticazione, solo se c'è una chiave."""
        headers = self._auth_headers()
        return {"headers": headers} if headers else {}

    def supports_tools(self, model: Optional[str] = None) -> bool:
        """Vero salvo un rifiuto già visto o un elenco dei modelli che lo dichiara senza tool (`supported_parameters`)."""
        model = model or self.default_model
        if (self.name, model) in _TOOLS_REJECTED:
            return False
        return _CAPABILITIES.tools(self.name, model) is not False

    def _common_payload(self, messages, model, max_tokens, sampling: Dict[str, Any], json_mode=False, json_schema=None,
                        tools=None, tool_choice=None) -> dict:
        """La parte della richiesta che ogni endpoint OpenAI-compatible capisce."""
        if not self.llama_cpp:
            # `reasoning_content` è un campo di llama.cpp: gli altri endpoint possono rifiutare la richiesta
            messages = [{k: v for k, v in m.items() if k != "reasoning_content"} for m in messages]
        payload = {
            "model": model or self.default_model,
            "messages": messages,
            "max_tokens": max_tokens,
            **sampling,
        }
        if json_schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "response", "schema": json_schema}}
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        return payload

    def _build_payload(self, messages, model, max_tokens, reasoning: Reasoning, json_mode=False, json_schema=None,
                       tools=None, tool_choice=None) -> dict:
        if not self.llama_cpp:
            sampling = {k: v for k, v in reasoning.sampling.params().items() if k in SAMPLING_PARAMS}
            return self._common_payload(messages, model, max_tokens, sampling, json_mode, json_schema, tools, tool_choice)
        # Ragionamento e avanzamento del prompt sono estensioni di llama.cpp
        payload = self._common_payload(messages, model, max_tokens, reasoning.sampling.params(), json_mode, json_schema,
                                       tools, tool_choice)
        payload.update(reasoning.payload())
        payload["return_progress"] = True
        # I conteggi arrivano a ogni pezzo: una risposta interrotta (dall'utente o da STOP_STREAM) ha le sue metriche
        payload["timings_per_token"] = True
        return payload

    def _chat_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _request_kwargs(self, payload: dict) -> Dict[str, Any]:
        """Corpo e header della richiesta, ricalcolati a ogni tentativo (un'autenticazione firmata ha un'ora)."""
        headers = self._auth_headers()
        return {"json": payload, "headers": headers} if headers else {"json": payload}

    def _transcribe(self, wav: bytes, model: str, language: Optional[str]) -> str:
        """`POST /audio/transcriptions` (OpenAI). Il testo non finisce nei log, nemmeno da un errore: del corpo restano
        solo le etichette."""
        fields = {"model": model, "temperature": "0", **({"language": language} if language else {})}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(f"{self.base_url}/audio/transcriptions", data=fields,
                                  files={"file": ("audio.wav", wav, "audio/wav")}, **self._get_kwargs())
        except httpx.HTTPError as e:
            raise LLMUnavailableError(f"trascrizione: {type(e).__name__}") from None
        if res.status_code != 200:
            raise LLMUnavailableError(f"trascrizione: HTTP {res.status_code}{_error_labels(res.text)}")
        try:
            text = res.json()["text"]
        except (ValueError, KeyError, TypeError):
            text = None
        if not isinstance(text, str):
            raise LLMUnavailableError("trascrizione: risposta senza testo")
        return text

    def _speak(self, text: str, model: str, voice: Optional[str]) -> bytes:
        """`POST /audio/speech` (OpenAI). WAV perché llama-server rifiuta i formati compressi."""
        payload = {"model": model, "input": text, "response_format": "wav", **({"voice": voice} if voice else {})}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(f"{self.base_url}/audio/speech", json=payload, **self._get_kwargs())
        except httpx.HTTPError as e:
            raise LLMUnavailableError(f"sintesi vocale: {type(e).__name__}") from None
        if res.status_code != 200:
            raise LLMUnavailableError(f"sintesi vocale: HTTP {res.status_code}{_error_labels(res.text)}")
        return res.content

    def _http_error_reason(self, status: int, body: str) -> str:
        return f"HTTP {status}"

    def _reason(self, status: int, body: str) -> str:
        """Il motivo di una risposta HTTP non riuscita, come va nel risultato."""
        return f"HTTP {status}{_error_labels(body)}" if _quiet_call() else self._http_error_reason(status, body)

    def _http_failure(self, status: int, body: str) -> Dict[str, Any]:
        """Il risultato fallito di una risposta HTTP non riuscita."""
        error = llm_errors.parse_http_error(status, body)
        extra = {"error_param": error.param} if error.param else {}
        return _failed(self._reason(status, body), llm_errors.kind_of(error), error_type=llm_errors.http_type(status), **extra)

    def _prepare(self, model: str) -> Optional[str]:
        """Prima della richiesta: il motivo per cui il modello non si può usare, altrimenti lo carica (None = si parte).

        llama-swap risponderebbe con un 404 generico: qui il motivo arriva fino all'utente."""
        if not self.llama_cpp:
            return None
        reason = unavailable_reason(model)
        if reason:
            return reason
        self.ensure_model_loaded(model)
        return None

    def load_model(self, model: str) -> Dict[str, Any]:
        """Avvia il caricamento su llama-swap: una richiesta a /upstream carica il modello e resta aperta finché è pronto.

        Non serve attenderla: chiusa la connessione il caricamento prosegue. Solo se la GPU sta servendo un altro
        modello la richiesta è ancora in coda e decade con la connessione; la chat successiva si accoda comunque.
        """
        if not self.llama_cpp:
            return {"status": "unsupported"}
        reason = unavailable_reason(model)
        if reason:
            return {"status": "error", "code": 409, "detail": reason}
        url = f"{server_root(self.base_url)}/upstream/{quote(model, safe='')}/health"
        try:
            with httpx.Client(timeout=httpx.Timeout(LOAD_REQUEST_WAIT, connect=5.0)) as client:
                res = client.get(url)
            if res.status_code == 200:
                return {"status": "ok", "detail": "already_loaded"}
            return {"status": "error", "code": res.status_code, "detail": res.text}
        except httpx.ReadTimeout:
            return {"status": "ok", "detail": "loading"}
        except Exception as e:
            logger.warning(f"[{self.name}] Failed to load model {model}: {e}")
            return {"status": "error", "detail": str(e)}

    def parallel_slots(self, model: Optional[str] = None) -> int:
        effective_model = model or self.default_model
        if not effective_model or not self.llama_cpp:
            return 1
        try:
            with httpx.Client(timeout=CAPABILITY_TIMEOUT) as client:
                # Prima si guarda se è caricato: chiedere a `/upstream` lo caricherebbe, al posto di quello in uso
                running = client.get(f"{server_root(self.base_url)}/running").json().get("running", [])
                if not any(r.get("model") == effective_model and r.get("state") == "ready" for r in running):
                    return 1
                props = client.get(f"{server_root(self.base_url)}/upstream/{quote(effective_model, safe='')}/props").json()
            return max(1, int(props.get("total_slots") or 1))
        except Exception as e:
            logger.info(f"[{self.name}] Posti del modello non letti, ne vale uno: {type(e).__name__}")
            return 1

    def ensure_model_loaded(self, model: Optional[str] = None, timeout: float = 180.0) -> bool:
        """Assicura che il modello sia caricato in VRAM prima di procedere con l'inferenza."""
        effective_model = model or self.default_model
        if not effective_model or not self.llama_cpp:
            return True

        try:
            details = self.list_models_with_details()
            for d in details:
                if d.get("id") == effective_model and d.get("is_loaded"):
                    return True
        except Exception:
            pass

        logger.info(f"[{self.name}] Modello '{effective_model}' non caricato in VRAM. Richiesta di load in corso...")
        requested = time.monotonic()
        load_res = self.load_model(effective_model)
        if load_res.get("detail") == "already_loaded":
            return True
        if load_res.get("status") != "ok":
            # Server irraggiungibile, load non supportato o modello sconosciuto: attendere non serve
            logger.warning(f"[{self.name}] Load del modello '{effective_model}' non avviato: {load_res.get('detail')}")
            return False

        try:
            return self._wait_until_loaded(effective_model, timeout)
        finally:
            _load_wait_ms.set(int((time.monotonic() - requested) * 1000))

    def _wait_until_loaded(self, effective_model: str, timeout: float) -> bool:
        """Attende che il server dica caricato il modello di cui ha avviato il load."""
        start_wait = time.time()
        while time.time() - start_wait < timeout:
            sess = current_session_var.get()
            if sess and sess.is_stopped():
                return False
            time.sleep(1.0)
            try:
                details = self.list_models_with_details()
                for d in details:
                    if d.get("id") == effective_model and d.get("is_loaded"):
                        logger.info(f"[{self.name}] Modello '{effective_model}' caricato in {round(time.time() - start_wait, 1)}s")
                        return True
            except Exception:
                pass

        logger.warning(f"[{self.name}] Timeout attesa caricamento modello '{effective_model}'")
        return False

    def _chat(self, messages, *, model=None, max_tokens=4096, reasoning: Reasoning,
              stream_callback=None, json_mode=False, json_schema=None, tools=None, tool_choice=None) -> Dict[str, Any]:
        """Chat completion sempre in streaming, con l'avanzamento dell'elaborazione del prompt.

        llama.cpp invia un chunk per ogni batch del prompt: un prompt lungo non fa scattare il timeout di lettura,
        e se il client si disconnette il server lo vede al batch successivo e libera lo slot.
        """
        effective_model = model or self.default_model
        reason = self._prepare(effective_model)
        if reason:
            return _failed(reason)
        payload = self._build_payload(messages, model, max_tokens, reasoning, json_mode=json_mode,
                                      json_schema=json_schema, tools=tools, tool_choice=tool_choice)

        sess = current_session_var.get()
        if _stopped(sess):
            return {"content": "", "reasoning_content": "", "metrics": {}}

        start_t = time.time()
        has_image = _carries_image(messages)
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    with client.stream("POST", self._chat_url(), **self._request_kwargs(payload)) as res:
                        if res.status_code != 200:
                            res.read()
                            logger.warning(f"[{self.name}] LLM status {_status_detail(res.status_code, res.text)}")
                            if res.status_code == 502 and has_image and self.local_gpu:
                                # llama-swap risponde 502 quando il processo muore a metà richiesta: con un'immagine è
                                # il grafo dell'encoder che non entra nella VRAM (il corpo dell'errore non lo dice)
                                return _failed(GPU_MEMORY_REASON, error_type=llm_errors.http_type(502), images_refused=True)
                            if (res.status_code == 400 and attempt < CONNECT_ATTEMPTS and "response_format" in payload
                                    and "response_format" in res.text):
                                # Il server non sa vincolare l'output: il prompt chiede comunque il JSON e chi chiama lo
                                # valida. Senza questo ogni turno perderebbe il router, che ripiega sulle parole chiave
                                logger.warning(f"[{self.name}] '{effective_model}' rifiuta response_format: ritento senza")
                                payload.pop("response_format")
                                continue
                            failure = self._http_failure(res.status_code, res.text)
                            if has_image and res.status_code in IMAGE_REFUSALS:
                                failure["images_refused"] = True
                            return failure
                        return self._consume_stream(res, stream_callback, sess, start_t)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                # La richiesta non è arrivata al server: ritentare non duplica lavoro
                logger.warning(f"[{self.name}] connessione LLM fallita ({attempt}/{CONNECT_ATTEMPTS}): {_exception_text(e)}")
            except httpx.TimeoutException as e:
                # Il server ha la richiesta ma non risponde: un retry si accoderebbe dietro quella abbandonata
                logger.warning(f"[{self.name}] timeout LLM, nessun retry: {type(e).__name__ if _quiet_call() else repr(e)}")
                return _failed("timeout", llm_errors.OVERLOADED, error_type=llm_errors.TYPE_TIMEOUT)
            except Exception as e:
                logger.warning(f"[{self.name}] LLM call failed unexpectedly: {_exception_text(e)}")
                kind = llm_errors.TYPE_CONNECTION if isinstance(e, httpx.TransportError) else llm_errors.TYPE_OTHER
                return _failed(_exception_text(e), error_type=kind)
        return _failed("connessione fallita", llm_errors.OVERLOADED, error_type=llm_errors.TYPE_CONNECTION)

    def _consume_stream(self, res, stream_callback: Optional[StreamCallback], sess, start_t: float) -> Dict[str, Any]:
        content_acc, reasoning_acc = "", ""
        # Usato solo se il server non manda `reasoning_content`: il ragionamento arriva dentro il testo
        splitter = _InlineReasoningSplitter()
        inline_reasoning = ""

        cut = False

        def emit_content(c_part: str) -> None:
            nonlocal content_acc, inline_reasoning, cut
            pieces = [("content", c_part)] if reasoning_acc else splitter.feed(c_part)
            for kind, text in pieces:
                if kind == "reasoning":
                    inline_reasoning += text
                    if stream_callback:
                        stream_callback({"type": "reasoning", "delta": text})
                else:
                    content_acc += text
                    if stream_callback and stream_callback({"type": "content", "delta": text}) is STOP_STREAM:
                        cut = True
        raw_usage = None
        timings = None
        first_token_time = None
        first_word_at: Optional[float] = None  # il primo pezzo di testo o di ragionamento, per le metriche
        # Chiamate di tool a pezzi: indice -> {id, name, arguments (stringa che cresce)}
        tool_calls: Dict[int, Dict[str, str]] = {}
        # Il motivo e la classe di un errore del server nello stream; `finished`: è arrivata la fine della risposta
        failure: Optional[Tuple[str, Optional[str]]] = None
        finished = False
        for line in res.iter_lines():
            if _stopped(sess):
                logger.info(f"[{self.name}] LLM stream interrotto da session stop")
                break
            if sess:
                sess.pause_event.wait(timeout=300)
                if sess.is_stopped():
                    break
            if line == "data: [DONE]":
                finished = True
                continue
            if not line.startswith("data: "):
                continue
            try:
                chunk = json.loads(line[6:])
                if chunk.get("usage"):
                    raw_usage = chunk["usage"]
                if chunk.get("timings"):
                    timings = chunk["timings"]
                if chunk.get("error"):
                    failure = llm_errors.stream_error(chunk["error"])
                choices = chunk.get("choices")
                if choices:
                    if choices[0].get("finish_reason"):
                        finished = True
                        if choices[0]["finish_reason"] == "error" and failure is None:
                            failure = llm_errors.stream_error(None)
                    delta = choices[0].get("delta") or {}
                    r_part = delta.get("reasoning_content")
                    if first_word_at is None and (r_part or delta.get("content")):
                        first_word_at = time.monotonic()
                    if r_part:
                        if first_token_time is None:
                            first_token_time = time.time()
                        reasoning_acc += r_part
                        if stream_callback:
                            stream_callback({"type": "reasoning", "delta": r_part})
                    c_part = delta.get("content")
                    if c_part:
                        if first_token_time is None:
                            first_token_time = time.time()
                        emit_content(c_part)
                    if delta.get("tool_calls"):
                        if first_token_time is None:
                            first_token_time = time.time()
                        _accumulate_tool_calls(tool_calls, delta["tool_calls"])
            except Exception as e:
                logger.warning(f"[{self.name}] SSE parse error: {_exception_text(e)}")
            if failure:
                break
            if cut:
                if not tool_calls:
                    break  # chiusa la connessione, il server smette di generare
                cut = False

        if _stopped(sess):
            failure = None  # uno stop chiude lo stream dove vuole: non è un errore
        elif failure is None and not finished and not cut and self.llama_cpp:
            # llama.cpp chiude ogni risposta con `finish_reason` e `[DONE]`: senza nessuno dei due è a metà. Per gli altri
            # server non è verificato e lo stream chiuso vale come completo
            failure = ("il server ha chiuso lo stream prima della fine", llm_errors.SERVER_ERROR)

        # Di uno stream fallito il pezzo trattenuto (l'inizio di un tag) non si mostra
        for kind, text in [] if failure else splitter.flush():
            if kind == "reasoning":
                inline_reasoning += text
                if stream_callback:
                    stream_callback({"type": "reasoning", "delta": text})
            else:
                content_acc += text
                if stream_callback:
                    stream_callback({"type": "content", "delta": text})
        if not reasoning_acc:
            reasoning_acc = inline_reasoning
            # Un blocco non all'inizio del testo, o più di uno: il controllo di sempre sul testo intero
            content_acc, extracted = _extract_think_blocks(content_acc)
            if extracted:
                reasoning_acc = f"{reasoning_acc}\n\n{extracted}".strip()

        duration_s = round(time.time() - start_t, 2)
        reused = _reused_tokens(timings, raw_usage)
        if timings and timings.get("predicted_per_second"):
            tok_per_s = round(float(timings["predicted_per_second"]), 1)
            c_tok = timings.get("predicted_n", 0)
            p_tok = timings.get("prompt_n", 0) + reused
            tot_tok = p_tok + c_tok
            logger.info(f"[{self.name}] prompt {timings.get('prompt_n', 0)} token elaborati + {reused} "
                        f"dalla cache ({round(timings.get('prompt_ms', 0) / 1000, 1)} s), {c_tok} generati in {duration_s} s")
        else:
            if raw_usage:
                p_tok = raw_usage.get("prompt_tokens", 0)
                c_tok = raw_usage.get("completion_tokens", 0)
                tot_tok = raw_usage.get("total_tokens", p_tok + c_tok)
            else:
                c_tok = max(1, len(content_acc + reasoning_acc) // 4) if (content_acc or reasoning_acc) else 0
                p_tok = 0
                tot_tok = c_tok
            gen_duration = (time.time() - first_token_time) if first_token_time else duration_s
            tok_per_s = round(c_tok / max(gen_duration, 0.001), 1)

        metrics = {
            "prompt_tokens": p_tok,
            "completion_tokens": c_tok,
            # Anche gli argomenti delle chiamate di tool sono testo generato che non è ragionamento
            "reasoning_tokens": _reasoning_tokens(raw_usage, c_tok, reasoning_acc,
                                                  content_acc + "".join(c["name"] + c["arguments"] for c in tool_calls.values())),
            "total_tokens": tot_tok,
            "duration_s": duration_s,
            "tok_per_s": tok_per_s,
        }
        if timings:
            # Token del prompt riusati dalla cache e tempo di elaborazione dei soli token nuovi
            metrics["cached_tokens"] = reused
            metrics["prompt_ms"] = int(timings.get("prompt_ms", 0))
            metrics["completion_ms"] = int(timings.get("predicted_ms", 0))
        elif raw_usage:
            # Gli altri server (OpenAI, cloud) li riportano nel campo `usage`; `prompt_tokens` li comprende già
            cached = ((raw_usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
            if isinstance(cached, int) and not isinstance(cached, bool) and cached > 0:
                metrics["cached_tokens"] = cached
        # Con la callback le metriche passano dalla StreamSession, che le accumula e le inoltra ai subscriber
        if stream_callback:
            stream_callback({"type": "metrics", "metrics": metrics})
        elif sess:
            sess.record_metrics(metrics)
        word = {} if first_word_at is None else {"first_word_at": first_word_at}
        if failure:
            # Niente `content` né chiamate di tool: chi legge il risultato non li scambia per una risposta intera
            return _failed(*failure, metrics=metrics, reasoning_content=reasoning_acc.strip(),
                           partial_content=content_acc.strip(), error_type=llm_errors.TYPE_STREAM, **word)
        result = {"content": content_acc.strip(), "reasoning_content": reasoning_acc.strip(), "metrics": metrics, **word}
        calls = _finish_tool_calls(tool_calls)
        if calls:
            result["tool_calls"] = calls
        if cut:
            result["cut"] = True
        return result

    def health(self) -> bool:
        try:
            with httpx.Client(timeout=3.0) as client:
                res = client.get(f"{self.base_url}/models", **self._get_kwargs())
            return res.status_code == 200
        except Exception:
            return False

    def _server_model(self) -> str:
        """Il modello già caricato, altrimenti il primo utilizzabile della lista: non richiede un nome nel codice.
        Un modello persistente (di servizio) solo se il server non ha altro."""
        usable = [m for m in self._fetch_models() if m.get("available", True)]
        models = [m for m in usable if not m["is_persistent"]] or usable
        chosen = (next((m for m in models if m["is_loaded"]), None)
                  or next((m for m in models if m["is_loading"]), None)
                  or (models[0] if models else None))
        return chosen["id"] if chosen else ""

    def _fetch_models(self) -> List[Dict[str, Any]]:
        """Modelli di llama-swap, lista vuota se il server non risponde. Lo stato viene da /running: /models dice
        `loaded` già durante il caricamento. La stessa lettura aggiorna cosa il server dichiara delle immagini."""
        try:
            with httpx.Client(timeout=5.0) as client:
                res = client.get(f"{self.base_url}/models", **self._get_kwargs())
                # Lo stato dei processi è di llama-swap: un altro motore serve già caricati i modelli che elenca
                running = client.get(f"{server_root(self.base_url)}/running") if self.llama_cpp else None
            if res.status_code == 200:
                states = {}
                if running is not None and running.status_code == 200:
                    states = {r["model"]: r.get("state") for r in running.json().get("running", [])}

                entries = [m for m in res.json().get("data", []) if m.get("id")]
                vision = listing_vision(entries)
                windows = listing_windows(entries)
                _CAPABILITIES.store_listing(self.name, vision, windows, listing_tools(entries),
                                            listing_effort_floors(entries))
                details = []
                for m in entries:
                    m_id = m["id"]
                    declared = vision.get(m_id)
                    is_vis = declared if declared is not None else guess_vision_from_name(m_id)
                    input_mods = declared_input_modalities(m) or (["text", "image"] if is_vis else ["text"])
                    status_val = model_status(states.get(m_id)) if self.llama_cpp else "loaded"
                    details.append({
                        "id": m_id,
                        "is_vision": is_vis,
                        "input_modalities": input_mods,
                        "context_window": windows.get(m_id),
                        "status": status_val,
                        "is_loaded": (status_val == "loaded"),
                        "is_loading": (status_val == "loading"),
                        "is_persistent": declared_persistent(m),
                        **(availability_fields(m_id) if self.llama_cpp else {}),
                    })
                return details
            self._capabilities_unreadable(f"HTTP {res.status_code}")
        except Exception as e:
            logger.warning(f"[{self.name}] Failed to list models with details: {e}")
            self._capabilities_unreadable(e)
        return []

    def _capabilities_unreadable(self, reason: Any) -> None:
        """La lista dei modelli non si legge: per un po' non si riprova e vale il nome; lo dice il log, una volta."""
        if _CAPABILITIES.mark_failed(self.name):
            logger.warning(f"[{self.name}] Capacità dei modelli non leggibili ({reason}): le immagini si decidono dal "
                           f"nome del modello finché il server non risponde")

    def _refresh_capabilities(self) -> None:
        # Una sola richiesta breve a `GET /models`: legge soltanto, non carica nessun modello
        try:
            with httpx.Client(timeout=CAPABILITY_TIMEOUT) as client:
                res = client.get(f"{self.base_url}/models", **self._get_kwargs())
            if res.status_code != 200:
                raise RuntimeError(f"HTTP {res.status_code}")
            entries = [m for m in res.json().get("data", []) if m.get("id")]
        except Exception as e:
            self._capabilities_unreadable(e)
            return
        _CAPABILITIES.store_listing(self.name, listing_vision(entries), listing_windows(entries), listing_tools(entries),
                                    listing_effort_floors(entries))

    def list_models_with_details(self) -> List[Dict[str, Any]]:
        """Modelli del server; se non risponde, una sola voce con il modello predefinito."""
        details = self._fetch_models()
        if details:
            return details
        fallback_id = self.default_model or "default"
        # Il server non risponde: vale l'ultima lettura ancora valida, altrimenti il nome (nessuna nuova richiesta)
        declared = _CAPABILITIES.get(self.name, fallback_id)
        vision = declared if declared is not None else guess_vision_from_name(fallback_id)
        return [{
            "id": fallback_id,
            "is_vision": vision,
            "input_modalities": ["text", "image"] if vision else ["text"],
            "status": "loaded",
            "is_loaded": True,
            "is_loading": False,
        }]

    def list_models(self) -> List[str]:
        return [m["id"] for m in self.list_models_with_details()]


def cloud_http_error_reason(status: int, body: str, hints: Mapping[int, str]) -> str:
    """Il motivo breve di una risposta HTTP non riuscita di un servizio cloud: stato, suggerimento e, se il corpo ha
    un campo `message`, quello tagliato a 200 caratteri. Mai altro del corpo."""
    reason = f"HTTP {status}"
    if status in hints:
        reason += f": {hints[status]}"
    elif status >= 500:
        reason += ": errore del servizio"
    message = llm_errors.parse_http_error(status, body).message
    if message and status in (401, 403) and re.search(r"not authorized to perform|AccessDenied", message, re.I):
        # Bedrock risponde 401 anche quando la credenziale è buona ma manca un permesso IAM (per esempio un profilo global.*)
        reason = f"HTTP {status}: permesso IAM mancante per questo modello"
    return f"{reason} ({message[:200]})" if message else reason


class CloudOpenAIProvider(OpenAICompatProvider):
    """Endpoint OpenAI-compatible di un servizio cloud: AWS Bedrock (`bedrock-runtime`) o un servizio generico
    (OpenRouter, OpenAI e simili).

    Rispetto al server locale: si autentica con una chiave `Authorization: Bearer` oppure firma la richiesta con
    SigV4 (la chiave, se c'è, ha la precedenza); non manda i campi di llama.cpp (`return_progress`,
    `chat_template_kwargs`, `reasoning_budget_tokens`) né i parametri di campionamento fuori dallo standard OpenAI; non
    carica modelli e non consulta il watchdog; i modelli vengono dalla configurazione; il ragionamento resta spento (nessun modello cloud ha ancora un profilo in app.llm.reasoning).
    Gli errori HTTP diventano un risultato fallito con il motivo, senza ritentare: un nuovo tentativo di una richiesta
    arrivata al server potrebbe essere pagato due volte. Fa eccezione un 400 che nomina un parametro di campionamento:
    si ripete una volta senza quel parametro e il modello lo ricorda (finché il provider non viene ricostruito).
    Un 403 segna il modello come non disponibile per l'account, finché non risponde di nuovo.
    """

    # Cosa i modelli accettano (immagini, finestra, tool): l'endpoint di Bedrock non ha `GET /models` e lo legge da
    # `capability_reader` (ListFoundationModels); un servizio generico (`lists_models`) lo dichiara nel suo `GET /models`.
    # Senza nessuno dei due vale il nome del modello
    reads_model_metadata = False
    # La finestra di contesto: da un elenco che la dichiara (record_declared_context_windows) o dalla tabella delle famiglie
    known_context_windows = True

    _HTTP_HINTS = {
        401: "chiave o credenziali non valide",
        403: "accesso negato (permessi o modello non abilitato)",
        404: "indirizzo o modello non trovato",
        429: "limite di richieste o quota raggiunto",
    }

    def in_house(self) -> bool:
        return False  # si paga, qualunque sia il suo indirizzo

    def __init__(self, base_url: str, models: List[str], name: str, *, api_key: str = "", access_key: str = "",
                 secret_key: str = "", session_token: str = "", region: str = "", service: str = "bedrock",
                 timeout: float = 120.0, clock=None,
                 capability_reader: Optional[Callable[[], Mapping[str, bool]]] = None, lists_models: bool = False):
        if not models:
            raise ValueError(f"Provider '{name}': nessun modello configurato.")
        super().__init__(base_url, models[0], name=name, timeout=timeout, api_key=api_key, llama_cpp=False)
        # modello → accetta immagini, dall'elenco ufficiale; con la stessa scadenza e attesa dopo un errore di `/models`
        self._capability_reader = capability_reader
        self.lists_models = lists_models and capability_reader is None
        self.reads_model_metadata = capability_reader is not None or self.lists_models
        self.models = list(models)
        self.access_key = access_key
        self.secret_key = secret_key
        self.session_token = session_token
        self.region = region
        self.service = service
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        # modello → parametri di campionamento che ha rifiutato; modello → motivo per cui l'account non lo può usare
        self._rejected: Dict[str, set] = {}
        self._unavailable: Dict[str, str] = {}

    def _build_payload(self, messages, model, max_tokens, reasoning: Reasoning, json_mode=False, json_schema=None,
                       tools=None, tool_choice=None) -> dict:
        """Solo il campionamento che il modello accetta (app.llm.cloud_rules): i profili locali non valgono."""
        effective = model or self.default_model
        sampling = sampling_for(effective, reasoning.sampling.params(), self._rejected.get(effective, ()))
        payload = self._common_payload(messages, model, max_tokens, sampling, json_mode, json_schema, tools, tool_choice)
        effort = self._effort_floor(effective, reasoning)
        if effort:
            payload["reasoning"] = {"effort": effort}
        return payload

    def _effort_floor(self, model: Optional[str], reasoning: Reasoning) -> Optional[str]:
        """Un modello che ragiona di base (OpenRouter: spesso con sforzo `max`) spende in ragionamento anche una
        classificazione: senza ragionamento si chiede lo sforzo più basso che il suo elenco dichiara."""
        if not self.lists_models or reasoning.enabled:
            return None
        if _CAPABILITIES.is_stale(self.name):
            self._refresh_capabilities()
        return _CAPABILITIES.effort_floor(self.name, model)

    def sent_reasoning(self, model: Optional[str], reasoning: Reasoning) -> Optional[str]:
        # I profili locali non valgono: arriva solo lo sforzo minimo dichiarato, se c'è
        return self._effort_floor(model or self.default_model, reasoning)

    def _request_kwargs(self, payload: dict) -> Dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        else:
            headers.update(sigv4.sign_request(
                method="POST", url=self._chat_url(), headers=headers, body=body, access_key=self.access_key,
                secret_key=self.secret_key, session_token=self.session_token or None, region=self.region,
                service=self.service, timestamp=self._clock()))
        return {"content": body, "headers": headers}

    def _http_error_reason(self, status: int, body: str) -> str:
        return cloud_http_error_reason(status, body, self._HTTP_HINTS)

    def _refresh_capabilities(self) -> None:
        if self.lists_models:
            super()._refresh_capabilities()
            return
        try:
            declared = dict(self._capability_reader())
        except Exception as e:
            self._capabilities_unreadable(e)
            return
        _CAPABILITIES.store_listing(self.name, {m: bool(v) for m, v in declared.items()})

    def _http_failure(self, status: int, body: str) -> Dict[str, Any]:
        error = llm_errors.parse_http_error(status, body)
        if status == 403:
            # Un cloud risponde 403 a un modello che l'account non può usare: il suo messaggio è la nota del catalogo
            reason = self._reason(status, body)
            note = reason if _quiet_call() else error.message or reason
            return _failed(reason, llm_errors.MODEL_UNAVAILABLE, note=note[:200], error_type=llm_errors.http_type(status))
        result = super()._http_failure(status, body)
        if result["error_kind"] == llm_errors.PARAMETER_REJECTED and error.param in SAMPLING_PARAMS:
            result["rejected_param"] = error.param
        return result

    def _chat(self, messages, *, model=None, **kwargs) -> Dict[str, Any]:
        effective = model or self.default_model
        result = super()._chat(messages, model=model, **kwargs)
        param = result.pop("rejected_param", None)
        if param:
            # Un solo nuovo tentativo, senza il parametro: la richiesta è stata rifiutata prima di generare
            logger.warning(f"[{self.name}] {effective} rifiuta '{param}': nuovo tentativo senza")
            self._rejected.setdefault(effective, set()).add(param)
            result = super()._chat(messages, model=model, **kwargs)
            result.pop("rejected_param", None)
        note = result.pop("note", None)
        if result.get("error_kind") == llm_errors.MODEL_UNAVAILABLE:
            self._unavailable[effective] = note
        elif not result.get("error") and (result.get("content") or result.get("reasoning_content")):
            self._unavailable.pop(effective, None)
        return result

    def _server_model(self) -> str:
        return self.models[0]

    def supports_tools(self, model: Optional[str] = None) -> bool:
        # Un servizio generico dichiara per modello se fa tool calling (OpenRouter rifiuta con 404 una richiesta con
        # `tools` per un modello che non lo fa): l'elenco si rilegge quando è scaduto
        if self.lists_models and _CAPABILITIES.is_stale(self.name):
            self._refresh_capabilities()
        return super().supports_tools(model)

    def health(self) -> bool:
        if not self.lists_models:
            # L'endpoint di Bedrock non ha niente da interrogare gratis: configurato vale come raggiungibile
            return True
        # Un servizio generico ha `GET /models`, gratuito: risponde se l'indirizzo e la chiave sono giusti
        return super().health()

    def load_model(self, model: str) -> Dict[str, Any]:
        return {"status": "ok", "detail": "already_loaded"}

    def ensure_model_loaded(self, model: Optional[str] = None, timeout: float = 180.0) -> bool:
        return True

    def list_models_with_details(self) -> List[Dict[str, Any]]:
        # Un modello cloud non sta nella VRAM del homelab: `remote`, mai "caricato" (il badge "In VRAM" è dei locali)
        vision = {m: self.accepts_images(m) for m in self.models}
        return [{
            "id": m,
            "is_vision": vision[m],
            "input_modalities": ["text", "image"] if vision[m] else ["text"],
            "context_window": context_window(self, m),
            "status": "remote",
            "is_loaded": False,
            "is_loading": False,
            "available": m not in self._unavailable,
            "availability_note": self._unavailable.get(m),
        } for m in self.models]

    def list_models(self) -> List[str]:
        return list(self.models)


class OllamaProvider(LLMProvider):
    """Adapter per Ollama via API nativa (/api/chat)."""

    def in_house(self) -> bool:
        return self._address_in_house(self.base_url)

    def __init__(self, base_url: str, default_model: str, name: str = "ollama", timeout: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.name = name
        self.timeout = timeout

    def sent_reasoning(self, model: Optional[str], reasoning: Reasoning) -> Optional[str]:
        # Ollama riceve solo l'interruttore `think`
        if not reasoning.send_controls:
            return None
        return "on" if reasoning.enabled else "off"

    def _chat(self, messages, *, model=None, max_tokens=4096, reasoning: Reasoning,
              stream_callback=None, json_mode=False, json_schema=None) -> Dict[str, Any]:
        # Niente `tools`: `supports_tools` è falso, l'agent loop usa la selezione strutturata
        url = f"{self.base_url}/api/chat"
        # Convert multimodal OpenAI blocks to Ollama format if necessary
        ollama_messages = []
        for msg in messages:
            c = msg.get("content")
            if isinstance(c, list):
                text_parts = []
                img_parts = []
                for b in c:
                    if b.get("type") == "text":
                        text_parts.append(b.get("text", ""))
                    elif b.get("type") == "image_url":
                        u = b.get("image_url", {}).get("url", "")
                        if "," in u and "base64," in u:
                            img_parts.append(u.split("base64,", 1)[1])
                new_m = dict(msg)
                new_m["content"] = "\n".join(text_parts)
                if img_parts:
                    new_m["images"] = img_parts
                ollama_messages.append(new_m)
            else:
                ollama_messages.append(msg)

        payload = {
            "model": model or self.default_model,
            "messages": ollama_messages,
            "stream": bool(stream_callback),
            "options": {"num_predict": max_tokens, **reasoning.sampling.params()},
        }
        if reasoning.send_controls:
            payload["think"] = reasoning.enabled
        if json_schema:
            payload["format"] = json_schema
        elif json_mode:
            payload["format"] = "json"
        try:
            if stream_callback:
                content_acc, reasoning_acc = "", ""
                first_word: Dict[str, float] = {}
                with httpx.Client(timeout=self.timeout) as client:
                    with client.stream("POST", url, json=payload) as res:
                        if res.status_code != 200:
                            res.read()
                            return self._refused(res.status_code, res.text, _carries_image(messages))
                        for line in res.iter_lines():
                            if not line:
                                continue
                            data = json.loads(line)
                            if data.get("error"):
                                return _failed(*llm_errors.stream_error(data["error"]), error_type=llm_errors.TYPE_STREAM,
                                               partial_content=content_acc.strip(),
                                               reasoning_content=reasoning_acc.strip(), **first_word)
                            msg = data.get("message", {})
                            r_part = msg.get("thinking")
                            if r_part or msg.get("content"):
                                first_word.setdefault("first_word_at", time.monotonic())
                            if r_part:
                                reasoning_acc += r_part
                                stream_callback({"type": "reasoning", "delta": r_part})
                            c_part = msg.get("content")
                            if c_part:
                                content_acc += c_part
                                stream_callback({"type": "content", "delta": c_part})
                            if data.get("done"):
                                break
                return {"content": content_acc.strip(), "reasoning_content": reasoning_acc.strip(), **first_word}
            else:
                with httpx.Client(timeout=self.timeout) as client:
                    res = client.post(url, json=payload)
                if res.status_code == 200:
                    msg = res.json().get("message", {})
                    content = msg.get("content") or ""
                    reasoning = msg.get("thinking") or ""
                    if not reasoning:
                        content, extracted = _extract_think_blocks(content)
                        reasoning = extracted
                    return {"content": content.strip(), "reasoning_content": reasoning.strip()}
                return self._refused(res.status_code, res.text, _carries_image(messages))
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            logger.warning(f"[ollama] connection failed: {_exception_text(e)}")
            return _failed("connessione fallita", llm_errors.OVERLOADED, error_type=llm_errors.TYPE_CONNECTION)
        except httpx.TimeoutException as e:
            logger.warning(f"[ollama] timeout: {type(e).__name__}")
            return _failed("timeout", llm_errors.OVERLOADED, error_type=llm_errors.TYPE_TIMEOUT)
        except Exception as e:
            logger.warning(f"[ollama] call failed: {_exception_text(e)}")
            kind = llm_errors.TYPE_CONNECTION if isinstance(e, httpx.TransportError) else llm_errors.TYPE_OTHER
            return _failed(_exception_text(e), error_type=kind)

    def _refused(self, status: int, body: str, has_image: bool = False) -> Dict[str, Any]:
        """Il risultato fallito di una risposta HTTP non riuscita: del corpo solo le etichette."""
        logger.warning(f"[ollama] status {_status_detail(status, body)}")
        return _failed(f"HTTP {status}{_error_labels(body)}", llm_errors.kind_of(llm_errors.parse_http_error(status, body)),
                       error_type=llm_errors.http_type(status), **({"images_refused": True} if has_image and status in IMAGE_REFUSALS else {}))

    def health(self) -> bool:
        try:
            with httpx.Client(timeout=3.0) as client:
                res = client.get(f"{self.base_url}/api/tags")
            return res.status_code == 200
        except Exception:
            return False

    def list_models(self) -> List[str]:
        try:
            with httpx.Client(timeout=5.0) as client:
                res = client.get(f"{self.base_url}/api/tags")
            if res.status_code == 200:
                data = res.json()
                if isinstance(data, dict) and "models" in data:
                    names = [str(m["name"]) for m in data["models"] if isinstance(m, dict) and "name" in m]
                    if names:
                        return names
        except Exception as e:
            logger.warning(f"[{self.name}] Failed to list models: {e}")
        return [self.default_model] if self.default_model else []

    def _server_model(self) -> str:
        return next(iter(self.list_models()), "")


# --- Registro dei provider ---------------------------------------------------------------------------
#
# Nessun provider "attivo" globale (docs/providers/PROVIDERS_DESIGN.md, 5.8.1): ogni richiesta porta il suo provider.
# Il provider del turno sta in `turn_provider_var`, impostato all'inizio del turno dal lavoratore che lo esegue e
# copiato nei thread che il turno apre (`contextvars.copy_context`); senza, vale il provider predefinito.


class ProviderUnavailableError(LLMUnavailableError):
    """Il provider chiesto non esiste, è disattivato o non si può costruire. Non si ripiega da soli su un altro."""

    def __init__(self, name: str, reason: str):
        # Il messaggio arriva all'utente così com'è (l'avviso di errore della chat): in italiano e con cosa fare
        super().__init__(f"Il provider '{name}' {reason}: scegli un altro modello")
        self.provider_name = name
        self.reason = reason


# Perché un provider non si può usare: completano la frase "Il provider 'x' ..." (ProviderUnavailableError)
MISSING = "non esiste"
DISABLED = "è disattivato"
INCOMPLETE = "non è configurato del tutto"
UNREADABLE = "ha una credenziale illeggibile (inseriscila di nuovo)"
UNAVAILABLE = "non è disponibile"

# Il provider predefinito e quello di ripiego quando le impostazioni non dicono altro
DEFAULT_PROVIDER = "llamacpp"

_PROVIDERS: Dict[str, LLMProvider] = {}
# Livello effettivo di ogni provider conosciuto, anche di quelli che non si possono costruire
_CLEARANCES: Dict[str, Label] = {}
# Perché un provider conosciuto non è nel registro (disattivato, configurazione incompleta, credenziale illeggibile)
_UNAVAILABLE: Dict[str, str] = {}
_SETTINGS: Dict[str, str] = {"default_provider": DEFAULT_PROVIDER, "fallback_provider": DEFAULT_PROVIDER, "busy_provider": ""}
# Le sostituzioni del registro (ricostruzione a caldo) avvengono sotto questo lock; chi ha già in mano un provider
# finisce la sua chiamata con l'oggetto vecchio
_REGISTRY_LOCK = threading.RLock()

turn_provider_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("turn_provider", default=None)


def register_provider(provider: LLMProvider) -> None:
    """Aggiunge o sostituisce un provider. `total` è lo scope del tetto di spesa complessivo (app.llm.costs): nessun
    provider può chiamarsi così, o il suo tetto e quello totale sarebbero la stessa riga."""
    if provider.name == TOTAL_SCOPE:
        raise ValueError(f"'{TOTAL_SCOPE}' è riservato al tetto di spesa complessivo: nome di provider non ammesso.")
    with _REGISTRY_LOCK:
        _PROVIDERS[provider.name] = provider
        _UNAVAILABLE.pop(provider.name, None)
        if provider.clearance is not None:
            _CLEARANCES[provider.name] = provider.clearance


def replace_provider(name: str, provider: Optional[LLMProvider], clearance: Label, unavailable: Optional[str]) -> None:
    """Mette nel registro la nuova versione di un provider (None = non utilizzabile, con il motivo)."""
    _CAPABILITIES.invalidate(name)  # indirizzo o credenziali possono essere cambiati: si rilegge cosa dichiara il server
    with _REGISTRY_LOCK:
        _CLEARANCES[name] = clearance
        if provider is None:
            _PROVIDERS.pop(name, None)
            _UNAVAILABLE[name] = unavailable or UNAVAILABLE
        else:
            provider.clearance = clearance
            register_provider(provider)


def forget_provider(name: str) -> None:
    """Toglie un provider eliminato: le richieste che lo nominano rispondono che non esiste."""
    _CAPABILITIES.invalidate(name, everything=True)
    with _REGISTRY_LOCK:
        _PROVIDERS.pop(name, None)
        _CLEARANCES.pop(name, None)
        _UNAVAILABLE.pop(name, None)


def set_provider_settings(default_provider: str, fallback_provider: str, busy_provider: str = "") -> None:
    with _REGISTRY_LOCK:
        _SETTINGS["default_provider"] = default_provider
        _SETTINGS["fallback_provider"] = fallback_provider
        _SETTINGS["busy_provider"] = busy_provider


def default_provider_name() -> str:
    """Il provider delle richieste che non ne indicano uno e del lavoro in background."""
    return _SETTINGS["default_provider"]


def fallback_provider_name() -> str:
    """Dove vanno le chiamate che il provider scelto non può ricevere (etichetta) o non deve (tetto di spesa)."""
    return _SETTINGS["fallback_provider"]


def busy_provider_name() -> str:
    """Il provider cloud che risponde mentre un gioco occupa la GPU; vuoto = il primo utilizzabile."""
    return _SETTINGS["busy_provider"]


def turn_provider_name() -> str:
    """Il provider del turno in corso, altrimenti quello predefinito."""
    return turn_provider_var.get() or default_provider_name()


@contextmanager
def use_provider(name: Optional[str]) -> Iterator[None]:
    """Esegue il blocco con `name` come provider del turno (None = il predefinito)."""
    token = turn_provider_var.set(name or None)
    try:
        yield
    finally:
        turn_provider_var.reset(token)


def unavailable_reason_of(name: str) -> Optional[str]:
    """None se il provider si può usare, altrimenti il motivo."""
    _ensure_loaded()
    if name in _PROVIDERS:
        return None
    return _UNAVAILABLE.get(name, MISSING)


def require_provider(name: Optional[str]) -> str:
    """Il provider di una richiesta (vuoto = il predefinito), se si può usare; altrimenti ProviderUnavailableError."""
    name = name or default_provider_name()
    reason = unavailable_reason_of(name)
    if reason:
        raise ProviderUnavailableError(name, reason)
    return name


def require_known_provider(name: Optional[str]) -> Optional[str]:
    """Il provider scelto per un salvataggio (vuoto = il predefinito, resta None), se esiste. Uno disattivato o con la
    configurazione incompleta esiste ancora: lo si può salvare, e il lavoro che lo usa fallisce con il suo motivo."""
    if not name:
        return None
    if unavailable_reason_of(name) == MISSING:
        raise ProviderUnavailableError(name, MISSING)
    return name


def get_provider(name: Optional[str] = None) -> LLMProvider:
    """Il provider `name`, altrimenti quello del turno, altrimenti il predefinito. Se non si può usare,
    ProviderUnavailableError: una chiamata non cambia provider da sola (i ripieghi li decide choose_provider)."""
    _ensure_loaded()
    name = name or turn_provider_name()
    provider = _PROVIDERS.get(name)
    if provider is None:
        raise ProviderUnavailableError(name, _UNAVAILABLE.get(name, MISSING))
    return provider


def provider_clearance(name: str) -> Label:
    """Il livello effettivo del provider `name`; un provider sconosciuto vale `public` (5.8.3)."""
    _ensure_loaded()
    provider = _PROVIDERS.get(name)
    if provider is not None and provider.clearance is not None:
        return provider.clearance
    return _CLEARANCES.get(name, Label.PUBLIC)


def default_model_name(provider_name: Optional[str] = None) -> str:
    """Il modello delle richieste che non ne indicano uno, sul provider dato (o su quello del turno)."""
    return get_provider(provider_name).effective_model()


# Scelta del modello che significa "quello caricato sul server quando la richiesta parte"
LOADED_MODEL = "loaded"


def loaded_model() -> Optional[str]:
    """Il modello caricato sul provider del turno, o None se nessuno lo è (o il provider non lo dice). Un modello
    persistente non conta: è caricato per un compito suo, non è quello che sta rispondendo."""
    try:
        details = get_provider().list_models_with_details()
    except Exception as e:
        logger.warning(f"Modello caricato non determinabile: {e}")
        return None
    return next((d["id"] for d in details if d.get("is_loaded") and not d.get("is_persistent")), None)


def resolve_model(model: Optional[str]) -> Optional[str]:
    """Modello da usare per una richiesta: `loaded` diventa il modello caricato, oppure None (il default del provider)
    se nessuno è caricato; un nome o None restano invariati."""
    if model == LOADED_MODEL:
        return loaded_model()
    return model


def registered_provider_names() -> List[str]:
    _ensure_loaded()
    return list(_PROVIDERS)


def _registered(provider_name: str) -> LLMProvider:
    _ensure_loaded()
    if provider_name not in _PROVIDERS:
        raise ValueError(f"Provider '{provider_name}' non registrato")
    return _PROVIDERS[provider_name]


def list_provider_models(provider_name: str) -> List[str]:
    """Elenca i modelli disponibili per un dato provider."""
    return _registered(provider_name).list_models()


def list_provider_models_with_details(provider_name: str) -> List[Dict[str, Any]]:
    """Elenca i modelli con dettagli (is_vision, input_modalities) per un dato provider."""
    return _registered(provider_name).list_models_with_details()


def load_provider_model(provider_name: str, model_name: str) -> Dict[str, Any]:
    """Carica un modello specifico per il dato provider."""
    return _registered(provider_name).load_model(model_name)


_LOADED = False


def mark_loaded() -> None:
    global _LOADED
    _LOADED = True


def _ensure_loaded() -> None:
    """Costruisce i provider alla prima richiesta: dal `.env`, unito alla configurazione della UI (app.llm.provider_config).
    All'avvio lo fa app.startup.init_storage; qui per chi usa il registro senza passare dall'avvio (CLI, valutazioni)."""
    if _LOADED:
        return
    with _REGISTRY_LOCK:
        if not _LOADED:
            from app.llm import provider_config
            provider_config.load_all()
