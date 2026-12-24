"""Ciò che la memoria ha preso da una sola conversazione, e come toglierlo quando la si isola dopo
(docs/memory/CHAT_MODES_DESIGN.md, 2).

Sono i fatti, gli episodi e le procedure ancora proposte nati lì. Un fatto (o una proposta) detto anche in una
conversazione non isolata, o riscritto a mano, resta, e resta ciò che l'utente ha già approvato. I fatti che quella
conversazione aveva superato o smentito tornano validi.
"""
import logging
from collections import Counter

from app.memory import episodes, facts, procedures, thread_store, vector_store

logger = logging.getLogger("memory")

# Quante volte è stato chiesto di dimenticare ogni conversazione da quando il processo gira: il consolidamento che stava
# scrivendo se ne accorge e toglie anche ciò che ha scritto dopo (app.agent.memory_consolidation)
_asked: Counter = Counter()


def times_asked(thread_id: str) -> int:
    return _asked[thread_id]


def remembered(thread_id: str) -> int:
    return len(facts.thread_facts(thread_id)) + len(episodes.thread_episodes(thread_id)) + len(procedures.thread_proposals(thread_id))


def forget(thread_id: str) -> int:
    """Toglie ciò che `remembered` conta, indici compresi; restituisce quanti elementi."""
    _asked[thread_id] += 1  # prima di leggere: ciò che si scrive da qui in poi non sfugge
    fact_ids = facts.thread_facts(thread_id)
    # Prima di cancellare: chi li ha sostituiti si riconosce dall'id
    for fact_id in facts.superseded_from(thread_id, fact_ids):
        facts.restore_fact(fact_id)
    removed = sum(1 for fact_id in fact_ids if facts.delete_fact(fact_id))
    removed += sum(1 for episode_id in episodes.thread_episodes(thread_id) if vector_store.delete_memory(episode_id))
    removed += sum(1 for procedure_id in procedures.thread_proposals(thread_id) if procedures.delete(procedure_id))
    # La lettura della conversazione non vale più: se torna normale si rilegge dall'inizio
    thread_store.save_consolidated(thread_id, 0)
    logger.info(f"Memoria: dimenticati {removed} elementi presi dalla conversazione '{thread_id}'")
    return removed
