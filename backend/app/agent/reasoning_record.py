"""Il ragionamento che il turno ha usato davvero, per il messaggio dell'agente (docs/reasoning/REASONING_EFFORT_DESIGN.md,
3.4): difficoltà, scelta dell'utente e, per fase, il livello delle chiamate fatte. Finisce in `metrics["reasoning"]`."""
from typing import Any, Dict, Mapping, Optional

from app.agent.turn_reasoning import TurnReasoning, valid_choice, valid_difficulty
from app.llm import roles

# Le altre chiamate (router, titolo, memoria, ...) servono il turno e non si mostrano
PHASES = {roles.SELECT_TOOL: "select", roles.ANSWER: "answer", roles.PLAN: "plan"}


def outcome(level: Optional[str], sent: Optional[str], tokens: Optional[int]) -> Optional[str]:
    """Come ha ragionato una chiamata, dal livello chiesto e dal controllo inviato: un livello della scala, `off`,
    `min` (ragiona benché chiesto spento), `default` (nessun controllo inviato e il modello ha ragionato lo stesso),
    None se non c'è niente da dire (il modello non ragiona)."""
    if sent in ("off", "none"):
        return "off"
    if sent is None:
        return "default" if tokens else None
    return "min" if level == "off" else level


class ReasoningRecord:
    def __init__(self) -> None:
        self.difficulty: Optional[str] = None
        self.choice = "auto"
        self.known = False  # gli ingressi del turno sono noti: si salvano anche senza chiamate da mostrare
        self.phases: Dict[str, Dict[str, Any]] = {}

    def set_inputs(self, difficulty: Any, choice: Any) -> None:
        self.difficulty, self.choice, self.known = valid_difficulty(difficulty), valid_choice(choice), True

    def turn(self) -> TurnReasoning:
        """Gli ingressi del turno, per un tool che chiama un modello (la modalità non sposta il suo livello)."""
        return TurnReasoning(difficulty=self.difficulty, choice=self.choice)

    def note(self, role: str, level: Optional[str], sent: Optional[str], tokens: Optional[int]) -> None:
        """Una chiamata riuscita. Di una fase vale il livello dell'ultima; `first` è quello della prima, se diverso."""
        phase = PHASES.get(role)
        result = outcome(level, sent, tokens) if phase else None
        if result is None:
            return
        previous = self.phases.get(phase) or {}
        entry: Dict[str, Any] = {"phase": phase, "level": result, "sent": sent, "tokens": previous.get("tokens")}
        if tokens is not None:
            entry["tokens"] = (entry["tokens"] or 0) + tokens
        first = previous.get("first") or previous.get("level")
        if first and first != result:
            entry["first"] = first
        self.phases[phase] = entry

    def snapshot(self) -> Optional[Dict[str, Any]]:
        if not (self.known or self.phases):
            return None
        return {"choice": self.choice, "difficulty": self.difficulty, "phases": [dict(p) for p in list(self.phases.values())]}

    def restore(self, inputs: Optional[Mapping[str, Any]], used: Optional[Mapping[str, Any]]) -> None:
        """Alla ripresa dopo un'approvazione: gli ingressi del turno e le fasi già fatte prima della sospensione."""
        if inputs:
            self.set_inputs(inputs.get("difficulty"), inputs.get("choice"))
        for entry in (used or {}).get("phases") or []:
            self.phases[entry["phase"]] = dict(entry)
