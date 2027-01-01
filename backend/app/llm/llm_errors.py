"""Perché una chiamata al modello è fallita, letto dalla struttura dell'errore e non dal testo del messaggio.

Il provider classifica l'errore (`error_kind` nel risultato fallito) e `user_message` ne fa la frase per l'utente: un
modello non abilitato sull'account e un parametro rifiutato non si risolvono riprovando, un sovraccarico sì.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Optional, Tuple

MODEL_UNAVAILABLE = "model_unavailable"  # il modello non è disponibile per l'account (HTTP 403 del cloud)
PARAMETER_REJECTED = "parameter_rejected"  # il modello non accetta un parametro della richiesta (HTTP 400 con `param`)
GPU_BUSY = "gpu_busy"  # un gioco occupa la GPU e nessun cloud può rispondere
OVERLOADED = "overloaded"  # sovraccarico, limite di richieste, timeout, rete: riprovare può bastare
SERVER_ERROR = "server_error"  # il server ha fallito a metà dello stream: il provider riprova una volta

# Il tipo di un errore per le statistiche (metrics.db, `llm_calls.error_type`): breve, stabile e senza testo del server,
# quindi si salva anche di un turno in incognito. Una risposta HTTP è `http_<stato>`
TYPE_TIMEOUT = "timeout"
TYPE_CONNECTION = "connection"
TYPE_STREAM = "stream"  # il server ha fallito o chiuso lo stream a metà della risposta
TYPE_STOPPED = "stopped"  # fermata da chi l'ha chiesta: non è un errore del server
TYPE_OTHER = "other"

# Valori di `error.code` (formato OpenAI) con cui un 400 dice che un valore o un parametro non è accettato
REJECTION_CODES = ("invalid_value", "unsupported_parameter")


def http_type(status: int) -> str:
    return f"http_{status}"


@dataclass(frozen=True)
class HttpError:
    """I campi dell'errore di una risposta HTTP: `{"error": {...}}` (formato OpenAI) o `{"message": ...}` (Bedrock)."""

    status: int
    message: Optional[str] = None
    param: Optional[str] = None
    code: Optional[str] = None


def parse_http_error(status: int, body: str) -> HttpError:
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return HttpError(status)
    error = data.get("error")
    fields = error if isinstance(error, dict) else data
    message, param, code = (str(fields[k]) if fields.get(k) else None for k in ("message", "param", "code"))
    metadata = fields.get("metadata")
    raw = metadata.get("raw") if isinstance(metadata, dict) else None
    if isinstance(raw, str) and raw.strip():
        # Un intermediario (OpenRouter) mette in `metadata.raw` l'errore del servizio a valle: il suo `message` è
        # generico («Provider returned error»), il motivo vero è lì
        message = raw.strip()
    return HttpError(status, message, param, code)


def kind_of(error: HttpError) -> Optional[str]:
    """La classe di un errore HTTP che vale per ogni endpoint; None se non è una delle tre."""
    if error.status == 400 and (error.param or error.code in REJECTION_CODES):
        return PARAMETER_REJECTED
    if error.status == 429 or error.status >= 500:
        return OVERLOADED
    return None


def stream_error(error: Any) -> Tuple[str, Optional[str]]:
    """Motivo e classe di un evento di errore dentro uno stream (`error` oggetto o stringa). Del messaggio del server non
    si riporta niente: può citare il testo generato, e il motivo finisce nei log. Restano `type` e `code`, se sono
    etichette. Un `code` 4xx è un errore della richiesta, che ripetuta fallirebbe ancora: non è un errore del server."""
    fields = error if isinstance(error, dict) else {}
    labels = [str(v) for v in (fields.get("type"), fields.get("code"))
              if v is not None and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", str(v))]
    reason = "errore del server durante la risposta" + (f" ({' '.join(labels)})" if labels else "")
    code = str(fields.get("code"))
    if code.isdigit() and 400 <= int(code) < 500:
        return reason, kind_of(HttpError(int(code)))
    return reason, SERVER_ERROR


def user_message(kind: Optional[str], reason: str) -> str:
    """La frase in chat per un errore del modello, secondo la sua classe: un modello non abilitato o un parametro
    rifiutato non si risolvono riprovando. Con la GPU occupata il motivo dice già tutto (app.agent.llm_calls)."""
    if kind == MODEL_UNAVAILABLE:
        return f"Il modello scelto non è abilitato sull'account ({reason}). Scegli un altro modello dal selettore e riprova."
    if kind == GPU_BUSY:
        return reason
    if kind == PARAMETER_REJECTED:
        return f"Il modello ha rifiutato un parametro della richiesta ({reason}). Riprova, oppure scegli un altro modello."
    return f"Il modello non ha completato la richiesta ({reason}). Riprova tra poco."
