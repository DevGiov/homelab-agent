"""Chi è l'assistente: la sezione `assistant` delle impostazioni (Web UI) e la frase che apre ogni prompt di sistema.

L'assistente è generale: aiuta su qualunque argomento. Che cosa può toccare lo dicono i tool collegati, e le istruzioni di un
gruppo di tool arrivano solo con quei tool (app.agent.tool_guides). Un prompt che nomina un ambito porta le risposte lì: il
24/12/2026, su domande che non c'entravano, 14 risposte su 26 parlavano dell'homelab perché il prompt lo nominava, 1 su 26 con
questo (docs/identity/IDENTITY_DESIGN.md).

`name` e `persona` li scrive l'utente ed entrano in ogni prompt, anche in quelli per un provider cloud: per questo si rifiuta un
testo in cui i rilevatori trovano un segreto o un dato personale. I dati su di sé vanno nel profilo, che ha la sua etichetta.
"""
import logging
import re
from dataclasses import dataclass
from typing import Any, List

from app.core import runtime_settings as rs
from app.security import detectors

logger = logging.getLogger("identity")

SECTION_ID = "assistant"
MAX_NAME_CHARS = 40
MAX_PERSONA_CHARS = 600


@dataclass(frozen=True)
class Identity:
    name: str = ""
    persona: str = ""


def _person_names() -> List[str]:
    """Le persone note alla memoria, per i rilevatori."""
    from app.memory import facts  # import locale: le impostazioni si registrano prima della memoria

    try:
        return [e["name"] for e in facts.list_entities(entity_type="person") if e.get("name")]
    except Exception as e:
        logger.warning(f"Persone della memoria non lette: {e}")
        return []


def _checked(text: str) -> str:
    if text and detectors.scan(text, _person_names()):
        raise rs.invalid("Questo testo arriva a ogni modello, anche a quelli cloud: non può contenere password, chiavi o dati "
                         "personali. Quelli su di te vanno nel profilo.")
    return text


def _name(value: Any) -> str:
    if not isinstance(value, str) or len(value.strip()) > MAX_NAME_CHARS or not value.strip().isprintable():
        raise rs.invalid(f"Il nome vuole al più {MAX_NAME_CHARS} caratteri su una riga, o niente.")
    return _checked(value.strip())


def _persona(value: Any) -> str:
    if not isinstance(value, str) or len(value.strip()) > MAX_PERSONA_CHARS:
        raise rs.invalid(f"Il carattere vuole un testo di al più {MAX_PERSONA_CHARS} caratteri, o niente.")
    return _checked(re.sub(r"\n{3,}", "\n\n", value.strip()))


ASSISTANT = rs.Section(id=SECTION_ID, fields=(rs.Field("name", _name, default=""), rs.Field("persona", _persona, default="")))
SECTIONS = (ASSISTANT,)


def current() -> Identity:
    """Se le impostazioni non si leggono, l'assistente senza nome: un turno non si ferma per questo."""
    try:
        resolved = rs.snapshot(SECTION_ID)
        return Identity(str(resolved.value("name") or ""), str(resolved.value("persona") or ""))
    except Exception as e:
        logger.warning(f"Impostazioni dell'assistente non lette, valgono i predefiniti: {e}")
        return Identity()


LANGUAGE = (
    "Language Directive: English is your internal instruction language. ALWAYS detect and respond in the language used by the "
    "user in their message (e.g. if the user writes in Italian, respond in natural and fluent Italian; if in English, respond in "
    "English), unless explicitly instructed otherwise.\n"
)


def opening(stage: str = "") -> str:
    """Le prime righe di un prompt che scrive all'utente. Cambiano solo con le impostazioni: il server dei modelli ne riusa
    l'elaborazione da un turno all'altro. `stage`: la modalità o la fase, tra parentesi."""
    who = current()
    named = f"You are {who.name}, the user's personal assistant" if who.name else "You are the user's personal assistant"
    text = (
        f"{named}{f' ({stage})' if stage else ''}. You help with any subject: everyday questions, study, work, projects, and the "
        "services and data the user connected to you.\n"
        "Stay on the subject of the request. Your tools say what you can act on, not what to talk about: mention the user's "
        "devices, services or projects only when the request is about them or the user's own data makes them relevant.\n"
        f"{LANGUAGE}"
    )
    if who.persona:
        text += f"How the user wants you to be, in their own words:\n{who.persona}\n"
    return text
