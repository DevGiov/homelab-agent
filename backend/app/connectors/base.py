"""Il contratto di un connettore (docs/home/HOME_DESIGN.md, 2).

Un connettore collega un servizio che ha molte cose dentro: ogni cosa è una **risorsa** con uno stato e delle **azioni**.
Descrive ciò che c'è e propone un livello dal tipo che il servizio dichiara; non decide che cosa è permesso: lo dice la
tabella dell'utente (`store`), e la applicano `service` e `guard`.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Protocol, Tuple, Union

FREE, CONFIRM, PRIVATE, PROTECTED = "free", "confirm", "private", "protected"
LEVELS = (FREE, CONFIRM, PRIVATE, PROTECTED)

MAX_NAME_CHARS = 60


class ThingError(Exception):
    """Perché una richiesta su una cosa non si fa. Il testo è per l'utente e per il modello: mai un indirizzo o un token."""


class ConnectorError(ThingError):
    """Il servizio non risponde, rifiuta l'accesso o dà una risposta che non si capisce. Il comando non è partito."""


class OutcomeUnknown(ThingError):
    """Il comando è partito e il servizio non ha confermato: può averlo eseguito."""


@dataclass(frozen=True)
class NumberValue:
    """Un valore numerico, estremi compresi."""
    minimum: float
    maximum: float
    unit: str = ""

    def parse(self, raw: Any) -> float:
        try:
            value = math.nan if isinstance(raw, bool) else float(raw)
        except (TypeError, ValueError):
            value = math.nan
        # `not (...)`: anche NaN, che non sta in nessun intervallo
        if not (self.minimum <= value <= self.maximum):
            raise ThingError(f"Il valore deve essere un numero tra {self.minimum:g} e {self.maximum:g}{self._suffix()}.")
        return value

    def describe(self) -> Dict[str, Any]:
        return {"type": "number", "min": self.minimum, "max": self.maximum, "unit": self.unit}

    def show(self, value: float) -> str:
        return f"{value:g}{self._suffix()}"

    def _suffix(self) -> str:
        return f" {self.unit}" if self.unit else ""


@dataclass(frozen=True)
class ChoiceValue:
    """Uno dei valori elencati dal servizio."""
    options: Tuple[str, ...]

    def parse(self, raw: Any) -> str:
        if raw not in self.options:
            raise ThingError(f"Il valore deve essere uno tra: {', '.join(self.options)}.")
        return raw

    def describe(self) -> Dict[str, Any]:
        return {"type": "choice", "options": list(self.options)}

    def show(self, value: str) -> str:
        return value


@dataclass(frozen=True)
class Action:
    """Un'azione dall'effetto determinato. `toggle` non esiste: cosa fa dipende dallo stato, e chi approva non lo sa.

    `expected`: gli stati che confermano l'effetto. `confirmed_by`: il dettaglio che dopo deve valere quanto il valore.
    Senza nessuno dei due l'effetto non si può verificare, e il risultato lo dice."""
    id: str
    label: str
    value: Optional[Union[NumberValue, ChoiceValue]] = None
    expected: Tuple[str, ...] = ()
    confirmed_by: Optional[str] = None

    def describe(self) -> Dict[str, Any]:
        return {"id": self.id, "label": self.label, "value": self.value.describe() if self.value else None}


@dataclass(frozen=True)
class Reading:
    """Lo stato di una risorsa in un momento. `available` falso: il servizio c'è, la cosa non gli risponde."""
    state: str
    details: Mapping[str, Any] = field(default_factory=dict)
    available: bool = True


@dataclass(frozen=True)
class History:
    """Lo storico di una risorsa: per ogni ora o giorno (l'istante in cui comincia) i suoi numeri. Di un contatore
    `change`, altrimenti `min`, `mean`, `max`."""
    counter: bool
    rows: Tuple[Tuple[datetime, Mapping[str, float]], ...]
    unit: str = ""


@dataclass(frozen=True)
class Resource:
    """Una cosa di un servizio, com'è adesso.

    `identity`: ciò che non cambia se la cosa cambia id o nome (None se il servizio non lo sa). Se l'id resta e l'identità
    cambia, l'id ora indica un'altra cosa. `members`: le risorse su cui agisce chi agisce su questa (un gruppo, una
    scena); None se è una cosa sola. `opaque`: agisce su altre risorse e il servizio non dice quali."""
    id: str
    name: str
    kind: str
    kind_label: str
    proposed: str
    reading: Reading
    area: Optional[str] = None
    actions: Tuple[Action, ...] = ()
    identity: Optional[str] = None
    members: Optional[Tuple[str, ...]] = None
    opaque: bool = False


class Connector(Protocol):
    id: str
    name: str
    # Il tipo dell'integrazione che ne tiene indirizzo e credenziali (app.integrations.manager)
    integration: str

    def configured(self) -> bool: ...

    def owns_mcp_tool(self, tool_name: str) -> bool:
        """Se quel tool è del server MCP di questo stesso servizio (dal nome: un identificatore, non un significato)."""

    def resources(self) -> List[Resource]:
        """Tutte le risorse del servizio, lette adesso."""

    def read(self, resource_id: str) -> Reading: ...

    def history(self, resource_id: str, span: Any) -> History:
        """I numeri della risorsa nel periodo (`history.Period`). `ThingError` se non ne ha."""

    def act(self, resource_id: str, action_id: str, value: Any = None) -> None:
        """Manda il comando. `ConnectorError` se non è partito, `OutcomeUnknown` se non si sa com'è finito."""


def clean_name(text: Any, fallback: str) -> str:
    """Un nome che viene dal servizio, su una riga, senza caratteri di controllo e corto: può contenere di tutto, e finisce
    nella scheda di conferma e nel contesto del modello."""
    name = "".join(c if c.isprintable() else " " for c in str(text or ""))
    name = " ".join(name.split())
    return (name if len(name) <= MAX_NAME_CHARS else name[:MAX_NAME_CHARS - 1].rstrip() + "…") or fallback
