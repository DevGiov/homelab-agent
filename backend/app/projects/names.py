"""Le regole dei nomi dei progetti (docs/tasks/T4A_CONTRACT.md, punto 1.2). Le applica il runner; il backend le ripete prima
di mettere uno slug o un percorso in un indirizzo, così nessun valore può cambiare la route che chiama.
"""
import re
from typing import Optional

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
EXTENSIONS = (".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv")
MAX_SEGMENTS = 6

# Le fasi, nell'ordine, e le loro etichette per l'utente
PHASES = ("draft", "research", "context", "plan", "approved", "running", "verify", "done")
PHASE_LABELS = {"draft": "Bozza", "research": "Ricerca", "context": "Contesto", "plan": "Piano", "approved": "Approvato",
                "running": "In esecuzione", "verify": "Verifica", "done": "Fatto"}
# Le fasi dove può andare il tool dell'agente: `approved` la dà solo l'utente, `running` e `done` non si impostano a mano
AGENT_PHASES = ("draft", "research", "context", "plan", "verify")


def slug_problem(slug: object) -> Optional[str]:
    """Il motivo per cui `slug` non va bene, o None."""
    if not isinstance(slug, str) or not SLUG.match(slug):
        return "Lo slug vuole da 2 a 63 caratteri: minuscole, cifre e '-', e non comincia con '-'."
    return None


def path_problem(path: object) -> Optional[str]:
    """Il motivo per cui `path` non è un percorso di file ammesso (relativo alla cartella del progetto), o None."""
    if not isinstance(path, str) or not path or path != path.strip():
        return "Il percorso del file è vuoto."
    segments = path.split("/")
    if len(segments) > MAX_SEGMENTS:
        return f"Il percorso ha al massimo {MAX_SEGMENTS} livelli."
    if any(not SEGMENT.match(s) for s in segments):
        return ("Il percorso ammette lettere, cifre, '_', '.', '-' e '/', senza nomi nascosti (che cominciano con '.') "
                "né '..'.")
    if not segments[-1].lower().endswith(EXTENSIONS):
        return f"Il file deve finire con una di queste estensioni: {', '.join(EXTENSIONS)}."
    if segments[-1].lower() == "agents.md":
        return "AGENTS.md non si scrive da qui."
    return None
