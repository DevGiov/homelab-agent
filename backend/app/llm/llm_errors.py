"""Perché una chiamata al modello è fallita, letto dalla struttura dell'errore e non dal testo del messaggio.

Il provider classifica l'errore (`error_kind` nel risultato fallito) e `user_message` ne fa la frase per l'utente: un
modello non abilitato sull'account e un parametro rifiutato non si risolvono riprovando, un sovraccarico sì.
"""
import json
from dataclasses import dataclass
from typing import Optional

MODEL_UNAVAILABLE = "model_unavailable"  # il modello non è disponibile per l'account (HTTP 403 del cloud)
PARAMETER_REJECTED = "parameter_rejected"  # il modello non accetta un parametro della richiesta (HTTP 400 con `param`)
OVERLOADED = "overloaded"  # sovraccarico, limite di richieste, timeout, rete: riprovare può bastare

# Valori di `error.code` (formato OpenAI) con cui un 400 dice che un valore o un parametro non è accettato
REJECTION_CODES = ("invalid_value", "unsupported_parameter")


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
    return HttpError(status, *(str(fields[k]) if fields.get(k) else None for k in ("message", "param", "code")))


def kind_of(error: HttpError) -> Optional[str]:
    """La classe di un errore HTTP che vale per ogni endpoint; None se non è una delle tre."""
    if error.status == 400 and (error.param or error.code in REJECTION_CODES):
        return PARAMETER_REJECTED
    if error.status == 429 or error.status >= 500:
        return OVERLOADED
    return None


def user_message(kind: Optional[str], reason: str) -> str:
    """La frase in chat per un errore del modello, secondo la sua classe."""
    if kind == MODEL_UNAVAILABLE:
        return f"Il modello non è abilitato per questo account ({reason}). Scegli un altro modello o abilitalo presso il provider."
    if kind == PARAMETER_REJECTED:
        return f"Il modello non accetta un parametro della richiesta ({reason}). Scegli un altro modello."
    if kind == OVERLOADED:
        return f"Il modello è sovraccarico o non risponde ({reason}). Riprova tra poco o scegli un modello più leggero."
    return f"Il modello non ha completato la richiesta ({reason})."
