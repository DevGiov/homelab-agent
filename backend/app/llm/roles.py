"""Ruoli delle chiamate al modello: ogni chiamata dichiara a quale scopo serve.

Il ruolo finisce nelle metriche (`llm_calls.role`) e, nelle fasi successive, guiderà la scelta del provider
(docs/providers/PROVIDERS_DESIGN.md, sezioni 5.2 e 5.5). Come `tag`, è obbligatorio e senza default.
"""
from typing import Dict

ROUTE = "route"
PLAN = "plan"
SELECT_TOOL = "select_tool"
REWRITE_EXIT = "rewrite_exit"
ANSWER = "answer"
PREFETCH = "prefetch"
SUMMARIZE = "summarize"
CONSOLIDATE = "consolidate"
TITLE = "title"
VISION = "vision"
ROLLBACK = "rollback"
EVAL = "eval"
AUTO_REVIEW = "auto_review"
BRIEF = "brief"
HEARING = "hearing"
GATE = "gate"
EXTRACT = "extract"
SUGGEST = "suggest"
REPAIR = "repair"
WATCH = "watch"

# Ruolo -> cosa fa la chiamata
ROLE_DESCRIPTIONS: Dict[str, str] = {
    ROUTE: "Router della modalità: sceglie come trattare il messaggio",
    PLAN: "Piano e sua revisione",
    SELECT_TOOL: "Scelta del tool a ogni passo del loop",
    REWRITE_EXIT: "Riscrittura pulita degli argomenti di un'uscita, senza dati che la destinazione non può ricevere",
    ANSWER: "Risposta della chat, risposta diretta, sintesi finale, sintesi dopo un'approvazione",
    PREFETCH: "Ricerca web iniziale: la query, anche a partire da un'immagine allegata",
    SUMMARIZE: "Riassunto progressivo della conversazione, letto dai turni successivi",
    CONSOLIDATE: "Estrazione dei fatti, consolidamento della memoria, distillazione delle procedure",
    TITLE: "Titolo della conversazione",
    VISION: "Descrizione di un'immagine",
    ROLLBACK: "Piano di rollback dei passi eseguiti",
    EVAL: "Giudizio nelle valutazioni dei modelli",
    AUTO_REVIEW: "Revisore della modalità auto: approva, rifiuta o chiede all'utente una richiesta di approvazione",
    BRIEF: "Riscrittura di una richiesta grezza in una completa, che l'utente legge prima di inviarla",
    HEARING: "Controllo di ciò che si è sentito a voce: parole sbagliate, rumori, frasi a metà",
    GATE: "Filtro della percezione: se ciò che un dispositivo ha colto vale la pena (solo locale; uno piccolo lascia passare più rumore)",
    EXTRACT: "Estrazione della percezione: le proposte da un episodio ascoltato (solo locale)",
    SUGGEST: "Ricerca dei progetti tra gli appunti: quali stanno insieme (solo locale)",
    REPAIR: "Correzione delle frasi di una risposta con caratteri di un'altra scrittura",
    WATCH: "Avvisi: se una voce trovata soddisfa la condizione a parole (solo locale, solo il modello già caricato)",
}

VALID_ROLES = frozenset(ROLE_DESCRIPTIONS)


def check_role(role: str) -> str:
    """Il ruolo se è noto, altrimenti ValueError."""
    if role not in VALID_ROLES:
        raise ValueError(f"Ruolo LLM sconosciuto: {role!r} (validi: {', '.join(sorted(VALID_ROLES))})")
    return role
