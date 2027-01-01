"""Registry 'memory': ricerca nei fatti della memoria a lungo termine, nelle conversazioni passate e nella knowledge base;
proposte di procedure, che entrano in uso solo dopo l'approvazione dell'utente."""
from typing import Any, Dict, List, Optional, Tuple

from app.core.local_time import local_iso
from app.memory import chat_modes, facts, hybrid_search, procedures, thread_store
from app.registry.base import BaseToolRegistry, current_thread_var
from app.security import flows


def _turn_message() -> Optional[Tuple[str, str]]:
    """(conversazione, id) del messaggio a cui il turno sta rispondendo. È già nel contesto: trovato dalla ricerca, il
    modello lo prendeva per uno di un'altra volta. Per un lavoro in background è il messaggio che lo ha chiesto."""
    from app.agent.stream_session import current_session_var  # stream_session arriva qui passando dall'audit log
    from app.tasks import manager, store

    session = current_session_var.get()
    key = current_thread_var.get() or getattr(session, "thread_id", None)
    if not key:
        return None
    if manager.is_task_key(key):
        task = store.get(key[len(manager.KEY_PREFIX):])
        text = task["request"] if task else None
    else:
        text = session.task if session else None
    # Senza il testo del turno non si esclude niente: l'ultimo messaggio potrebbe essere di un'altra volta
    if not text:
        return None
    conversation = chat_modes.conversation_of(key)
    message_id = thread_store.last_user_message_id(conversation, text)
    return (conversation, message_id) if message_id else None


class MemoryRegistry(BaseToolRegistry):
    def __init__(self):
        pass

    @property
    def name(self) -> str:
        return "memory"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "recall_memory",
                "description": (
                    "Cerca nei fatti della memoria a lungo termine (preferenze, abitudini, decisioni, persone, casa e impianti, "
                    "progetti emersi in conversazioni passate), con le entità citate da ogni fatto. "
                    "Usalo quando l'utente fa riferimento a interazioni, decisioni o preferenze precedenti («ti ricordi che…?»). "
                    "Non quando chiede di tenere a mente qualcosa di nuovo («ricordami che voglio…»): quello si scrive con "
                    "note_add, o nel calendario se ha un giorno o un'ora."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Cosa cercare nella memoria (es. 'preferenze container', 'IP allocati la scorsa volta')."
                        },
                        "thread_id": {
                            "type": "string",
                            "description": "Limita ai fatti emersi in questo thread (opzionale)."
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "search_conversations",
                "description": (
                    "Cerca per parole nei messaggi delle conversazioni passate (utente e agente), con un estratto e la data. "
                    "Usalo per ritrovare decisioni, configurazioni, comandi o dettagli discussi in precedenza che non sono "
                    "tra i fatti di recall_memory; cerca con i termini esatti (nomi di servizi, ID dei container, host). "
                    "Non per annotare qualcosa di nuovo (note_add)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Parole da cercare (es. 'nginx CT 125 certificato', 'vzdump retention')."
                        },
                        "thread_id": {
                            "type": "string",
                            "description": "Limita a una conversazione (opzionale)."
                        }
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "propose_procedure",
                "description": (
                    "Propone una procedura da ricordare per le richieste future: una nota su come usare un tool "
                    "(tool_note) o una sequenza di passi riusabile (plan_template). Usalo quando l'utente ti chiede di "
                    "ricordare come si fa qualcosa o una convenzione sull'uso dei tool. La proposta entra in uso solo dopo "
                    "che l'utente la approva nella vista Memoria: dillo all'utente."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": ["tool_note", "plan_template"]},
                        "title": {"type": "string", "description": "Titolo breve (es. 'Riavvio dei servizi su CT 125')."},
                        "content": {"type": "string", "description": "La nota o i passi numerati, con segnaposto per i valori variabili."},
                        "tool_name": {"type": "string", "description": "Per tool_note: nome esatto del tool dal catalogo."}
                    },
                    "required": ["kind", "title", "content"]
                }
            },
            {
                "name": "knowledge_search",
                "description": (
                    "Cerca nei documenti della knowledge base (file .md, .txt, .pdf e foto di documenti caricati dall'utente: "
                    "guide, manuali, appunti, bollette, ricevute). Usa quando la risposta potrebbe trovarsi nei documenti. "
                    "Un passaggio con `read_from_image` è stato letto da una scansione: cita documento e pagina, e per importi, date "
                    "e codici di' che vanno confrontati con l'originale."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Cosa cercare nei documenti (es. 'configurazione nginx', 'procedura backup')."
                        },
                        "k": {
                            "type": "integer",
                            "description": "Numero massimo di risultati (default 5)."
                        }
                    },
                    "required": ["query"]
                }
            }
        ]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name == "knowledge_search":
            return self._knowledge_search(args)
        if tool_name == "search_conversations":
            return self._search_conversations(args)
        if tool_name == "propose_procedure":
            return self._propose_procedure(args)
        if tool_name != "recall_memory":
            return {"error": f"Tool '{tool_name}' non gestito dal registry memory."}

        query = args.get("query", "")
        if not query:
            return {"error": "Parametro 'query' mancante."}
        hits = facts.search_facts(query, k=8, thread_id=args.get("thread_id"))
        if not hits:
            return {"results": [], "note": "Nessun fatto pertinente in memoria."}
        # Come la memoria richiamata all'inizio del turno (SENSITIVITY_DESIGN 9.7): con un provider che non riceve
        # `private` restano fuori i fatti che non può ricevere. Ogni fatto porta la sua etichetta: il tag del risultato
        # è quello dei fatti restituiti (flows.result_tag), non `private` per tutti
        from app.agent.llm_calls import recall_destination  # import locale: llm_calls dipende dal registry
        destination = recall_destination()
        results, withheld = [], 0
        for f in hits:
            tag = flows.memory_item_tag("fatto", f)
            if destination is not None and not flows.can_flow(tag, destination).allowed:
                withheld += 1
                continue
            item = {
                "fact": f["content"],
                "entities": [e["name"] for e in f["entities"]],
                "score": f["score"],
                "thread_id": f["thread_id"],
                "created_at": local_iso(f["created_at"]),
                "sensitivity": tag.label.key,
            }
            # Per la verifica delle uscite (flows.verifiable_result, design 9.9): un fatto nato da contenuto esterno o
            # con un'etichetta scelta dall'utente non lascia verificare il risultato con il suo testo
            if f.get("untrusted"):
                item["untrusted"] = True
            if flows.user_labelled(f):  # anche un'etichetta di prima di W12, senza autore: vale come dell'utente
                item["sensitivity_by"] = flows.USER_LABEL
            results.append(item)
        out: Dict[str, Any] = {"results": results}
        if withheld:
            out["note"] = (f"{withheld} fatti pertinenti esclusi: il provider di questo turno non può riceverli. "
                           "Rispondi con quello che hai, senza inventare.")
        return out

    def _propose_procedure(self, args: Dict[str, Any]) -> Any:
        try:
            procedure_id, created = procedures.propose(
                args.get("kind", ""), args.get("title", ""), args.get("content", ""),
                tool_name=args.get("tool_name"), source="agent", thread_id=chat_modes.current_conversation(),
            )
        except ValueError as e:
            return {"error": str(e)}
        if not created:
            return {"procedure_id": procedure_id, "note": "Esiste già una procedura equivalente: nessuna nuova proposta."}
        return {"procedure_id": procedure_id, "status": "proposed",
                "note": "Proposta salvata: entra in uso quando l'utente la approva in Memoria → Procedure."}

    def _search_conversations(self, args: Dict[str, Any]) -> Any:
        query = args.get("query", "")
        if not query:
            return {"error": "Parametro 'query' mancante."}
        results = hybrid_search.search_messages(query, k=8, thread_id=args.get("thread_id"), exclude=_turn_message())
        if not results:
            return {"results": [], "note": "Nessun messaggio con queste parole nelle conversazioni passate."}
        return {"results": [{**r, "date": local_iso(r["date"])} for r in results]}

    def _knowledge_search(self, args: Dict[str, Any]) -> Any:
        """Ricerca nella knowledge base documentale (Fase 2.3)."""
        from app.memory.knowledge_base import search_knowledge
        query = args.get("query", "")
        k = int(args.get("k", 5))
        if not query:
            return {"error": "Parametro 'query' mancante."}
        results = search_knowledge(query, k=k)
        if not results:
            return {"results": [], "note": "Nessun documento rilevante in KB."}
        return {"results": results}
