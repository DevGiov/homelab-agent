"""Il filtro: un modello piccolo dice di che cosa parla un'osservazione. Senza categorie si scarta. Se la chiamata non
riesce o la risposta non è valida l'osservazione passa: perderla è peggio che spendere."""
import logging
from dataclasses import dataclass
from typing import Callable, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict

from app.llm import roles
from app.perception import model as llm
from app.perception.contract import Observation, line

logger = logging.getLogger("perception")

CONTEXT_SIZE = 3
MAX_TOKENS = 128

Category = Literal["task", "commitment", "person", "topic", "done", "alert"]

SYSTEM_PROMPT = """Sei il filtro dell'assistente personale dell'utente. Ricevi ciò che un microfono o un dispositivo ha \
colto e dici se vale la pena tenerlo, con le categorie che gli si applicano:
- task: una cosa da fare, una richiesta, qualcosa da comprare o da ricordarsi di fare;
- commitment: una promessa o un impegno preso, un appuntamento, una scadenza;
- person: un'informazione su una persona che l'utente conosce;
- topic: un argomento, un'idea o un'informazione da ricordare, una domanda rimasta aperta;
- done: una cosa fatta o conclusa;
- alert: qualcosa che richiede attenzione subito (un guasto, un pericolo, un'urgenza).
Rispondi con un elenco vuoto solo per ciò che non serve a nessuno: saluti, riempitivi, rumori, chiacchiere senza \
contenuto, pubblicità, televisione e radio. Nel dubbio assegna una categoria.
Giudica solo la frase indicata come ATTUALE: quelle precedenti servono a capirla."""


class Verdict(BaseModel):
    """La risposta del modello. `categories` è obbligatorio e non ammette altri campi: un oggetto sbagliato non è uno
    scarto."""
    model_config = ConfigDict(extra="forbid")

    categories: List[Category]


@dataclass(frozen=True)
class Result:
    passed: bool
    categories: Tuple[str, ...] = ()
    failed: bool = False
    error: str = ""  # il tipo dell'errore, mai il suo messaggio


def classify(observation: Observation, previous: Sequence[Observation] = (), *, model: Optional[str] = None,
             role: str = roles.GATE, aborted: Callable[[], bool] = lambda: False) -> Result:
    """`previous`: le ultime osservazioni prima di questa, dalla stessa origine."""
    before = "\n".join(line(o) for o in list(previous)[-CONTEXT_SIZE:])
    context = f"Frasi precedenti:\n{llm.guarded(before)}\n\n" if before else ""
    prompt = f"{context}ATTUALE:\n{llm.guarded(line(observation))}\n\nQuali categorie ha la frase ATTUALE?"
    try:
        verdict = llm.ask(prompt, SYSTEM_PROMPT, Verdict, role=role, model=model, max_tokens=MAX_TOKENS, aborted=aborted)
    except Exception as e:
        logger.warning(f"Filtro non riuscito ({type(e).__name__}): l'osservazione passa")
        return Result(True, failed=True, error=type(e).__name__)
    if verdict is None:
        logger.warning("Filtro senza risposta valida: l'osservazione passa")
        return Result(True, failed=True, error="invalid_answer")
    categories = tuple(dict.fromkeys(verdict.categories))
    return Result(bool(categories), categories)
