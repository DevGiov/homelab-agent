"""La scelta di un pulsante (docs/mobile/M1_SHOW_UI_CONTRACT.md, 3). Il testo di un pulsante l'ha scritto il modello, forse
copiandolo da una pagina: il client manda solo gli id, il testo lo prende il server dal blocco salvato nella stessa
conversazione, e non conta come parola dell'utente."""
from dataclasses import dataclass
from typing import Any, Dict, List

from app.security import flows

# L'origine delle parole di un pulsante nato da contenuto non attendibile (app.security.provenance)
ORIGIN = "testo di un pulsante"
MESSAGES = {
    "choice_not_found": "Questa scelta non c'è più in questa conversazione.",
    "choice_stale": "La conversazione è andata avanti: la scelta non vale più.",
    "thread_busy": "C'è un turno in corso: la scelta si fa quando finisce.",
}


def detail(code: str) -> Dict[str, str]:
    return {"code": code, "message": MESSAGES[code]}


class ChoiceError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


@dataclass(frozen=True)
class Choice:
    block_id: str
    option_id: str
    label: str
    # Il blocco è nato in un turno con contenuto non attendibile
    untrusted: bool
    # Il livello del messaggio che porta il blocco: il testo del pulsante esce da lì
    level: str

    def saved(self) -> Dict[str, Any]:
        """Ciò che si salva con il messaggio dell'utente."""
        return {"block_id": self.block_id, "option_id": self.option_id, "untrusted": self.untrusted}

    def tag(self) -> flows.Tag:
        return flows.tag_of(self.level, "scelta di un pulsante", untrusted=self.untrusted)


def resolve(rows: List[Dict[str, Any]], block_id: str, option_id: str) -> Choice:
    """`rows`: tutti i messaggi della conversazione, in ordine, come li danno `thread_store.choice_rows` e
    `incognito_store.choice_rows`. 404 se il blocco o l'opzione non ci sono, 409 se dopo il blocco la conversazione è andata
    avanti o è ferma su una richiesta di conferma: un pulsante non conferma niente.

    Non attendibile se lo è il blocco, o qualunque messaggio fino al suo: il turno che l'ha scritto lo aveva nella
    cronologia, e il segno di un turno non passa a quelli dopo (`flows.message_tag`)."""
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        block = next((b for b in row.get("ui_blocks") or [] if b.get("id") == block_id), None)
        if row.get("role") != "assistant" or block is None:
            continue
        label = next((o["label"] for part in block.get("components", []) if part.get("type") == "choice"
                      for o in part["options"] if o["id"] == option_id), None)
        if label is None:
            break
        if index != len(rows) - 1 or row.get("awaiting"):
            raise ChoiceError(409, "choice_stale")
        untrusted = bool(block.get("untrusted")) or any(r.get("untrusted") for r in rows[: index + 1])
        level = min(flows.message_tag(row.get("sensitivity"), "assistant").label, flows.Label.PRIVATE)
        return Choice(block_id, option_id, label, untrusted, level.key)
    raise ChoiceError(404, "choice_not_found")
