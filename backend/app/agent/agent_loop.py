"""Loop ReAct dell'agente: Reason -> Act -> Observe fino a una risposta finale o al limite di passi della modalità.

`run_agent_loop` è il punto d'ingresso; lo stato di un turno vive in `AgentLoop` (osservazioni, cache delle
chiamate, anti-loop, ragionamenti accumulati) e ogni fase è un metodo. I testi dei prompt stanno in
`agent_prompts.py`.

Ogni risultato di tool è tenuto due volte: intero per la sintesi finale e accorciato a `observation_limit` (sezione `agent`)
nello storico che i passi di selezione rileggono, così un elenco lungo non fa crescere ogni prompt successivo.

Lo storico arriva al modello in due forme, a seconda del profilo del modello (`interleaved`):
- testo in coda al messaggio utente (`Step N: tool(args) -> risultato`): il pensiero dei passi precedenti si perde;
- messaggi dopo il messaggio utente: per ogni passo l'assistente con il suo pensiero (`reasoning_content`) e il JSON di
  selezione, poi un messaggio `tool` per ogni risultato. Il template conserva il pensiero dei passi del turno e il
  prompt cresce solo in coda (docs/reasoning/INTERLEAVED_THINKING.md).

Un'uscita di dati che la destinazione non può ricevere (memoria privata nel turno, ricerca pubblica) non chiede subito
conferma: prima gli argomenti li riscrive una chiamata che vede solo ciò che la destinazione può ricevere (`_clean_call`,
design della sensibilità 9.4, opzione 3). Se non basta, resta la conferma con gli argomenti originali.

Una richiesta di approvazione sospende il loop: `checkpoint` ne salva lo stato con l'id della richiesta (turn_checkpoints) e
`AgentLoop.restore` + `resume` lo riprendono dal passo dopo, con il tool eseguito o con il rifiuto come risultato del passo.

Il passo normale usa il tool calling nativo (`call_llm_native_fn`): una sola chiamata in streaming con il catalogo come
funzioni (`tools`, `tool_choice` auto). Il ragionamento e il testo arrivano mentre il modello li genera; se chiama dei
tool (anche più d'uno) si eseguono con gli stessi guardrail di sempre e i risultati rientrano come messaggi `tool` con il
`tool_call_id`, dopo il messaggio `assistant` che ha le `tool_calls`; se risponde con il testo, quella è la risposta, già
trasmessa, senza una seconda chiamata. I messaggi nativi stanno in `turn_messages` e quindi nei checkpoint. La selezione
strutturata (`call_llm_structured_fn`, `ToolSelection`) è il ripiego: quando il provider rifiuta `tools` o il modello è
segnato senza tool calling (`tools_unsupported` nel risultato della chiamata nativa), il passo e il resto del turno la
usano, come prima. Resta anche la chiamata che riscrive gli argomenti di un'uscita di dati (`_clean_call`).

Le immagini di un risultato (app.agent.tool_images) entrano nello storico come un messaggio `user` con un segnaposto, dopo
tutti i risultati del passo; alle funzioni LLM arrivano in `tool_images=...`, solo quando il turno ne ha.

Funzioni LLM attese dal chiamante:
- `call_llm_fn(prompt, system_prompt=..., thinking=..., reasoning_phase=..., tag=..., role=...)` -> {"content", "reasoning_content"}
- `call_llm_native_fn(prompt, system_prompt, tools, history=..., thinking=..., reasoning_phase=..., tag=..., role=...)` ->
  {"content", "reasoning_content", "tool_calls": [{"id", "name", "arguments": stringa JSON}]} oppure `tools_unsupported`
- `call_llm_structured_fn(prompt=..., system_prompt=..., schema_cls=..., ..., thinking=..., images=..., history=..., tag=..., role=...)` -> ToolSelection

Il livello di ragionamento (`thinking`) è quello della fase nella `ThinkingPolicy` della modalità: `select` per la
scelta dei tool, `answer` per risposte e sintesi.
"""
import json
import logging
import re
import uuid
from typing import Any, Callable, Collection, Dict, List, Optional, Tuple

from app.agent import agent_prompts as prompts
from app.agent import tool_groups as groups
from app.agent import tool_guides, turn_checkpoints
from app.agent.limits_config import agent_limits
from app.agent.llm_calls import LLMCallFailed
from app.agent.mode_policy import get_mode_policy
from app.agent.step_events import (
    emit_approval,
    emit_content_reset,
    emit_progress,
    emit_step,
    progress_note,
    step_summary,
)
from app.agent.stream_session import current_session_var, turn_stopped
from app.agent.tool_catalog import format_catalog_for_prompt, native_tool_definitions
from app.agent.tool_images import TurnImages
from app.agent.tool_schemas import CleanArguments, ToolSelection, validate_tool_args
from app.agent.turn_reasoning import TurnReasoning, above, large_results
from app.core.text_utils import clean_synthesis_content
from app.llm import llm_errors, roles
from app.llm.providers import GPU_MEMORY_REASON, LLMUnavailableError
from app.mcp import images as mcp_images
from app.memory import chat_modes
from app.registry.manager import get_registry_manager
from app.registry.search_security import GUARD_CLOSE, GUARD_OPEN, escape_guard_delimiters, wrap_untrusted_web_evidence
from app.security import approvals, auto_review, detectors, flows, policy
from app.security.approval_question import question
from app.security.flows import Tag
from app.security.provenance import AUTOMATION_INPUT_ORIGIN, PREFETCH_ORIGIN, Provenance, guarded_spans
from app.ui import blocks, choices, surfaces
from app.users import roles as user_roles

logger = logging.getLogger("agent_loop")

# Query web con similarità di Jaccard almeno pari a questa soglia contano come la stessa ricerca
SEARCH_SIMILARITY_THRESHOLD = 0.80
SESSION_PAUSE_TIMEOUT_SECONDS = 300
SELECTION_MAX_TOKENS = 4096
EMPTY_ANSWER = "Il modello non ha scritto una risposta. Riprova."
# Il ragionamento di un passo nativo è quello vero del modello: nella traccia e nella richiesta di approvazione ne resta l'inizio
TRACE_REASONING_MAX = 2000
# Quando la risposta si richiederà comunque a un livello più alto, il testo del passo si interrompe dopo questi caratteri.
# Non prima: il modello può scrivere una nota e poi chiamare un tool (le note viste arrivano a 255 caratteri)
DRAFT_LIMIT = 600


def _normalize_call_signature(tool_name: str, arguments: Dict[str, Any]) -> str:
    if tool_name == "web_search":
        q = str(arguments.get("query", "")).lower().strip().strip('"\'')
        q = " ".join(q.split())
        return f"web_search:{q}"
    return f"{tool_name}:{json.dumps(arguments, sort_keys=True)}"


def _query_jaccard_similarity(q1: str, q2: str) -> float:
    tokens1 = set(re.findall(r"\w+", q1.lower()))
    tokens2 = set(re.findall(r"\w+", q2.lower()))
    if not tokens1 or not tokens2:
        return 0.0
    return len(tokens1 & tokens2) / len(tokens1 | tokens2)


def _serialize(res: Any) -> str:
    """Risultato compatto per il prompt.

    I tool MCP che restituiscono un array arrivano come {"content": "<JSON indentato>"}: serializzato di nuovo
    diventerebbe una stringa piena di escape, quasi il doppio dei token e difficile da leggere per i modelli piccoli.
    """
    if isinstance(res, dict) and list(res) == ["content"] and isinstance(res["content"], str):
        try:
            res = json.loads(res["content"])
        except ValueError:
            return res["content"]
    return json.dumps(res, ensure_ascii=False) if isinstance(res, (dict, list)) else str(res)


def _guarded(tool_name: str, text: str) -> str:
    """Il risultato della ricerca web va racchiuso tra delimitatori di contenuto non fidato."""
    if tool_name == "web_search":
        return f"{GUARD_OPEN}\n{escape_guard_delimiters(text)}\n{GUARD_CLOSE}"
    return text


def _fit(texts: List[str], limit: int) -> List[str]:
    """I risultati del turno entro `limit` caratteri in tutto: i corti restano interi e i lunghi si dividono il posto che
    avanza. Tagliare in coda al testo unito farebbe sparire tutto ciò che viene dopo un risultato enorme."""
    share, left = limit, limit
    for n, size in enumerate(sorted(map(len, texts))):
        share = left // (len(texts) - n)
        if size > share:
            break
        left -= size
    else:
        return list(texts)
    return [text if len(text) <= share else _cut(text, share) for text in texts]


def _cut(text: str, limit: int) -> str:
    """L'inizio di un risultato, che dice di essere tagliato; il delimitatore di contenuto non fidato resta chiuso."""
    closing = f"\n{GUARD_CLOSE}" if text.endswith(GUARD_CLOSE) else ""
    return f"{text[:limit]}{closing}\n... [result truncated to {limit} of {len(text)} characters]"


# Il tag di linguaggio è una parola seguita da un a capo (o `json`): in ```docker_ps``` la parola è il contenuto
_CODE_BLOCK = re.compile(r"```(?:json\b|[\w-]+\n)?\s*(.*?)\s*(?:```|$)", re.S)
_CALL_KEYS = {"tool", "tool_name", "function", "arguments", "parameters"}
_CALL_LIKE = re.compile(r"^[A-Za-z_][\w.-]*(\(.*\))?$", re.S)


# Tool di sola lettura che possono chiedere un'approvazione a runtime (host non ammesso): mai in parallelo
SEQUENTIAL_ONLY_TOOLS = frozenset({"http_get", "inspect_image"})


def _pending_or_blocked(res: Any) -> bool:
    # "blocked": host rifiutato dal controllo di rete; può cambiare se l'utente lo aggiunge alla lista durante il turno
    return isinstance(res, dict) and bool(res.get("approval_required") or res.get("blocked_by_guardrail") or res.get("blocked"))


def _step_ok(res: Any) -> bool:
    """Il passo ha fatto ciò che doveva: nessun errore, nessun blocco (l'evento `step` di fine)."""
    return not (isinstance(res, dict) and (res.get("error") or _pending_or_blocked(res)))


def is_pseudo_tool_call(text: Optional[str]) -> bool:
    """Una risposta che non è una risposta ma le chiamate che il modello voleva fare (ISS-28): solo codice, che è un
    JSON con chiavi da chiamata (`tool`, `arguments`…) o un nome in stile funzione (`docker_ps`, `list_x(...)`).
    Una risposta in prosa con comandi o un blocco di comandi shell resta una risposta."""
    text = (text or "").strip()
    blocks = _CODE_BLOCK.findall(text)
    if blocks and _CODE_BLOCK.sub("", text).strip():
        return False
    body = "\n".join(blocks).strip() if blocks else text
    try:
        parsed = json.loads(body)
    except ValueError:
        # JSON di chiamate troncato dal limite di token, o un nome di funzione da solo in un blocco
        if body[:1] in "[{" and re.search(r'"(tool|tool_name|function)"\s*:', body):
            return True
        return bool(blocks) and "\n" not in body and bool(_CALL_LIKE.match(body))
    items = parsed if isinstance(parsed, list) else [parsed]
    return bool(items) and all(isinstance(i, dict) and _CALL_KEYS & set(i) for i in items)


def _content(res: Any) -> Tuple[str, str]:
    """(content, reasoning_content) di una risposta LLM."""
    if isinstance(res, dict):
        return res.get("content", "") or "", res.get("reasoning_content", "") or ""
    return (res or ""), ""


def user_message_for_llm_error(reason: str, kind: Optional[str] = None, partial: str = "") -> str:
    """Frase in chat quando il modello non completa la richiesta. `partial`: il testo già mostrato prima dell'errore,
    che resta sopra la frase.

    La memoria della GPU è un caso a parte: il modello non è troppo pesante per il testo,
    è il grafo dell'immagine che non entra, e llama-swap chiude il processo. Poi il tipo di errore: un modello non
    abilitato sull'account o un parametro rifiutato non si risolvono riprovando né con un modello più leggero.
    """
    if reason == GPU_MEMORY_REASON:
        return "L'immagine non è entrata nella memoria della GPU e il modello è stato chiuso."
    message = llm_errors.user_message(kind, reason)
    shown = clean_synthesis_content(partial) or partial.strip()
    return f"{shown}\n\n{message}" if shown else message


def _llm_error(res: Any) -> Optional[str]:
    if isinstance(res, dict) and res.get("error"):
        return str(res["error"])
    return None


def _llm_error_kind(res: Any) -> Optional[str]:
    return res.get("error_kind") if isinstance(res, dict) else None


def _shown_text(res: Any) -> str:
    """Il testo che l'utente ha visto di una risposta fallita a metà."""
    return str(res.get("partial_content") or "") if isinstance(res, dict) else ""


# Ciò che il loop ha accumulato: si salva quando si sospende e si ripristina quando riprende
_PROGRESS_FIELDS = ("now", "prefetch_block", "execution_trace", "observations", "history", "turn_messages",
                    "reasonings", "call_cache", "call_counts", "search_queries", "pseudo_call_retried", "empty_answer_retried",
                    "clean_context", "untrusted_texts", "native", "tools_chosen", "sent_tool_names", "review_turn", "select_raised")

# La chiamata che riscrive gli argomenti di un'uscita: un oggetto JSON piccolo, senza ragionamento
CLEAN_MAX_TOKENS = 1024
# Origini mostrate nella richiesta di conferma quando un comando porta testo letto da fuori, e quanti messaggi
# dell'utente contano come "scritto da lui"
MEMORY_ORIGIN = "fatto ricordato da contenuto esterno"
# Una nota dell'utente per il task che il loop sta eseguendo (T2_CONTRACT, punto 1): entra prima del passo successivo
NOTE_FOR_LOOP = "Nota dell'utente arrivata durante il lavoro: {text}"
FORWARDED_ORIGIN = "messaggio inoltrato"
USER_MESSAGES_TRUSTED = 50


class AgentLoop:
    def __init__(
        self,
        task: str,
        mode: str,
        memory_context: Optional[str],
        call_llm_fn: Optional[Callable[..., Any]],
        call_llm_structured_fn: Optional[Callable[..., Any]],
        thread_id: Optional[str],
        web_prefetch_data: Optional[Dict[str, Any]],
        images: Optional[List[str]],
        security_mode: str,
        interleaved: bool = False,
        *,
        allowed_tools: Optional[Collection[str]] = None,
        allowed_registries: Optional[List[str]] = None,
        max_tool_calls: Optional[int] = None,
        audit: Optional[Dict[str, str]] = None,
        meta: Optional[Dict[str, Any]] = None,
        checkpoint_kind: str = "loop",
        tag: Optional[Any] = None,
        request_tag: Optional[Any] = None,
        recent_turns: Optional[str] = None,
        recent_tag: Optional[Any] = None,
        call_llm_native_fn: Optional[Callable[..., Any]] = None,
        tool_groups: Optional[List[str]] = None,
        recent_tools: Collection[str] = (),
    ):
        """`call_llm_native_fn`: il passo con il tool calling nativo; senza, o se il provider lo rifiuta, il passo è la
        selezione strutturata (`call_llm_structured_fn`).
        `tool_groups`: i gruppi di tool che il router ha giudicato utili (app.agent.tool_groups); None = nessuna decisione,
        il passo nativo invia tutti i tool. `recent_tools`: i tool usati nei passi recenti del thread, sempre inviati.
        `allowed_tools`, `allowed_registries` e `max_tool_calls` restringono il catalogo e i passi della modalità (step
        delle automazioni). `audit` finisce nelle chiamate ai tool; `meta` serve a chi riprende il loop dopo un'approvazione.
        `tag`: sensibilità di ciò che il turno ha già in contesto (richiesta, memoria, prefetch); sale con ogni risultato
        letto e accompagna ogni chiamata a un modello e a un tool (app.security.flows).
        `request_tag` (la sola richiesta), `recent_turns` e `recent_tag` (gli ultimi messaggi che vede il router): ciò che
        può leggere la chiamata che riscrive un'uscita senza i dati riservati del turno. Senza `request_tag` (automazioni,
        valutazioni vecchie) un'uscita negata chiede subito conferma."""
        self.task = task
        self.mode = mode
        self.memory_context = memory_context
        self.call_llm_fn = call_llm_fn
        self.call_llm_structured_fn = call_llm_structured_fn
        self.thread_id = thread_id
        self.images = images
        self.security_mode = security_mode
        self.interleaved = interleaved
        self.call_llm_native_fn = call_llm_native_fn
        # Falso dal momento in cui il provider rifiuta `tools`: il resto del turno usa la selezione strutturata
        self.native = call_llm_native_fn is not None
        # La risposta che il modello stava scrivendo quando l'utente ha fermato il turno
        self.partial_answer = ""
        # Il tool_call_id della chiamata in corso: i suoi risultati e le sue note entrano come messaggi `tool` con questo id
        self._call_id: Optional[str] = None
        self.now = prompts.current_time()
        # Letti una volta per loop (anche quello ripreso dopo un'approvazione)
        self.limits = agent_limits()

        self.policy = get_mode_policy(mode)
        # Gli ingressi del livello di ragionamento (scelta dell'utente, difficoltà del router) vengono dal turno; la
        # modalità è quella del loop (uno step di automazione non ha turno: auto e difficoltà non decisa)
        self.reasoning = TurnReasoning.from_dict({**((meta or {}).get("reasoning") or {}), "mode": mode})
        # Un passo del turno è fallito: la scelta dei tool ragiona un livello in più fino alla fine del turno (una sola
        # volta: il livello è all'inizio del prompt e cambiarlo costa la rielaborazione di tutto il prompt)
        self.select_raised = False
        self.manager = get_registry_manager()
        self.allowed_registries = allowed_registries if allowed_registries is not None else self.policy.allowed_registries
        self.allowed_tools = set(allowed_tools) if allowed_tools is not None else None
        self.max_tool_calls = self.policy.max_tool_calls if max_tool_calls is None else min(max_tool_calls, self.policy.max_tool_calls)
        self.audit = audit or {}
        self.meta = meta or {}
        self.checkpoint_kind = checkpoint_kind
        # Senza quelli che questa conversazione non ha (chat pulita o isolata): l'esecuzione li rifiuterebbe
        self.available_tools = chat_modes.offered_tools(
            [t for t in self.manager.get_tools_for_mode(self.allowed_registries) if self._tool_allowed(t["name"])], self.thread_id)
        self.tag: Tag = flows.join(tag) if tag else flows.PUBLIC_TAG
        self.request_tag: Optional[Tag] = flows.join(request_tag) if request_tag else None
        self.recent_turns = recent_turns
        self.recent_tag: Optional[Tag] = flows.join(recent_tag) if recent_tag else None
        # Testi che la chiamata pulita può leggere, ognuno con il tag di ciò da cui viene (argomenti e risultato)
        self.clean_context: List[Dict[str, Any]] = []
        self._mcp_flows = flows.mcp_flow_settings()
        self._person_names: Optional[List[str]] = None
        self._persons_unknown = False  # persone della memoria non lette: nessun risultato diventa verificabile
        self._user_texts: Optional[List[str]] = None
        self._forwarded_texts: List[str] = []
        self._chosen_texts: List[str] = []
        # Ciò che il turno ha letto da contenuto scritto da altri, come coppie [origine, testo]: serve a riconoscere
        # un comando già autorizzato che porta testo venuto da lì (app.security.provenance). I fatti ricordati da
        # contenuto esterno arrivano già tra i delimitatori dentro la memoria richiamata
        self.untrusted_texts: List[List[str]] = [
            [MEMORY_ORIGIN, span] for span in guarded_spans(memory_context or "", GUARD_OPEN, GUARD_CLOSE)]
        self.prefetch_block = ""
        if web_prefetch_data and web_prefetch_data.get("summary_text"):
            self.untrusted_texts.append([PREFETCH_ORIGIN, str(web_prefetch_data.get("summary_text", ""))])
            self.tag = flows.join(self.tag, flows.tag_of(flows.Label.PUBLIC, "web_prefetch", untrusted=True))
            self.prefetch_block = wrap_untrusted_web_evidence(
                query=web_prefetch_data.get("query", task),
                formatted_content=web_prefetch_data.get("summary_text", ""),
                sources=web_prefetch_data.get("sources", []),
            )
            # Il prefetch parte solo con una query pubblica: i suoi risultati sono pubblici e non attendibili
            self.clean_context.append({"text": self.prefetch_block,
                                       "tag": flows.tag_of(flows.Label.PUBLIC, "web_prefetch", untrusted=True).to_dict()})

        self.execution_trace: List[Dict[str, Any]] = []
        # Risultati interi per la sintesi e la loro versione accorciata per i passi di selezione
        self.observations: List[str] = []
        self.history: List[str] = []
        # Nel loop interleaved (o nativo) lo stesso storico come messaggi, con il pensiero di ogni passo
        self.turn_messages: List[Dict[str, Any]] = []
        self.tool_images = TurnImages()
        self.reasonings: List[Tuple[str, str]] = []
        # Risultati dei tool read-only già eseguiti nel turno, conteggio delle chiamate per l'anti-loop
        self.call_cache: Dict[str, Any] = {}
        self.call_counts: Dict[str, int] = {}
        self.search_queries: List[str] = []
        self.pseudo_call_retried = False
        self.empty_answer_retried = False
        self.pending: Optional[Dict[str, Any]] = None
        # I tool del passo nativo (W14): scelti una volta al primo passo (`tools_chosen`), poi invariati finché il turno
        # non li amplia. `sent_tool_names`: i nomi inviati, None = tutti. Si salvano nel checkpoint
        self.tool_groups = tool_groups
        self.recent_tools = list(recent_tools)
        self.tools_chosen = False
        self.sent_tool_names: Optional[List[str]] = None
        self._tool_defs: Optional[List[Dict[str, Any]]] = None
        self._context_measured = False
        # La chiave del budget del revisore della modalità auto per questo turno: resta la stessa dopo una ripresa
        self.review_turn = uuid.uuid4().hex

    def _review_context(self) -> auto_review.ReviewContext:
        """Ciò che il revisore della modalità auto sa del turno (docs/security/AUTO_MODE_DESIGN.md, 4). La richiesta è
        quella dell'utente; per un'automazione la sua definizione (`meta["review_request"]`), mai il prompt con i dati
        letti dagli step, e nessuna conversazione da cui leggere messaggi. Il budget della run è il task o la run."""
        automation = bool(self.audit.get("automation_id"))
        request = self.meta.get("review_request") or ("" if automation else self.task)
        choice = self.meta.get("request_choice")
        return auto_review.ReviewContext(
            turn_id=self.review_turn, run_id=self.audit.get("run_id") or self.meta.get("task_id"), request=request,
            conversation_id=None if automation else (self.meta.get("context_thread_id") or self.thread_id),
            provider=self.meta.get("provider"), model=self.meta.get("model"), request_tag=self.request_tag,
            request_kind="automation" if automation else "user",
            # Una definizione conta come dell'utente solo se lo dice chi ha avviato lo step (`review_source`); un
            # messaggio inoltrato da un canale l'ha scritto qualcun altro, e così il testo di un pulsante nato da contenuto
            # non attendibile
            request_trusted=(self.meta.get("review_source") == "user" if automation
                             else not flows.is_forwarded(self.request_tag) and not (choice or {}).get("untrusted")),
            request_chosen=bool(choice) and not automation)

    def _tool_allowed(self, tool_name: str) -> bool:
        if tool_name == surfaces.SHOW_UI and self.audit.get("automation_id"):
            return False  # uno step di automazione non ha uno schermo
        return self.allowed_tools is None or tool_name in self.allowed_tools

    # --- sospensione e ripresa ------------------------------------------------

    def checkpoint(self, pending: Dict[str, Any]) -> Dict[str, Any]:
        """Stato del loop sospeso sulla chiamata `pending`, serializzabile in JSON."""
        return {
            "pending": pending,
            "constructor": {
                "task": self.task, "mode": self.mode, "memory_context": self.memory_context, "thread_id": self.thread_id,
                "images": self.images, "security_mode": self.security_mode, "interleaved": self.interleaved,
                "allowed_tools": sorted(self.allowed_tools) if self.allowed_tools is not None else None,
                "allowed_registries": self.allowed_registries, "max_tool_calls": self.max_tool_calls,
                "audit": self.audit, "meta": self.meta, "checkpoint_kind": self.checkpoint_kind,
                # Il tag di questo momento, già alzato dai risultati letti: il loop ripreso parte da qui
                "tag": self.tag.to_dict(),
                "request_tag": self.request_tag.to_dict() if self.request_tag else None,
                "recent_turns": self.recent_turns,
                "recent_tag": self.recent_tag.to_dict() if self.recent_tag else None,
            },
            "progress": {name: getattr(self, name) for name in _PROGRESS_FIELDS},
            "tool_images": self.tool_images.to_state(),
        }

    @classmethod
    def restore(cls, state: Dict[str, Any], call_llm_fn: Optional[Callable[..., Any]],
                call_llm_structured_fn: Optional[Callable[..., Any]],
                call_llm_native_fn: Optional[Callable[..., Any]] = None) -> "AgentLoop":
        args = dict(state["constructor"])
        positional = [args.pop(name) for name in ("task", "mode", "memory_context")]
        loop = cls(*positional, call_llm_fn, call_llm_structured_fn, args.pop("thread_id"), None, args.pop("images"),
                   args.pop("security_mode"), args.pop("interleaved"), call_llm_native_fn=call_llm_native_fn, **args)
        for name, value in state["progress"].items():
            setattr(loop, name, value)
        # I messaggi salvati sono nativi solo se il turno lo era e chi riprende ha la chiamata nativa: altrimenti il loop
        # riparte dallo storico in testo (un checkpoint di prima dei messaggi nativi non ha il campo)
        was_native = bool(state["progress"].get("native"))
        if was_native and call_llm_native_fn is None:
            loop._leave_native()
        elif not was_native:
            loop.native = False
        loop.reasonings = [tuple(r) for r in loop.reasonings]
        # Le immagini non sono nello stato: chi le vuole riguardare può rifare la chiamata, che non conta come ripetuta
        loop.tool_images = TurnImages.from_state(state.get("tool_images"))
        for group in loop.tool_images.groups:
            loop.call_counts.pop(group.signature, None)
            loop.call_cache.pop(group.signature, None)
        loop.pending = state["pending"]
        return loop

    def resume(self, request_id: str, approved: bool) -> Dict[str, Any]:
        """Riprende dopo la decisione sulla richiesta: il tool approvato è il risultato del passo in attesa, un rifiuto
        lo è altrettanto; poi il loop continua dal passo successivo."""
        step_id, tool_name = self.pending["step_id"], self.pending["tool_name"]
        arguments, reasoning = self.pending["arguments"], self.pending["reasoning"]
        call_id = self.pending.get("call_id")
        # Una chiamata riscritta senza i dati riservati riparte con il tag con cui è stata scritta
        call_tag = flows.join(self.pending["call_tag"]) if self.pending.get("call_tag") else self.tag
        original = self.pending.get("original")
        if self.execution_trace and self.execution_trace[-1].get("approval_required"):
            self.execution_trace.pop()

        summary = step_summary(tool_name, arguments, tag=call_tag)
        # Il risultato (o il rifiuto) è la risposta alla chiamata nativa rimasta senza messaggio `tool`
        self._call_id = call_id
        try:
            if approved:
                res = self._execute_approved(step_id, request_id, tool_name, arguments, call_tag, clean=original is not None)
                auto_approved = auto_review.take_auto_approved()
                if isinstance(res, dict) and res.get("approval_required"):
                    return self._approval_result(step_id, tool_name, arguments, res, reasoning, call_tag, original, call_id)
                self._record(step_id, tool_name, arguments, res, reasoning, False, call_tag, original, auto_approved)
                emit_step("end", step_id, tool_name, summary, ok=_step_ok(res), arguments=arguments, result=res,
                          tag=call_tag, result_tag=self._result_tag(tool_name, arguments, res), images=self._images_of_last())
                self._place_images(step_id)
            else:
                emit_step("end", step_id, tool_name, summary, ok=False, arguments=arguments, tag=call_tag)
                logger.info(f"Step {step_id}: l'utente ha rifiutato '{tool_name}'")
                self.execution_trace.append({"step_id": step_id, "tool_name": tool_name, "args": arguments, "reasoning": reasoning,
                                             "result": {"denied": True}, "error": "Rifiutato dall'utente"})
                self._note(f"Step {step_id}: the user DENIED the call to '{tool_name}' with arguments {arguments}: it was not executed. "
                           "Do not try it again. Continue without it if you can, otherwise tell the user what is done and what is missing.")
            self.execution_trace[-1]["user_decision"] = approvals.user_decision(request_id, approved)
        finally:
            self._call_id = None
        return self._react_guarded(step_id + 1)

    def _execute_approved(self, step_id: int, request_id: str, tool_name: str, arguments: Dict[str, Any], call_tag: Tag,
                          clean: bool = False) -> Any:
        request = approvals.approved_request_for(request_id, tool_name, arguments, self.thread_id, self.mode)
        try:
            with mcp_images.looked_at_by(self.meta.get("model")):
                return self.manager.execute_tool(tool_name, arguments, self.allowed_registries, thread_id=self.thread_id, mode=self.mode,
                                                 security_mode=self.security_mode, task=self.task, approved_request=request,
                                                 tag=call_tag, clean=clean, provenance=self._provenance(),
                                                 review=self._review_context(), **self.audit)
        except Exception as e:
            logger.error(f"Step {step_id}: eccezione esecuzione tool approvato '{tool_name}': {e}")
            return {"error": f"Eccezione durante l'esecuzione: {str(e)}"}

    # --- risultato ------------------------------------------------------------

    def _reasoning_content(self) -> Optional[str]:
        if not self.reasonings:
            return None
        return "\n\n---\n\n".join(
            f"#### {'🔍' if 'Analisi' in title else '💡'} {title}\n\n{body}" for title, body in self.reasonings
        )

    def _result(self, final_response: str) -> Dict[str, Any]:
        return {"final_response": final_response, "execution_trace": self.execution_trace,
                "reasoning_content": self._reasoning_content(), "tag": self.tag.to_dict()}

    def _observation_text(self) -> str:
        return "\n".join(_fit(self.observations, self.limits.truncation_limit))

    def _remember(self, entry: str, native_entry: Optional[str] = None):
        """Una voce dello storico dei passi: riga di testo e risultato di tool. `native_entry`: il testo del messaggio
        nel loop nativo, se non è la riga accorciata dello storico."""
        self.history.append(entry)
        if self.native:
            self._native_message(entry if native_entry is None else native_entry)
        elif self.interleaved:
            self.turn_messages.append({"role": "tool", "content": entry})

    def _native_message(self, text: str):
        """Il risultato della chiamata nativa in corso come messaggio `tool` con il suo id; una nota che non risponde a
        nessuna chiamata (testo scartato, nota dell'utente) è un messaggio dell'utente."""
        if self._call_id:
            self.turn_messages.append({"role": "tool", "tool_call_id": self._call_id, "content": text})
        else:
            self.turn_messages.append({"role": "user", "content": text})

    # --- immagini dei tool (app.agent.tool_images) ---------------------------------

    def _place_images(self, step_id: int) -> None:
        """I segnaposto delle immagini del passo nello storico a messaggi: dopo tutti i risultati, perché tra le chiamate
        dell'assistente e i loro messaggi `tool` non può starci altro."""
        if self.native or self.interleaved:
            self.turn_messages += self.tool_images.placeholders(step_id)

    def _images_of_last(self) -> Optional[int]:
        return self.execution_trace[-1].get(mcp_images.TRACE_KEY)

    def _llm_images(self) -> Dict[str, Any]:
        """L'argomento in più delle chiamate al modello, solo se il turno ha immagini."""
        return {"tool_images": self.tool_images} if self.tool_images else {}

    def _note(self, text: str):
        """Annotazione senza risultato di tool (validazione fallita, loop interrotto): uguale nei due storici."""
        self.observations.append(text)
        self._remember(text)

    def _flow_allowed(self, tool_name: str, arguments: Dict[str, Any]) -> bool:
        """I dati del turno possono andare alla destinazione del tool senza chiedere (chiamate in parallelo)."""
        dest = flows.destination_for_tool(tool_name, arguments, self._mcp_flows)
        return dest is None or flows.can_flow(self.tag, dest).allowed

    def _persons(self) -> List[str]:
        if self._person_names is None:
            if user_roles.current() is not None:
                # I nomi vengono dalla memoria dell'amministratore: per un ospite la maschera di un nome li rivelerebbe
                return []
            try:
                from app.memory import facts
                self._person_names = [e["name"] for e in facts.list_entities(entity_type="person") if e.get("name")]
            except Exception as e:
                logger.warning(f"Nomi delle persone per i rilevatori non disponibili: {e}")
                self._person_names = []
                self._persons_unknown = True
        return self._person_names

    def _provenance(self) -> Provenance:
        """Ciò che il turno ha letto da fuori e ciò che ha scritto l'utente (la richiesta e i suoi messaggi nella
        conversazione): una parola scritta dall'utente non conta come venuta da fuori.

        Le parole di un'immagine non si possono confrontare: dopo immagini non attendibili ogni parola che non ha scritto
        l'utente conta come venuta da lì.

        Non sono dell'utente (revisione di W15, S1 e S2): i messaggi inoltrati da un canale (della conversazione o la
        richiesta stessa) e, in uno step di automazione, il prompt dello step, che porta i dati degli step precedenti e
        del trigger; lì conta come scritta dall'utente solo la definizione (`meta["review_request"]`). Non lo è nemmeno il
        testo di un pulsante scelto (app.ui.choices): se è nato da contenuto non attendibile, resta da fuori."""
        untrusted = [(origin, text) for origin, text in self.untrusted_texts]
        images = tuple(self.tool_images.sources)
        if self.audit.get("automation_id"):
            untrusted.append((AUTOMATION_INPUT_ORIGIN, self.task))
            return Provenance(tuple(untrusted), (self.meta.get("review_request") or "",), images)
        if self._user_texts is None:
            self._user_texts, self._forwarded_texts, self._chosen_texts = [], [], []
            # La conversazione dell'utente: quella di partenza per un task, che gira con una chiave sua
            conversation = self.meta.get("context_thread_id") or self.thread_id
            if conversation:
                try:
                    from app.memory import incognito_store, thread_store
                    read = incognito_store.history if chat_modes.incognito_turn() else thread_store.get_history
                    users = [m for m in read(conversation)
                             if m.get("role") == "user"][-USER_MESSAGES_TRUSTED:]
                    self._user_texts = [m["content"] for m in users if not m.get("untrusted") and not m.get("chosen")]
                    self._forwarded_texts = [m["content"] for m in users if m.get("untrusted") and not m.get("chosen")]
                    self._chosen_texts = [m["content"] for m in users if m.get("untrusted") and m.get("chosen")]
                except Exception as e:
                    logger.warning(f"Messaggi dell'utente non letti per la provenienza degli argomenti: {e}")
        untrusted += [(FORWARDED_ORIGIN, text) for text in self._forwarded_texts]
        untrusted += [(choices.ORIGIN, text) for text in self._chosen_texts]
        choice = self.meta.get("request_choice")
        if choice:
            if choice.get("untrusted"):
                untrusted.append((choices.ORIGIN, self.task))
            return Provenance(tuple(untrusted), tuple(self._user_texts), images)
        if flows.is_forwarded(self.request_tag):
            untrusted.append((FORWARDED_ORIGIN, self.task))
            return Provenance(tuple(untrusted), tuple(self._user_texts), images)
        return Provenance(tuple(untrusted), (self.task, *self._user_texts), images)

    def _observe(self, header: str, tool_name: str, res: Any, arguments: Optional[Dict[str, Any]], call_tag: Tag,
                 step_id: int = 0) -> str:
        """Il risultato entra nel contesto del turno, e ne esce il testo. Le sue immagini passano in `tool_images`, con
        l'etichetta del risultato.

        `call_tag`: il tag con cui sono stati scritti gli argomenti. Il risultato entra nel contesto della chiamata
        pulita con l'unione dei due: quello di una chiamata scritta da dati privati resta fuori anche se è pubblico,
        perché può ripetere la query."""
        # Prima di entrare nel contesto: via i segreti; poi l'etichetta del turno sale con quella del risultato
        if self.untrusted_texts or self.tag.untrusted or flows.is_forwarded(self.request_tag):
            blocks.mark_untrusted(res)  # un blocco di `show_ui` scritto dopo aver letto contenuto da fuori
        full, _ = detectors.redact_secrets(_serialize(blocks.for_model(res)))
        photos = mcp_images.take(res)
        if not _pending_or_blocked(res):
            intrinsic = flows.result_tag(tool_name, arguments, res, self._mcp_flows)
            found = detectors.tag_for(full, f"risultato:{tool_name}", self._persons(), detectors.RESULT_KINDS)
            if (found.label == flows.Label.PUBLIC and not self._persons_unknown
                    and not (photos.data or photos.skipped)  # il testo non dice tutto ciò che il risultato mostra
                    and not detectors.scan(full, self._persons())
                    and flows.verifiable_result(tool_name, res, self._mcp_flows)):
                # Un risultato attendibile in cui nessun rilevatore (anche telefoni, carte, indirizzi della rete locale)
                # trova nulla conta con il suo testo nella verifica delle uscite (design 9.9): un'uscita fermata solo da
                # lui la decide il modello locale. Un risultato non attendibile resta per intero (`recalled_memory` lo
                # rifiuta): il suo testo andrebbe al modello della verifica
                intrinsic = flows.recalled_memory(intrinsic, "risultato", full)
            result = flows.join(intrinsic, found)
            self.tag = flows.join(self.tag, result)
            if result.untrusted:
                self.untrusted_texts.append([tool_name, full])
            if photos.data or photos.skipped:
                self.tool_images.add(step_id, tool_name, arguments, _normalize_call_signature(tool_name, arguments or {}),
                                     photos.data, photos.skipped, result)
                full = full or "(no text, only images)"
            short_clean = full if len(full) <= self.limits.observation_limit else full[:self.limits.observation_limit] + "\n..."
            self.clean_context.append({"text": f"{header} -> {_guarded(tool_name, short_clean)}",
                                       "tag": flows.join(call_tag, result).to_dict()})
        self.observations.append(f"{header} -> {_guarded(tool_name, full)}")
        limit = self.limits.observation_limit
        short = full
        if len(full) > limit:
            short = (f"{full[:limit]}\n... [result truncated to {limit} of {len(full)} characters. The final answer is written "
                     "separately from the full result: do not call the tool again to read the rest, and if no other tool is "
                     "needed set tool_needed=false]")
        self._remember(f"{header} -> {_guarded(tool_name, short)}", self._native_result(header, tool_name, full))
        return full

    def _native_result(self, header: str, tool_name: str, full: str) -> Optional[str]:
        """Il risultato come messaggio `tool` del loop nativo. Chi lo legge scrive anche la risposta: non c'è una sintesi
        a parte sui risultati interi, quindi vale il tetto della sintesi (`truncation_limit` per tutti i risultati del
        turno, ma almeno `observation_limit` per ognuno)."""
        if not self.native:
            return None
        used = sum(len(m.get("content") or "") for m in self.turn_messages if m.get("role") == "tool")
        limit = max(self.limits.observation_limit, self.limits.truncation_limit - used)
        text = full if len(full) <= limit else f"{full[:limit]}\n... [result truncated to {limit} of {len(full)} characters]"
        return f"{header} -> {_guarded(tool_name, text)}"

    # --- livelli di ragionamento (app.agent.turn_reasoning) -----------------------

    def _answer_level(self):
        """La risposta o la sintesi: un livello in più quando i tool hanno restituito molto."""
        return self.reasoning.answer(large=large_results(len(self.observations), sum(len(o) for o in self.observations)))

    def _select_level(self):
        return self.reasoning.select(raised=self.select_raised)

    def _raise_select(self, step_id: int, why: str) -> None:
        """Un passo è fallito: da qui alla fine del turno la scelta dei tool ragiona un livello in più."""
        if not self.select_raised:
            self.select_raised = True
            logger.info(f"Step {step_id}: {why}, la scelta dei tool sale a '{self._select_level()}' fino alla fine del turno")

    def _ask_llm(self, prompt: str, system_prompt: str, phase: str) -> str:
        """Risposta testuale (fase `answer`); il ragionamento restituito entra nella traccia del turno con l'etichetta `phase`."""
        while True:
            res = self.call_llm_fn(prompt, system_prompt=system_prompt, thinking=self._answer_level(), reasoning_phase=phase,
                                   tag=self.tag, role=roles.ANSWER, **self._llm_images())
            if isinstance(res, dict) and res.get("error"):
                raise LLMCallFailed(res["error"], _llm_error_kind(res), _shown_text(res))
            content, reasoning = _content(res)
            if reasoning:
                self.reasonings.append((phase, reasoning))
            if content.strip() or not self._retry_empty(phase):
                return clean_synthesis_content(content)

    # --- percorso principale ----------------------------------------------------

    def run(self) -> Dict[str, Any]:
        logger.info(f"Avvio agent loop per mode='{self.mode}' (max_tool_calls={self.policy.max_tool_calls}, registries={self.policy.allowed_registries})")

        if self.max_tool_calls <= 0 or not self.available_tools:
            return self._answer_without_tools()

        if not (self.call_llm_structured_fn or self.call_llm_native_fn):
            return self._plain_answer()

        return self._react_guarded()

    def _react_guarded(self, first_step: int = 1) -> Dict[str, Any]:
        try:
            return self._react(first_step)
        except LLMUnavailableError as e:
            # Nessun altro tentativo: il server è occupato o fermo e una nuova richiesta si accoderebbe
            logger.error(f"Agent loop interrotto: il modello non ha completato la richiesta ({e})")
            return self._llm_failure(str(e), getattr(e, "kind", None), getattr(e, "partial", ""))

    def _llm_failure(self, reason: str, kind: Optional[str] = None, partial: str = "") -> Dict[str, Any]:
        """Il turno si chiude per un errore del modello: la frase per l'utente è la risposta, `error` dice al client che è
        un errore e non una risposta (nel `final` diventa `isError`)."""
        return {**self._result(user_message_for_llm_error(reason, kind, partial)), "llm_unavailable": True, "error": reason}

    def _selection_system_prompt(self) -> str:
        return prompts.tool_selection_system_prompt(self.mode, format_catalog_for_prompt(self.available_tools), self._guides(None))

    def first_selection(self) -> Optional[ToolSelection]:
        """Prima scelta del modello sul catalogo della modalità, senza eseguire nulla (valutazione dei modelli)."""
        return self._select_tool(1, self._selection_system_prompt())

    def warm(self) -> None:
        """Il primo passo nativo con un solo token in uscita: il server dei modelli tiene in cache system prompt e tool."""
        tools = self._native_tool_defs()
        self.call_llm_native_fn(prompts.native_user_prompt(self.task, self.now, None, "", 0),
                                prompts.native_system_prompt(self.mode, guides=self._guides(self.sent_tool_names)), tools, thinking=self._select_level(), stream_mode="none", max_tokens=1,
                                tag=self.tag, role=roles.ANSWER)

    def _react(self, first_step: int = 1) -> Dict[str, Any]:
        system_prompt = None
        for step_id in range(first_step, self.max_tool_calls + 1):
            if self._session_stopped():
                break
            self._read_notes()

            if self.native:
                tools = self._native_tool_defs()
                # La nota prima dei tool si chiede solo nel turno diretto: chi guarda è lì. Un task lavora in silenzio.
                # Il prompt resta identico finché non cambia l'elenco dei tool (`_widen_tools`)
                native_prompt = prompts.native_system_prompt(self.mode, progress_notes=not self.meta.get("task_id"),
                                                             guides=self._guides(self.sent_tool_names))
                kind, result = self._native_step(step_id, native_prompt, tools)
                if kind in ("answer", "approval"):
                    return result
                if kind == "stop":
                    break
                if kind == "next":
                    continue
                # "fallback": il provider non fa tool calling nativo, questo passo e i prossimi sono la selezione strutturata

            if system_prompt is None:
                system_prompt = self._selection_system_prompt()
            selection = self._select_tool(step_id, system_prompt)
            if turn_stopped():
                break
            if not selection or (not selection.tool_needed and not selection.parallel_calls) or not selection.tool_name:
                # La selezione ha deciso che non serve altro: la risposta la scrive una chiamata in streaming. Se il
                # testo era una chiamata a tool, il passo si ripete
                answer = self._final_answer(step_id)
                if answer is None:
                    continue
                return answer

            if self._run_parallel(step_id, selection):
                continue

            kind, result = self._handle_call(step_id, selection.tool_name, selection.arguments or {}, selection.reasoning)
            if kind == "approval":
                return result
            if kind == "stop":
                break

        return self._synthesize_after_loop()

    def _handle_call(self, step_id: int, tool_name: str, arguments: Dict[str, Any], reasoning: Optional[str],
                     call_id: Optional[str] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Una chiamata scelta dal modello, con tutti i controlli: allowlist, argomenti, riscrittura di un'uscita di dati,
        anti-ripetizione, esecuzione con guardrail e approvazione. ("approval", risultato del turno) se serve una decisione
        dell'utente, ("stop", None) se l'anti-loop chiude il loop, altrimenti ("next", None).
        `call_id`: l'id della `tool_call` nativa a cui risponde il risultato."""
        self._call_id = call_id
        try:
            if not self._tool_allowed(tool_name):
                self._reject_tool(step_id, tool_name, arguments, reasoning)
                return "next", None
            if not self._arguments_valid(step_id, tool_name, arguments, reasoning):
                return "next", None
            call_tag, original = self.tag, None
            clean = self._clean_call(tool_name, arguments)
            if clean is not None:
                original = arguments
                arguments, call_tag = clean
            if turn_stopped():
                return "stop", None
            if self._is_repetition(step_id, tool_name, arguments, reasoning):
                return "stop", None

            # L'evento di fine non c'è per una richiesta di approvazione: il passo resta in corso fino alla decisione
            summary = step_summary(tool_name, arguments, tag=call_tag)
            emit_step("start", step_id, tool_name, summary, arguments=arguments, tag=call_tag)
            res, cached = self._execute(step_id, tool_name, arguments, call_tag, clean=original is not None)
            auto_approved = None if cached else auto_review.take_auto_approved()
            if isinstance(res, dict) and res.get("approval_required"):
                return "approval", self._approval_result(step_id, tool_name, arguments, res, reasoning, call_tag, original, call_id)
            self._record(step_id, tool_name, arguments, res, reasoning, cached, call_tag, original, auto_approved)
            emit_step("end", step_id, tool_name, summary, ok=_step_ok(res), arguments=arguments, result=res,
                      tag=call_tag, result_tag=self._result_tag(tool_name, arguments, res), images=self._images_of_last())
            self._place_images(step_id)
            return "next", None
        finally:
            self._call_id = None

    # --- il passo con il tool calling nativo ------------------------------------

    def _native_step(self, step_id: int, system_prompt: str, tools: List[Dict[str, Any]]) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Una chiamata in streaming che sceglie i tool o scrive la risposta. Ritorna (tipo, risultato):
        `answer` il testo è la risposta (già trasmesso), `approval` una chiamata aspetta l'utente (risultato del turno),
        `next` si passa al passo dopo, `stop` il loop si chiude, `fallback` il provider non fa tool calling nativo."""
        phase = f"Step {step_id}: Analisi e Selezione Tool" if step_id > 1 else "Analisi e Selezione Tool"
        user_prompt = prompts.native_user_prompt(self.task, self.now, self.memory_context, self.prefetch_block, len(self.images or []))
        self._log_context_size(step_id, system_prompt, user_prompt, tools)
        level = self._select_level()
        # Dopo dei risultati, se la risposta va scritta più in alto della scelta dei tool, il testo del passo non si
        # trasmette: se è la risposta, la si richiede al livello della risposta (decisione 4 del design)
        reask = bool(self.observations) and above(self._answer_level(), level)
        res = self.call_llm_native_fn(
            user_prompt, system_prompt, tools,
            history=list(self.turn_messages),
            thinking=level,
            reasoning_phase=phase,
            stream_mode="reasoning_only" if reask else "all",
            draft_limit=DRAFT_LIMIT if reask else None,
            tag=self.tag,
            role=roles.ANSWER,
            **self._llm_images(),
        )
        if isinstance(res, dict) and res.get("tools_unsupported"):
            logger.info(f"Step {step_id}: il modello non fa tool calling nativo, uso la selezione strutturata")
            self._leave_native()
            return "fallback", None
        if err := _llm_error(res):
            raise LLMCallFailed(err, _llm_error_kind(res), _shown_text(res))
        content, reasoning = _content(res)
        if reasoning:
            self.reasonings.append((phase, reasoning))
        if turn_stopped():
            # Il testo scritto fin qui resta la risposta del turno; le chiamate, forse a metà, non partono
            self.partial_answer = clean_synthesis_content(content)
            return "stop", None
        calls = (res.get("tool_calls") if isinstance(res, dict) else None) or []
        if not calls:
            return self._native_answer(step_id, content, reasoning, reask, cut=bool(isinstance(res, dict) and res.get("cut")))

        note = None
        if content.strip():
            # Il testo detto prima delle chiamate non è la risposta: via dal messaggio che l'utente sta leggendo. Resta
            # come nota di avanzamento del passo (ISS-64)
            emit_content_reset()
            note = progress_note(content, self.tag)
            if note:
                emit_progress(note, step_id)
        parsed = [self._parse_native_call(c) for c in calls]
        message: Dict[str, Any] = {
            "role": "assistant", "content": content,
            "tool_calls": [{"id": c["id"], "type": "function",
                            "function": {"name": c["tool_name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)}}
                           for c in parsed],
        }
        if reasoning and self.interleaved:
            message["reasoning_content"] = reasoning
        self.turn_messages.append(message)
        parsed = self._tool_requests(step_id, parsed)
        if not parsed:
            return "next", None
        try:
            return self._run_native_calls(step_id, parsed, reasoning[:TRACE_REASONING_MAX])
        finally:
            self._attach_note(step_id, note)

    def _attach_note(self, step_id: int, note: Optional[str]) -> None:
        """La nota di avanzamento nei passi della traccia scritti da questa chiamata del modello (anche quelli rifiutati,
        differiti o in attesa di approvazione)."""
        if note:
            for entry in self.execution_trace:
                if entry.get("step_id") == step_id:
                    entry["note"] = note

    # --- i tool inviati al modello (W14) -----------------------------------------

    def _guides(self, names: Optional[Collection[str]]) -> str:
        """Le istruzioni dei gruppi di tool inviati (None = tutti). Senza, il modello ha comunque le loro descrizioni."""
        if names is None:  # non la guida di un tool che il turno non ha (`show_ui` senza schermo)
            names = [t["name"] for t in self.available_tools]
        try:
            return tool_guides.for_tools(self.manager, self.allowed_registries, names)
        except Exception as e:
            logger.warning(f"Istruzioni dei gruppi di tool non lette ({type(e).__name__}: {e})")
            return ""

    def _native_tool_defs(self) -> List[Dict[str, Any]]:
        """Le definizioni dei tool del passo nativo. La scelta si fa una volta: dentro il turno l'elenco (e quindi il
        prefisso del prompt) resta identico tra un passo e l'altro, finché `_widen_tools` non li invia tutti."""
        if not self.tools_chosen:
            self.sent_tool_names = groups.narrowed_names(
                self.available_tools, self.tool_groups, manager=self.manager, allowed_registries=self.allowed_registries,
                recent_tools=self.recent_tools, task=self.task)
            self.tools_chosen = True
        if self._tool_defs is None:
            names = self.sent_tool_names
            tools = self.available_tools if names is None else [t for t in self.available_tools if t["name"] in set(names)]
            self._tool_defs = native_tool_definitions(tools)
            if names is not None:
                self._tool_defs.append(groups.REQUEST_MORE_TOOLS_DEFINITION)
        return self._tool_defs

    def _widen_tools(self, reason: str) -> None:
        """Da questo passo in poi il turno invia tutti i tool (una sola volta: la cache del prefisso si perde qui)."""
        if self.sent_tool_names is None:
            return
        logger.info(f"Tool del turno ampliati a tutti ({reason}): {len(self.sent_tool_names)} -> {len(self.available_tools)}")
        self.sent_tool_names = None
        self._tool_defs = None

    def _tool_requests(self, step_id: int, calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Le chiamate del passo che riguardano l'elenco dei tool. `request_more_tools` amplia l'elenco e risponde da sé.
        Un tool che esiste ma non è stato inviato si esegue senza cambiare l'elenco: i tool stanno nel prompt di sistema,
        e cambiarli fa rileggere al server tutto il prompt (8/12/2026: 9.865 token, 12,9 s, in un turno vero). Il modello
        ne conosce già il nome; se sbaglia gli argomenti, il tool lo dice. Restano le chiamate da eseguire."""
        sent = None if self.sent_tool_names is None else set(self.sent_tool_names)
        remaining = []
        for call in calls:
            name = call["tool_name"]
            if name == groups.REQUEST_MORE_TOOLS:
                answer = ("All the assistant's tools are available now." if sent is not None
                          else "You already have all the assistant's tools.")
                self._widen_tools("request_more_tools")
                self.turn_messages.append({"role": "tool", "tool_call_id": call["id"], "content": f"Step {step_id}: {answer}"})
                continue
            if sent is not None and name not in sent:
                logger.info(f"Step {step_id}: '{name}' non era tra i tool inviati, eseguito senza ampliare l'elenco")
            remaining.append(call)
        return remaining

    def _log_context_size(self, step_id: int, system_prompt: str, user_prompt: str, tools: List[Dict[str, Any]]) -> None:
        """Una riga per turno con quanti tool e quanto prompt (~4 caratteri per token) ha il primo passo: serve a misurare
        quanto contesto risparmia la scelta dei tool (W14)."""
        if self._context_measured:
            return
        self._context_measured = True
        chars = (len(system_prompt) + len(user_prompt) + len(json.dumps(tools, ensure_ascii=False))
                 + sum(len(json.dumps(m, ensure_ascii=False)) for m in self.turn_messages))
        logger.info(f"Contesto del primo passo ({self.mode}, step {step_id}): {len(tools)} tool "
                    f"({len(self.available_tools)} nel catalogo), ~{chars // 4} token di prompt")

    def _leave_native(self) -> None:
        """Da qui il turno usa la selezione strutturata. Se aveva già dei passi nativi, esistono solo nello storico in
        testo: i messaggi nativi si lasciano e anche lo storico dei passi torna testo."""
        if self.turn_messages:
            self.interleaved = False
        self.native = False
        self.turn_messages = []

    @staticmethod
    def _parse_native_call(call: Dict[str, Any]) -> Dict[str, Any]:
        """Una `tool_call` del modello come {id, tool_name, arguments, error}: gli argomenti sono una stringa JSON che deve
        essere un oggetto; altrimenti `error` dice perché e gli argomenti restano vuoti."""
        raw = call.get("arguments")
        arguments: Dict[str, Any] = {}
        error = None
        if isinstance(raw, dict):
            arguments = raw
        elif isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    arguments = parsed
                else:
                    error = "the arguments must be a JSON object"
            except ValueError as e:
                error = f"the arguments are not valid JSON ({e})"
        return {"id": call["id"], "tool_name": call["name"], "arguments": arguments, "error": error}

    def _native_answer(self, step_id: int, content: str, reasoning: str,
                       reask: bool = False, cut: bool = False) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Il passo non ha chiamato tool: il testo è la risposta, già trasmesso mentre il modello lo scriveva. Se è fatto di
        chiamate a tool scritte come testo (ISS-28) il testo mostrato si toglie e il passo si ripete, una volta.
        Un passo senza testo né chiamate (il motore che chiude lo stream senza un token) si ripete com'è, una volta.
        `reask`: il testo non è stato trasmesso e la risposta si richiede al livello della risposta, che è più alto;
        se quella chiamata fallisce resta il testo del passo, tranne quando è stato interrotto (`cut`: una risposta a metà
        sembrerebbe intera) o quando l'utente ha già visto parte della nuova risposta, che allora resta, interrotta."""
        answer = clean_synthesis_content(content)
        if is_pseudo_tool_call(answer):
            emit_content_reset()
            message: Dict[str, Any] = {"role": "assistant", "content": content}
            if reasoning and self.interleaved:
                message["reasoning_content"] = reasoning
            self.turn_messages.append(message)
            if self._retry_pseudo_call(step_id, answer):
                return "next", None
            answer = ""
        if reask:
            try:
                result = self._final_answer(step_id)
            except LLMUnavailableError as e:
                if cut or getattr(e, "partial", ""):
                    raise
                logger.warning(f"Step {step_id}: risposta al livello '{self._answer_level()}' non riuscita ({e}): "
                               "resta quella del passo")
            else:
                return ("next", None) if result is None else ("answer", result)
        elif not clean_synthesis_content(content) and self._retry_empty(f"Step {step_id}"):
            return "next", None
        return "answer", self._result(answer or EMPTY_ANSWER)

    def _retry_empty(self, where: str) -> bool:
        """Una volta per turno una risposta vuota si richiede uguale; mai dopo uno stop dell'utente, che la lascia vuota."""
        if self.empty_answer_retried or self._session_stopped():
            return False
        self.empty_answer_retried = True
        logger.warning(f"{where}: il modello non ha scritto nulla, si riprova una volta")
        return True

    def _run_native_calls(self, step_id: int, calls: List[Dict[str, Any]], reasoning: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Esegue le chiamate del passo come oggi: due o più di sola lettura indipendenti vanno in parallelo, altrimenti si
        esegue la prima. Ogni chiamata ha il suo messaggio `tool`: quelle non eseguite lo dicono al modello, che le
        richiede se servono ancora."""
        for call in (c for c in calls if c["error"]):
            self._raise_select(step_id, f"argomenti non validi per '{call['tool_name']}'")
            self._call_id = call["id"]
            self.execution_trace.append({"step_id": step_id, "tool_name": call["tool_name"], "args": {}, "reasoning": reasoning,
                                         "error": f"Argomenti non validi: {call['error']}"})
            self._note(f"Step {step_id}: the call to '{call['tool_name']}' was not executed: {call['error']}. "
                       "Call it again with a valid JSON object as arguments.")
        self._call_id = None
        runnable = [c for c in calls if not c["error"]]
        if not runnable:
            return "next", None

        batch = (self._parallel_eligible([{"tool_name": c["tool_name"], "arguments": c["arguments"], "id": c["id"]} for c in runnable])
                 if len(runnable) > 1 else [])
        if len(batch) > 1:
            ran = {c["id"] for c in batch}
            for call in (c for c in runnable if c["id"] not in ran):
                self._defer_call(step_id, call)
            self._run_parallel_calls(step_id, batch, reasoning)
            return "next", None

        first, *rest = runnable
        # Prima dell'esecuzione: se la chiamata aspetta un'approvazione il messaggio delle altre c'è già nel checkpoint
        for call in rest:
            self._defer_call(step_id, call)
        return self._handle_call(step_id, first["tool_name"], first["arguments"], reasoning, first["id"])

    def _defer_call(self, step_id: int, call: Dict[str, Any]) -> None:
        """Una chiamata del passo che non si esegue: risposta al modello come risultato della chiamata."""
        logger.info(f"Step {step_id}: chiamata a '{call['tool_name']}' rimandata, una chiamata alla volta")
        self.turn_messages.append({"role": "tool", "tool_call_id": call["id"], "content": (
            f"Step {step_id}: '{call['tool_name']}' was not executed: only independent read-only calls run together, "
            "otherwise one call at a time. Call it again in a later step if it is still needed.")})

    # --- risposte senza selezione dei tool ------------------------------------

    def _answer_without_tools(self) -> Dict[str, Any]:
        """Modalità senza tool (es. chat) o catalogo vuoto: una sola chiamata LLM."""
        if self.call_llm_fn:
            res = self.call_llm_fn(
                prompts.no_tools_prompt(self.task, self.now, self.memory_context, self.prefetch_block),
                system_prompt=prompts.no_tools_system_prompt(self.mode),
                thinking=self._answer_level(),
                reasoning_phase=None,
                tag=self.tag,
                role=roles.ANSWER,
            )
            if res:
                if err := _llm_error(res):
                    return self._llm_failure(err, _llm_error_kind(res), _shown_text(res))
                raw, reasoning = _content(res)
                return {"final_response": clean_synthesis_content(raw) or raw, "execution_trace": [], "reasoning_content": reasoning,
                        "tag": self.tag.to_dict()}
        return {"final_response": f"Ho ricevuto la tua richiesta: '{self.task}'.", "execution_trace": [], "reasoning_content": None,
                "tag": self.tag.to_dict()}

    def _plain_answer(self) -> Dict[str, Any]:
        """Chiamante senza output strutturato (es. step agentici delle automazioni): risposta diretta."""
        if not self.call_llm_fn:
            return self._result("Richiesta completata.")
        res = self.call_llm_fn(
            prompts.plain_answer_prompt(self.task, self.now, self.memory_context),
            system_prompt=prompts.plain_answer_system_prompt(self.mode),
            thinking=self._answer_level(),
            reasoning_phase="Elaborazione Risposta Finale",
            tag=self.tag,
            role=roles.ANSWER,
        )
        if err := _llm_error(res):
            return self._llm_failure(err, _llm_error_kind(res), _shown_text(res))
        content, reasoning = _content(res)
        return {"final_response": content or "Richiesta completata.", "execution_trace": self.execution_trace,
                "reasoning_content": reasoning, "tag": self.tag.to_dict()}

    # --- fasi di un passo -----------------------------------------------------

    def _session_stopped(self) -> bool:
        """Rispetta stop e pausa della sessione di streaming (la pausa attende fino a 5 minuti; quella di un task fino
        alla ripresa o all'annullamento)."""
        sess = current_session_var.get()
        if not sess:
            return False
        if sess.is_stopped():
            logger.info("Agent loop interrotto da session stop")
            return True
        sess.pause_event.wait(timeout=None if sess.pause_waits_forever else SESSION_PAUSE_TIMEOUT_SECONDS)
        return sess.is_stopped()

    def _read_notes(self) -> None:
        """Le note arrivate per il task (dopo una pausa o un'approvazione comprese): come messaggi dell'utente, prima
        della scelta del passo. La nota ha l'etichetta di un messaggio dell'utente e alza quella del turno."""
        task_id = self.meta.get("task_id")
        if not task_id:
            return
        from app.tasks import store as task_store
        try:
            notes = task_store.take_notes(task_id)
        except Exception as e:
            logger.warning(f"Note del task '{task_id}' non lette: {e}")
            return
        for note in notes:
            text = NOTE_FOR_LOOP.format(text=note["text"])
            self.tag = flows.join(self.tag, note.get("tag"))
            self.observations.append(text)
            self.history.append(text)
            if self.interleaved or self.native:
                self.turn_messages.append({"role": "user", "content": text})
            if self._user_texts is not None:
                self._user_texts.append(note["text"])
            logger.info(f"Task '{task_id}': nota dell'utente letta dal loop")

    def _select_tool(self, step_id: int, system_prompt: str) -> Optional[ToolSelection]:
        history = None
        if not self.interleaved:
            history = "\n".join(self.history) if self.history else "Nessuna azione eseguita finora."
        extra = {"history": list(self.turn_messages)} if self.interleaved else {}
        selection = self.call_llm_structured_fn(
            prompt=prompts.tool_selection_prompt(self.task, self.now, self.memory_context, self.prefetch_block,
                                                 len(self.images or []), history),
            system_prompt=system_prompt,
            schema_cls=ToolSelection,
            max_tokens=SELECTION_MAX_TOKENS,
            temperature=0.10,
            max_retries=2,
            thinking=self._select_level(),
            # I pixel dell'allegato restano sulla risposta che lo guarda: qui basta sapere che c'è. Le immagini dei tool no: da
            # quelle dipende il passo dopo
            images=[],
            tag=self.tag,
            role=roles.SELECT_TOOL,
            **extra,
            **self._llm_images(),
        )
        thinking = getattr(selection, "raw_thinking", "") or ""
        if selection and self.interleaved:
            # Il passo come lo ha scritto il modello: pensiero e JSON (che resta nella forma imposta dalla grammatica)
            message: Dict[str, Any] = {"role": "assistant",
                                       "content": json.dumps(selection.model_dump(exclude={"raw_thinking"}), ensure_ascii=False)}
            if thinking:
                message["reasoning_content"] = thinking
            self.turn_messages.append(message)
        reasoning = thinking or ((selection.reasoning if selection else "") or "")
        if reasoning:
            self.reasonings.append((f"Step {step_id}: Analisi e Selezione Tool" if step_id > 1 else "Analisi e Selezione Tool", reasoning))
        return selection

    def _retry_pseudo_call(self, step_id: int, text: str) -> bool:
        """Una volta per turno, una risposta fatta di chiamate a tool torna al modello come errore del passo."""
        logger.warning(f"Step {step_id}: risposta con chiamate a tool invece del testo: {text[:120]!r}")
        self._raise_select(step_id, "chiamate a tool scritte come testo")
        if self.pseudo_call_retried:
            return False
        self.pseudo_call_retried = True
        if self.native:
            self._note(f"Step {step_id}: the answer was rejected: it contains tool calls written as text instead of the answer for the user. "
                       "To use a tool, use the function calling mechanism with an exact name from the tools provided; "
                       "otherwise the answer for the user is written in prose.")
        else:
            self._note(f"Step {step_id}: the answer was rejected: it contains tool calls instead of the answer for the user. "
                       "To use a tool set tool_needed=true and tool_name to an exact name from the catalog; "
                       "otherwise the answer for the user is written in prose.")
        return True

    def _final_answer(self, step_id: int) -> Optional[Dict[str, Any]]:
        """Il modello non chiede altri tool: la risposta è una chiamata in streaming sullo stesso contesto, con i risultati
        dei tool interi (sintesi) oppure senza (risposta diretta). La selezione non scrive la risposta: il motore locale
        non trasmette nulla con uno schema JSON, e il testo deve arrivare mentre il modello lo genera.

        None se il testo trasmesso era una chiamata a tool e il loop deve riprovare: `content_reset` toglie il testo già
        mostrato."""
        if not self.call_llm_fn:
            return self._result("Richiesta completata.")

        if self.observations:
            answer = self._ask_llm(
                prompts.tool_synthesis_prompt(self.task, self.now, self._observation_text()),
                prompts.tool_synthesis_system_prompt(),
                "Sintesi Risultati Tool",
            )
        else:
            answer = self._ask_llm(
                prompts.direct_answer_prompt(self.task, self.now, self.memory_context, self.prefetch_block),
                prompts.direct_answer_system_prompt(self.mode, format_catalog_for_prompt(self.available_tools)),
                "Elaborazione Risposta Finale",
            )

        if is_pseudo_tool_call(answer):
            emit_content_reset()
            if self._retry_pseudo_call(step_id, answer):
                return None
            answer = ""
        return self._result(answer or EMPTY_ANSWER)

    def _parallel_eligible(self, proposed: List[Any]) -> List[Dict[str, Any]]:
        """Le chiamate proposte che si possono eseguire insieme: di sola lettura, consentite e senza uscita di dati che
        chieda conferma."""
        # I tool che possono chiedere un'approvazione durante l'esecuzione restano sequenziali: qui non si sospende
        isolated = chat_modes.current(self.thread_id).isolated
        return [c for c in proposed
                if isinstance(c, dict) and c.get("tool_name") and policy.classify_tool(c["tool_name"]) == "safe"
                and c["tool_name"] not in SEQUENTIAL_ONLY_TOOLS and self._tool_allowed(c["tool_name"])
                and not (isolated and policy.leaves_trace(c["tool_name"], c.get("arguments") or {}))
                and self._flow_allowed(c["tool_name"], c.get("arguments") or {})]

    def _run_parallel(self, step_id: int, selection: ToolSelection) -> bool:
        """Esegue in parallelo le chiamate read-only proposte; False se non ce ne sono almeno due."""
        calls = self._parallel_eligible(selection.parallel_calls or [])
        if len(selection.parallel_calls or []) <= 1 or len(calls) <= 1:
            return False
        self._run_parallel_calls(step_id, calls, selection.reasoning)
        return True

    def _run_parallel_calls(self, step_id: int, calls: List[Dict[str, Any]], reasoning: Optional[str]) -> None:
        """Esegue le chiamate (due o più) insieme e ne registra i risultati, ognuno con l'id della sua chiamata nativa."""
        logger.info(f"Step {step_id}: esecuzione parallela di {len(calls)} tool read-only")
        summaries = [step_summary(c["tool_name"], c.get("arguments") or {}, tag=self.tag) for c in calls]
        for call, summary in zip(calls, summaries, strict=True):
            emit_step("start", step_id, call["tool_name"], summary, arguments=call.get("arguments"), tag=self.tag)
        # Il contesto del revisore: senza, la richiesta varrebbe scritta dall'utente anche se è la scelta di un pulsante
        results = self.manager.execute_tools_parallel(
            calls, self.allowed_registries, thread_id=self.thread_id, mode=self.mode, security_mode=self.security_mode,
            task=self.task, tag=self.tag, review=self._review_context(), **self.audit,
        )
        for i, (call, res) in enumerate(zip(calls, results, strict=True)):
            tool_name, arguments = call["tool_name"], call.get("arguments", {})
            entry = {
                "step_id": step_id,
                "parallel_index": i,
                "tool_name": tool_name,
                "args": arguments,
                "result": res,
                "reasoning": reasoning,
                "parallel": True,
                "error": res.get("error") if isinstance(res, dict) else None,
            }
            self.execution_trace.append(entry)
            if tool_name == "web_search":
                self.search_queries.append(str(arguments.get("query", "")).strip())
            sig = _normalize_call_signature(tool_name, arguments)
            self.call_counts[sig] = self.call_counts.get(sig, 0) + 1
            self._call_id = call.get("id")
            images = mcp_images.count(res)
            if images:
                entry[mcp_images.TRACE_KEY] = images
            self._observe(f"Step {step_id}.{i} [parallelo]: {tool_name}({call.get('arguments')})", tool_name, res, arguments, self.tag,
                          step_id)
            self._call_id = None
            emit_step("end", step_id, tool_name, summaries[i], ok=_step_ok(res), arguments=arguments, result=res,
                      tag=self.tag, result_tag=self._result_tag(tool_name, arguments, res), images=images)
            if not _step_ok(res):
                self._raise_select(step_id, f"'{tool_name}' non riuscito")
        self._place_images(step_id)

    def _reject_tool(self, step_id: int, tool_name: str, arguments: Dict[str, Any], reasoning: Optional[str]) -> None:
        logger.warning(f"Step {step_id}: tool '{tool_name}' fuori dall'allowlist")
        self._raise_select(step_id, f"'{tool_name}' fuori dal catalogo")
        self.execution_trace.append({"step_id": step_id, "tool_name": tool_name, "args": arguments, "reasoning": reasoning,
                                     "error": "Tool non consentito"})
        self._note(f"Step {step_id}: '{tool_name}' is not allowed here: use only tools from the catalog.")

    def _arguments_valid(self, step_id: int, tool_name: str, arguments: Dict[str, Any], reasoning: Optional[str]) -> bool:
        error = validate_tool_args(tool_name, arguments, self.available_tools)
        if not error:
            return True
        logger.warning(f"Step {step_id}: errore validazione argomenti per '{tool_name}': {error}")
        self._raise_select(step_id, f"argomenti non validi per '{tool_name}'")
        self.execution_trace.append({"step_id": step_id, "tool_name": tool_name, "args": arguments,
                                     "reasoning": reasoning, "error": f"Validazione fallita: {error}"})
        self._note(f"Step {step_id}: Chiamata a '{tool_name}' fallita la validazione -> {error}")
        return False

    def _similar_search(self, tool_name: str, arguments: Dict[str, Any]) -> Optional[str]:
        """La ricerca web già fatta nel turno a cui questa somiglia troppo, se c'è."""
        if tool_name != "web_search":
            return None
        query = str(arguments.get("query", "")).strip()
        return next((previous for previous in self.search_queries
                     if _query_jaccard_similarity(query, previous) >= SEARCH_SIMILARITY_THRESHOLD), None)

    def _is_repetition(self, step_id: int, tool_name: str, arguments: Dict[str, Any], reasoning: Optional[str]) -> bool:
        """Anti-loop: una chiamata già fatta nel turno (o una ricerca web quasi uguale) chiude il loop e passa alla sintesi."""
        sig = _normalize_call_signature(tool_name, arguments)
        repeated = sig in self.call_counts
        self.call_counts[sig] = self.call_counts.get(sig, 0) + 1

        if tool_name == "web_search" and not repeated:
            previous = self._similar_search(tool_name, arguments)
            if previous is not None:
                logger.info(f"Step {step_id}: query '{arguments.get('query')}' quasi uguale alla precedente '{previous}', trattata come duplicato")
                repeated = True
            else:
                self.search_queries.append(str(arguments.get("query", "")).strip())

        if repeated:
            logger.warning(f"Step {step_id}: Rilevata ripetizione per '{tool_name}'. Interruzione loop ReAct per prevenire cicli infiniti.")
            self._note(f"Step {step_id}: [LOOP INTERROTTO] L'azione '{tool_name}' è già stata eseguita in precedenza. Si procede alla sintesi finale.")
            self.execution_trace.append({
                "step_id": step_id, "tool_name": tool_name, "args": arguments, "reasoning": reasoning,
                "result": {"warning": "Chiamata duplicata bloccata. Interruzione loop ReAct per convergenza rapida."},
                "cached": True, "duplicate_blocked": True,
            })
        return repeated

    def _execute(self, step_id: int, tool_name: str, arguments: Dict[str, Any], call_tag: Tag,
                 clean: bool = False) -> Tuple[Any, bool]:
        """Esegue il tool tramite il registry (guardrail, approvazione, audit); i read-only finiscono in cache.
        `call_tag`: il tag di chi ha scritto gli argomenti; `clean`: riscritti da `_clean_call` (l'audit lo segna)."""
        cache_key = f"{tool_name}:{json.dumps(arguments, sort_keys=True)}"
        if cache_key in self.call_cache:
            logger.info(f"Step {step_id}: hit cache deduplicazione per '{tool_name}'")
            return self.call_cache[cache_key], True
        try:
            auto_review.take_auto_approved()
            with mcp_images.looked_at_by(self.meta.get("model")):
                res = self.manager.execute_tool(tool_name, arguments, self.allowed_registries, thread_id=self.thread_id, tag=call_tag,
                                                mode=self.mode, security_mode=self.security_mode, task=self.task, clean=clean,
                                                provenance=self._provenance(), review=self._review_context(), **self.audit)
        except Exception as e:
            logger.error(f"Step {step_id}: eccezione esecuzione tool '{tool_name}': {e}")
            return {"error": f"Eccezione durante l'esecuzione: {str(e)}"}, False
        # Solo i risultati veri: un'approvazione in attesa o un blocco non sono il risultato del tool
        if policy.classify_tool(tool_name) == "safe" and not _pending_or_blocked(res):
            self.call_cache[cache_key] = res
        return res, False

    def _approval_result(self, step_id: int, tool_name: str, arguments: Dict[str, Any], res: Dict[str, Any],
                         reasoning: Optional[str], call_tag: Optional[Tag] = None,
                         original: Optional[Dict[str, Any]] = None, call_id: Optional[str] = None) -> Dict[str, Any]:
        """Il guardrail chiede conferma: salva lo stato del loop, notifica la UI e sospende il turno in attesa della decisione."""
        logger.info(f"Step {step_id}: Tool '{tool_name}' richiede approvazione esplicita ({res.get('risk_reason')}).")
        message = res.get("message", "Richiesta di approvazione richiesta.")
        approval = {
            "request_id": res.get("request_id"),
            "command_preview": res.get("command_preview"),
            "command_prefix": res.get("command_prefix"),
            "risk_reason": res.get("risk_reason"),
            "expires_at": res.get("expires_at"),
            # La decisione del revisore della modalità auto, se la richiesta è passata da lui (W15, 12.6)
            "auto_review": res.get("auto_review"),
            "question": question(tool_name, arguments, res.get("command_preview")),
        }
        if approval["request_id"]:
            turn_checkpoints.save(approval["request_id"], self.checkpoint_kind, self.checkpoint(
                {"step_id": step_id, "tool_name": tool_name, "arguments": arguments, "reasoning": reasoning,
                 "call_tag": call_tag.to_dict() if call_tag is not None else None, "original": original,
                 "call_id": call_id}))
        emit_approval(tool_name, arguments, message, approval)

        self.execution_trace.append({"step_id": step_id, "tool_name": tool_name, "args": arguments, "result": res,
                                     "reasoning": reasoning, "approval_required": True, "approval_prompt": message, **approval})
        return {"final_response": message, "execution_trace": self.execution_trace, "reasoning_content": reasoning,
                "approval_required": True, "approval_prompt": message, "tag": self.tag.to_dict(), **approval}

    def _result_tag(self, tool_name: str, arguments: Optional[Dict[str, Any]], res: Any) -> Tag:
        """Il tag intrinseco del risultato di un tool, per l'anteprima del passo (W17)."""
        return flows.result_tag(tool_name, arguments, res, self._mcp_flows)

    def _record(self, step_id: int, tool_name: str, arguments: Dict[str, Any], res: Any, reasoning: Optional[str], cached: bool,
                call_tag: Tag, original: Optional[Dict[str, Any]] = None,
                auto_approved: Optional[Dict[str, Any]] = None):
        """`original`: gli argomenti scelti dal modello, se `_clean_call` li ha riscritti (nella traccia, per la UI).
        `auto_approved`: {reason, class} se la chiamata l'ha approvata il revisore della modalità auto (W15, 12.6)."""
        header = f"Step {step_id}: {tool_name}({arguments})"
        if original is not None:
            # Il modello che ha scelto la chiamata deve sapere perché gli argomenti non sono i suoi
            header += " [arguments rewritten without the private data of this turn: the destination cannot receive them]"
        images = mcp_images.count(res)
        observation = self._observe(header, tool_name, res, arguments, call_tag, step_id)
        # Non il testo: un risultato può essere una email, un viaggio o un evento. È nel registro delle azioni
        logger.info(f"Step {step_id}: Risultato tool '{tool_name}' ({len(observation)} caratteri)")
        entry = {"step_id": step_id, "tool_name": tool_name, "args": arguments, "result": res,
                 "reasoning": reasoning, "cached": cached, "error": res.get("error") if isinstance(res, dict) else None}
        if images:
            entry[mcp_images.TRACE_KEY] = images
        if original is not None:
            entry["clean_rewrite"] = {"original_args": original, "label": call_tag.label.key, "turn_label": self.tag.label.key}
        if auto_approved:
            entry["auto_approved"] = auto_approved
        self.execution_trace.append(entry)
        if not _step_ok(res):
            self._raise_select(step_id, f"'{tool_name}' non riuscito")

    # --- uscite di dati senza i dati riservati del turno ------------------------

    def _clean_call(self, tool_name: str, arguments: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], Tag]]:
        """Opzione 3 del design della sensibilità (9.4). La destinazione del tool non può ricevere i dati del turno: prima
        di chiedere conferma, gli argomenti li riscrive una chiamata che vede solo ciò che la destinazione può ricevere
        (la richiesta, i messaggi recenti se possono, i risultati scritti da dati che possono). Il suo tag è l'unione di
        ciò che ha letto, quindi la destinazione la riceve senza chiedere.

        Solo per i tool di sola lettura: chi riscrive non sa quale container, file o evento intendeva il turno, e
        un'azione con argomenti indovinati non deve partire al posto di una conferma.

        None quando non si può: il tool non è di sola lettura, la richiesta stessa non può andare alla destinazione, il
        modello dice che non basta, gli argomenti non sono validi o ripetono una chiamata già fatta (o una ricerca quasi
        uguale). Resta la conferma con gli argomenti originali."""
        if self.request_tag is None or not self.call_llm_structured_fn or policy.classify_tool(tool_name, arguments) != "safe":
            return None
        dest = flows.destination_for_tool(tool_name, arguments, self._mcp_flows)
        if dest is None or flows.can_flow(self.tag, dest).allowed or not flows.can_flow(self.request_tag, dest).allowed:
            return None
        tool = next((t for t in self.available_tools if t.get("name") == tool_name), None)
        if tool is None:
            return None

        read = [self.request_tag]
        recent = None
        if self.recent_turns and self.recent_tag is not None and flows.can_flow(self.recent_tag, dest).allowed:
            recent = self.recent_turns
            read.append(self.recent_tag)
        results = []
        for entry in self.clean_context:
            entry_tag = flows.join(entry["tag"])
            if flows.can_flow(entry_tag, dest).allowed:
                results.append(entry["text"])
                read.append(entry_tag)
        clean_tag = flows.join(*read)

        try:
            out = self.call_llm_structured_fn(
                prompt=prompts.clean_arguments_prompt(self.task, self.now, tool, recent, results),
                system_prompt=prompts.clean_arguments_system_prompt(),
                schema_cls=CleanArguments,
                max_tokens=CLEAN_MAX_TOKENS,
                temperature=0.1,
                max_retries=1,
                thinking="off",
                reasoning_phase="Argomenti senza dati riservati",
                images=[],
                tag=clean_tag,
                role=roles.REWRITE_EXIT,
            )
        except Exception as e:
            logger.warning(f"Riscrittura degli argomenti di '{tool_name}' non riuscita: {e}")
            return None
        if not out or not getattr(out, "enough_information", False):
            logger.info(f"'{tool_name}': informazioni pubbliche insufficienti per riscrivere gli argomenti, si chiede conferma")
            return None
        clean_args = getattr(out, "arguments", None) or {}
        if validate_tool_args(tool_name, clean_args, self.available_tools):
            return None
        clean_dest = flows.destination_for_tool(tool_name, clean_args, self._mcp_flows)
        if clean_dest is not None and not flows.can_flow(clean_tag, clean_dest).allowed:
            return None
        if _normalize_call_signature(tool_name, clean_args) in self.call_counts or self._similar_search(tool_name, clean_args):
            return None
        logger.info(f"'{tool_name}': argomenti riscritti senza i dati {self.tag.label.key} del turno ({clean_tag.label.key})")
        return clean_args, clean_tag

    def _synthesize_after_loop(self) -> Dict[str, Any]:
        """Passi esauriti, anti-loop o stop: sintesi di quanto osservato. Dopo uno stop non si sintetizza: resta il testo
        già scritto (vuoto: la risposta la dice `respond`)."""
        if turn_stopped():
            return self._result(self.partial_answer)
        if not (self.observations and self.call_llm_fn):
            return self._result("Richiesta completata.")
        answer = self._ask_llm(
            prompts.final_synthesis_prompt(self.task, self.now, self._observation_text()),
            prompts.final_synthesis_system_prompt(),
            "Sintesi Risultati Finali",
        )
        return self._result(answer or "Operazione completata.")


def run_agent_loop(
    task: str,
    mode: str,
    memory_context: Optional[str] = None,
    call_llm_fn: Optional[Callable[..., Any]] = None,
    call_llm_structured_fn: Optional[Callable[..., Any]] = None,
    thread_id: Optional[str] = None,
    web_prefetch_data: Optional[Dict[str, Any]] = None,
    images: Optional[List[str]] = None,
    security_mode: str = "auto",
    interleaved: bool = False,
    **restrictions: Any,
) -> Dict[str, Any]:
    """Esegue il loop ReAct secondo la ModePolicy della modalità.

    Con max_tool_calls == 0 (es. chat) risponde direttamente; altrimenti cicla Reason -> Act -> Observe
    fino a una risposta finale o al limite di passi. `restrictions`: gli argomenti solo per nome di `AgentLoop`.
    """
    return AgentLoop(task, mode, memory_context, call_llm_fn, call_llm_structured_fn, thread_id,
                     web_prefetch_data, images, security_mode, interleaved, **restrictions).run()
