from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, Field, WithJsonSchema, field_validator
from pydantic.json_schema import SkipJsonSchema

try:
    import jsonschema
except ImportError:
    jsonschema = None
import logging

logger = logging.getLogger("tool_schemas")

class CleanArguments(BaseModel):
    """Argomenti di una chiamata scritti vedendo solo ciò che la destinazione può ricevere (app.security.flows): la
    richiesta, i messaggi recenti se possono, i risultati scritti da dati che possono."""
    enough_information: bool = Field(description="True se con le informazioni visibili si scrive una chiamata utile, False altrimenti")
    arguments: Annotated[Dict[str, Any], WithJsonSchema({
        "anyOf": [{"type": "object"}, {"type": "null"}],
        "description": "Argomenti per il tool, secondo il suo schema (null se enough_information=false)",
    })] = Field(default_factory=dict)

    @field_validator("arguments", mode="before")
    @classmethod
    def _null_as_empty(cls, v):
        # Il prompt chiede `"arguments": null` quando le informazioni non bastano
        return {} if v is None else v


class ToolSelection(BaseModel):
    """Output strutturato della selezione del tool: decide soltanto se serve un tool e quale. La risposta all'utente non
    è un campo: la scrive una chiamata a parte, in streaming, perché il motore locale non trasmette nulla quando la
    richiesta ha uno schema JSON (ISS-47)."""
    tool_needed: bool = Field(description="True se serve chiamare un tool, False se si può rispondere direttamente o se l'azione è completata")
    tool_name: Optional[str] = Field(default=None, description="Nome esatto del tool dal catalogo, o null se tool_needed=False")
    # Nello schema anche null: è come i modelli esprimono "nessun argomento", e con la grammatica che vieta null
    # LFM2.5 inventava chiavi fittizie ({"niente": null}) che poi fallivano la validazione
    arguments: Annotated[Dict[str, Any], WithJsonSchema({
        "anyOf": [{"type": "object"}, {"type": "null"}],
        "description": "Argomenti per il tool, secondo il suo schema (null se non ne ha)",
    })] = Field(default_factory=dict)
    parallel_calls: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description="Fase 3.3: lista di {tool_name, arguments} per chiamate read-only indipendenti da eseguire in parallelo. Usare SOLO per tool di sola lettura."
    )
    confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="Confidenza nella scelta, da 0 a 1")
    reasoning: str = Field(default="", description="Motivazione o spiegazione interna della decisione (Chain of Thought)")
    # Compilato dal backend con il thinking nativo della chiamata: fuori dallo schema mostrato e imposto al modello
    raw_thinking: SkipJsonSchema[Optional[str]] = None

    @field_validator("arguments", "reasoning", mode="before")
    @classmethod
    def _null_as_empty(cls, v, info):
        # I modelli scrivono spesso `"arguments": null` per i tool senza parametri: è una chiamata valida
        if v is None:
            return {} if info.field_name == "arguments" else ""
        return v

def validate_tool_args(tool_name: str, arguments: dict, tools_catalog: List[dict]) -> Optional[str]:
    """Valida gli argomenti contro lo schema del tool. Ritorna None se ok, altrimenti messaggio di errore."""
    if not tool_name:
        return None
    tool_def = next((t for t in tools_catalog if t["name"] == tool_name), None)
    if not tool_def or not tool_def.get("parameters"):
        return None

    schema = tool_def["parameters"]
    if not isinstance(schema, dict) or "properties" not in schema:
        return None

    if jsonschema is None:
        # Fallback se jsonschema non è installato
        reqs = schema.get("required", [])
        for r in reqs:
            if r not in (arguments or {}):
                return f"Parametro richiesto '{r}' mancante per '{tool_name}'"
        return None

    try:
        jsonschema.validate(instance=arguments or {}, schema=schema)
        return None
    except jsonschema.ValidationError as e:
        # Il messaggio di jsonschema cita gli argomenti: va al modello, nel log resta dove e che cosa non va
        logger.warning(f"Validazione schema fallita per '{tool_name}': {e.validator} in '{'.'.join(map(str, e.schema_path))[:80]}'")
        return f"Validazione schema fallita per '{tool_name}': {e.message}"

