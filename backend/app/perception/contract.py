"""Il contratto delle osservazioni: l'unica cosa che una fonte nuova deve produrre. Le misure sono strette: un campo non
previsto o troppo lungo è un errore, non un taglio."""
import json
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Union
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from app.agent.agent_prompts import TIME_FORMAT

LOCAL_ZONE = ZoneInfo("Europe/Rome")

# Gli identificativi non possono portare testo libero: di un'osservazione scartata restano solo questi
ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
MAX_ID = 64
MAX_BATCH = 100
MAX_TEXT = 2000
MAX_DATA_KEYS = 20
MAX_DATA_CHARS = 2000
MAX_PLACE = 80
MAX_MEDIA = 200

Scalar = Union[StrictBool, StrictInt, StrictFloat, StrictStr, None]
Kind = Literal["speech", "event", "image", "reading", "message"]
Speaker = Literal["user", "other", "unknown"]

_KINDS = {"speech": "parlato", "event": "evento", "image": "immagine", "reading": "misura", "message": "email"}
_SPEAKERS = {"user": "l'utente", "other": "un'altra persona", "unknown": "non riconosciuta"}


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1, max_length=MAX_ID, pattern=ID_PATTERN)
    source_id: str = Field(min_length=1, max_length=MAX_ID, pattern=ID_PATTERN)
    at: AwareDatetime
    until: Optional[AwareDatetime] = None
    kind: Kind
    text: str = Field(default="", max_length=MAX_TEXT)
    data: Dict[str, Scalar] = Field(default_factory=dict, max_length=MAX_DATA_KEYS)
    speaker: Speaker = "unknown"
    place: Optional[str] = Field(default=None, max_length=MAX_PLACE)
    # Riferimento temporaneo a un'immagine, non il contenuto: `data:...;base64,` non passa il formato
    media: Optional[str] = Field(default=None, max_length=MAX_MEDIA, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    # Il dispositivo ha sentito il tasto o la parola di attivazione (conta per il parlato: app.perception.rules)
    requested: StrictBool = False

    @field_validator("data")
    @classmethod
    def _small_data(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        if len(json.dumps(value, ensure_ascii=False)) > MAX_DATA_CHARS:
            raise ValueError(f"'data' supera {MAX_DATA_CHARS} caratteri")
        return value

    @model_validator(mode="after")
    def _in_order(self) -> "Observation":
        if self.until is not None and self.until < self.at:
            raise ValueError("'until' viene prima di 'at'")
        return self


class ObservationBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observations: List[Observation] = Field(min_length=1, max_length=MAX_BATCH)


def normalize(text: str) -> str:
    """Il testo per i confronti: senza differenze di maiuscole, spazi e forma Unicode."""
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def _field(observation: Observation, name: str) -> str:
    return " ".join(str(observation.data.get(name) or "").split())


def body(observation: Observation) -> str:
    """Ciò che l'osservazione dice: le parole, per un evento o una misura i suoi campi, per un messaggio il testo e
    l'oggetto. Su una riga sola."""
    parts = [" ".join(observation.text.split())]
    if observation.kind == "message":
        parts.append(_field(observation, "subject"))
    elif observation.data:
        parts.append(json.dumps(observation.data, ensure_ascii=False, sort_keys=True))
    return " ".join(p for p in parts if p)


def local_time(at: datetime) -> str:
    return at.astimezone(LOCAL_ZONE).strftime(TIME_FORMAT)


def line(observation: Observation) -> str:
    """La riga di un'osservazione in un prompt: quando, che cosa, chi, dove; di un messaggio mittente e oggetto. La fonte
    non c'è."""
    head = [local_time(observation.at), _KINDS[observation.kind]]
    if observation.kind == "message":
        head += [f"da: {_field(observation, 'from')}", f"oggetto: {_field(observation, 'subject')}"]
        return f"({', '.join(head)}) {' '.join(observation.text.split())}"
    if observation.kind == "speech":
        head.append(f"voce: {_SPEAKERS[observation.speaker]}")
    if observation.place:
        head.append(f"stanza: {' '.join(observation.place.split())}")
    return f"({', '.join(head)}) {body(observation)}"
