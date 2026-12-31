"""Il livello di ragionamento di ogni fase del turno (docs/reasoning/REASONING_EFFORT_DESIGN.md, sezioni 3 e 9).

livello(fase) = livello di partenza della modalità (app.agent.mode_policy) + difficoltà + scelta dell'utente
                + correzione del turno, entro il minimo e il massimo della fase.

- La difficoltà la decide il router (`easy` −1, `normal` 0, `hard` +1); senza decisione vale `normal`.
- La scelta dell'utente si somma alla difficoltà e pesa di più: `low` −1, `auto` 0, `high` +1, `max` +2. `off` spegne
  tutte le fasi (i modelli che ragionano sempre restano al loro minimo).
- Correzioni: la sintesi sale di uno quando i tool hanno restituito molto; la scelta dei tool sale di uno dopo un passo
  fallito e resta così fino alla fine del turno. Il livello è la prima riga del prompt di Qwen4: cambiarlo a ogni passo
  costerebbe la rielaborazione dell'intero prompt (sezione 9).

Le chiamate di servizio (router, riassunti, titoli, revisore, ...) non ragionano, salvo il livello che la
configurazione dà al loro ruolo (`REASONING_SERVICE_LEVELS`, per esempio `auto_review=low`).
"""
from dataclasses import asdict, dataclass
from typing import Any, Dict, Literal, Mapping, Optional

from app.agent.mode_policy import get_mode_policy
from app.llm import roles
from app.llm.reasoning import LEVELS, Level, shift

Difficulty = Literal["easy", "normal", "hard"]
Choice = Literal["auto", "off", "low", "high", "max"]

DIFFICULTIES = ("easy", "normal", "hard")
CHOICES = ("auto", "off", "low", "high", "max")
DIFFICULTY_SHIFT: Dict[str, int] = {"easy": -1, "normal": 0, "hard": 1}
CHOICE_SHIFT: Dict[str, int] = {"low": -1, "auto": 0, "high": 1, "max": 2}

# Sotto `low` la risposta e la scelta dei tool peggiorano (Qwen4 senza ragionamento sbaglia anche conti semplici,
# REASONING_RESEARCH.md, sezione 8): la difficoltà e la scelta "Basso" non scendono oltre
FLOOR: Level = "low"
CEILING: Level = "max"
# I tool hanno restituito "molto": oltre questi token stimati, o almeno questi risultati, la sintesi sale di un livello
LARGE_RESULTS_TOKENS = 6000
LARGE_RESULTS_COUNT = 4
# Il livello di partenza della descrizione di un'immagine (tool di visione), uguale in ogni modalità
VISION_BASE: Level = "medium"

# Le chiamate che servono il turno ma non rispondono all'utente: spente salvo configurazione
SERVICE_ROLES = frozenset({roles.ROUTE, roles.PREFETCH, roles.SUMMARIZE, roles.CONSOLIDATE, roles.TITLE,
                           roles.REWRITE_EXIT, roles.AUTO_REVIEW, roles.ROLLBACK, roles.PLAN, roles.BRIEF, roles.HEARING,
                           roles.GATE, roles.EXTRACT, roles.SUGGEST, roles.WATCH})


def valid_difficulty(value: Any) -> Optional[str]:
    """La difficoltà dichiarata dal router se è una delle tre, altrimenti None (nessuna decisione: vale `normal`)."""
    text = value.lower().strip() if isinstance(value, str) else ""
    return text if text in DIFFICULTIES else None


def valid_choice(value: Any) -> str:
    """La scelta dell'utente se è valida, altrimenti `auto`."""
    text = value.lower().strip() if isinstance(value, str) else ""
    return text if text in CHOICES else "auto"


def large_results(observations: int, chars: int) -> bool:
    """Se i risultati dei tool del turno sono tanti da meritare una sintesi più ragionata."""
    return observations >= LARGE_RESULTS_COUNT or chars // 4 >= LARGE_RESULTS_TOKENS


@dataclass(frozen=True)
class TurnReasoning:
    """Gli ingressi del turno: modalità, difficoltà del router (None = non decisa) e scelta dell'utente."""

    mode: str = "chat"
    difficulty: Optional[str] = None
    choice: str = "auto"

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "TurnReasoning":
        data = data or {}
        return cls(mode=str(data.get("mode") or "chat"), difficulty=valid_difficulty(data.get("difficulty")),
                   choice=valid_choice(data.get("choice")))

    @classmethod
    def from_state(cls, state: Mapping[str, Any], mode: Optional[str] = None) -> "TurnReasoning":
        """Dallo stato del grafo: la modalità del nodo, la difficoltà del router e la scelta della richiesta."""
        return cls(mode=mode or str(state.get("mode") or "chat"), difficulty=valid_difficulty(state.get("difficulty")),
                   choice=valid_choice(state.get("reasoning_effort")))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def offset(self) -> int:
        """Lo spostamento comune a ogni fase: difficoltà più scelta dell'utente."""
        return DIFFICULTY_SHIFT.get(self.difficulty or "normal", 0) + CHOICE_SHIFT.get(self.choice, 0)

    def _level(self, base: Level, extra: int = 0) -> Level:
        if self.choice == "off" or base == "off":
            return "off"
        return shift(base, self.offset + extra, FLOOR, CEILING)

    def answer(self, large: bool = False) -> Level:
        """Risposta diretta o sintesi; `large`: i tool hanno restituito molto (+1)."""
        return self._level(get_mode_policy(self.mode).thinking.answer, 1 if large else 0)

    def select(self, raised: bool = False) -> Level:
        """Scelta del tool, fissa per tutto il loop; `raised`: un passo del turno è fallito (+1 fino alla fine)."""
        return self._level(get_mode_policy(self.mode).thinking.select, 1 if raised else 0)

    def plan(self) -> Level:
        """Stesura del piano (modalità plan)."""
        return self._level(get_mode_policy("plan").thinking.plan)

    def vision(self) -> Level:
        """Descrizione di un'immagine."""
        return self._level(VISION_BASE)


def above(level: Level, other: Level) -> bool:
    """Se `level` è più alto di `other` sulla scala."""
    return LEVELS.index(level) > LEVELS.index(other)


def service_level(role: str) -> Level:
    """Il livello di una chiamata di servizio: quello configurato per il suo ruolo, altrimenti `off`."""
    if role not in SERVICE_ROLES:
        return "off"
    return _service_levels().get(role, "off")


def _service_levels() -> Dict[str, Level]:
    """`REASONING_SERVICE_LEVELS`: coppie `ruolo=livello` separate da virgole; quelle non valide si ignorano."""
    from app.core.config import settings

    levels: Dict[str, Level] = {}
    for item in (settings.reasoning_service_levels or "").split(","):
        role, _, level = item.partition("=")
        role, level = role.strip(), level.strip().lower()
        if role in SERVICE_ROLES and level in LEVELS:
            levels[role] = level  # type: ignore[assignment]
    return levels
