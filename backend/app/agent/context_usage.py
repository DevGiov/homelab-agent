"""Quanto contesto usa un turno (W23): `context_usage = {window, used, parts}`, inviato con le metriche del turno.

- `window`: la finestra di contesto del modello, in token (`providers.context_window`); None se non si conosce.
- `used`: il prompt più grande delle chiamate del turno, come l'ha contato il server (`prompt_tokens`). La chiamata che
  riassume la conversazione non conta: il suo prompt non è quello della conversazione, e dopo un ripiegamento il
  misuratore deve scendere. Se il provider non dà i token del prompt, `used` è la somma delle parti stimate e
  `estimated` è vero.
- `history`: `{in_prompt, unsummarized, autocompact}`: quanti dei messaggi non ancora riassunti stanno nel prompt, e se il
  riassunto si aggiorna da solo (spento, quelli fuori dal prompt non entrano più finché non si compatta a mano).
- `parts`: la stima dei blocchi principali del prompt dell'ultima chiamata di risposta o di scelta del tool, in token
  (circa 4 caratteri l'uno, come `retrieve_memory._estimate_tokens`; costa una somma di lunghezze, niente tokenizer):
  `system_tools` (system prompt e schemi dei tool), `profile`, `summary`, `recent` (messaggi recenti), `memory` (fatti,
  esecuzioni passate e piani richiamati), `tool_results` (risultati dei tool del turno, e quanto del prompt non è
  nessun altro blocco: ricerca web iniziale, data, immagini allegate o restituite dai tool, stimate dalle loro misure),
  `request` (la richiesta). Un blocco non noto manca.

`ContextUsage` sta nella `StreamSession` del turno e si riempie da tre punti: l'inizio del turno (finestra e richiesta),
`retrieve_memory_node` (profilo, riassunto, messaggi recenti, ricordi) e `LLMProvider.chat` (la forma di ogni prompt).
"""
import json
import logging
import threading
from typing import Any, Dict, List, Optional

from app.core.image_utils import data_url_tokens
from app.llm import roles

logger = logging.getLogger("context")

CHARS_PER_TOKEN = 4

# Le chiamate di cui si ricorda la forma del prompt: quelle che scrivono la risposta o scelgono il tool
SHAPE_ROLES = frozenset({roles.ANSWER, roles.SELECT_TOOL})
# Le chiamate il cui prompt non conta per `used`
UNCOUNTED_ROLES = frozenset({roles.SUMMARIZE})


def estimate_tokens(text: Any) -> int:
    """Token stimati di un testo: circa 4 caratteri l'uno."""
    return len(text) // CHARS_PER_TOKEN if isinstance(text, str) else 0


def _text_of(content: Any) -> str:
    """Il testo di un contenuto di messaggio (stringa o parti `text`/`image_url`: le immagini le conta `_image_tokens`)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _image_tokens(content: Any) -> int:
    """La stima dei token delle immagini di un messaggio, dalle loro misure."""
    if not isinstance(content, list):
        return 0
    return sum(data_url_tokens((p.get("image_url") or {}).get("url") or "")
               for p in content if isinstance(p, dict) and p.get("type") == "image_url")


def _chars_of(message: Dict[str, Any]) -> int:
    chars = len(_text_of(message.get("content"))) + _image_tokens(message.get("content")) * CHARS_PER_TOKEN
    calls = message.get("tool_calls")
    if calls:
        try:
            chars += len(json.dumps(calls, ensure_ascii=False))
        except (TypeError, ValueError):
            pass
    return chars


class ContextUsage:
    """Lo stato del contesto di un turno. Thread-safe: lo aggiornano i thread del turno e lo legge la sessione."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.window: Optional[int] = None
        self.max_prompt = 0
        self._memory: Dict[str, int] = {}  # profile, summary, recent, memory: token
        self._request = 0
        # Cronologia non riassunta: quanti messaggi ci sono e quanti stanno nel prompt; se si ripiega da soli
        self._history: Optional[Dict[str, Any]] = None
        # Caratteri dell'ultimo prompt di risposta o di scelta del tool: system, tools, prompt, history
        self._shape: Optional[Dict[str, int]] = None

    def set_window(self, window: Optional[int]) -> None:
        with self._lock:
            self.window = window

    def set_request(self, text: Optional[str]) -> None:
        with self._lock:
            self._request = estimate_tokens(text or "")

    def set_memory_parts(self, *, profile: str = "", summary: str = "", recent: str = "", memory: str = "") -> None:
        """I blocchi di memoria del prompt, come testo: profilo, riassunto, messaggi recenti, ricordi richiamati."""
        with self._lock:
            self._memory = {"profile": estimate_tokens(profile), "summary": estimate_tokens(summary),
                            "recent": estimate_tokens(recent), "memory": estimate_tokens(memory)}

    def set_history(self, *, in_prompt: int, unsummarized: int, autocompact: bool) -> None:
        """Quanti dei messaggi non ancora riassunti stanno nel prompt (gli altri sono fuori) e se il riassunto si aggiorna da solo."""
        with self._lock:
            self._history = {"in_prompt": in_prompt, "unsummarized": unsummarized, "autocompact": autocompact}

    def note_prompt_tokens(self, tokens: int, role: Optional[str]) -> None:
        """Il prompt di una chiamata, come l'ha contato il server."""
        if role in UNCOUNTED_ROLES or not tokens or tokens < 0:
            return
        with self._lock:
            self.max_prompt = max(self.max_prompt, int(tokens))

    def note_prompt(self, role: str, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]]) -> None:
        """Ricorda la forma del prompt di una chiamata di risposta o di scelta del tool (le altre non la cambiano)."""
        if role not in SHAPE_ROLES:
            return
        system = sum(_chars_of(m) for m in messages if m.get("role") == "system")
        rest = [m for m in messages if m.get("role") != "system"]
        first_user = next((i for i, m in enumerate(rest) if m.get("role") == "user"), None)
        prompt = _chars_of(rest[first_user]) if first_user is not None else 0
        history = sum(_chars_of(m) for i, m in enumerate(rest) if i != first_user)
        try:
            tools_chars = len(json.dumps(tools, ensure_ascii=False)) if tools else 0
        except (TypeError, ValueError):
            tools_chars = 0
        with self._lock:
            self._shape = {"system": system, "tools": tools_chars, "prompt": prompt, "history": history}

    def parts(self) -> Dict[str, int]:
        """I blocchi noti del prompt, in token."""
        with self._lock:
            memory, request, shape = dict(self._memory), self._request, dict(self._shape) if self._shape else None
        parts: Dict[str, int] = {}
        if shape is not None:
            parts["system_tools"] = (shape["system"] + shape["tools"]) // CHARS_PER_TOKEN
        parts.update(memory)
        if request:
            parts["request"] = request
        if shape is not None:
            known = sum(memory.values()) + request
            # Ciò che il prompt ha oltre ai blocchi noti (ricerca web iniziale, data) conta con i risultati dei tool
            parts["tool_results"] = shape["history"] // CHARS_PER_TOKEN + max(shape["prompt"] // CHARS_PER_TOKEN - known, 0)
        return parts

    def snapshot(self) -> Optional[Dict[str, Any]]:
        """`{window, used, parts}` (più `estimated`), o None se il turno non ha ancora niente da dire."""
        parts = self.parts()
        with self._lock:
            window, used, history = self.window, self.max_prompt, dict(self._history) if self._history else None
        if not window and not used and not parts and history is None:
            return None
        estimated = used == 0
        if estimated:
            used = sum(parts.values())
        usage: Dict[str, Any] = {"window": window, "used": used, "estimated": estimated, "parts": parts}
        if history is not None:
            usage["history"] = history
        return usage


def window_for_turn(model: Optional[str]) -> Optional[int]:
    """La finestra del modello del turno sul provider del turno. Non carica un modello: legge la lista dei modelli che
    la cache delle capacità ha già (`providers.context_window`). None se non si sa, o se il provider non risponde."""
    try:
        from app.llm import providers
        provider = providers.get_provider()
        return providers.context_window(provider, provider.effective_model(providers.resolve_model(model)))
    except Exception as e:
        logger.warning(f"Finestra di contesto del modello non letta: {e}")
        return None


def begin_turn(sess: Any, model: Optional[str], task: Optional[str]) -> None:
    """Primo passo di un turno: la finestra del modello e la richiesta. Non fallisce mai."""
    try:
        sess.context.set_window(window_for_turn(model))
        sess.context.set_request(task)
    except Exception as e:
        logger.warning(f"Contesto del turno non inizializzato: {e}")
