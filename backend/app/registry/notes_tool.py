"""Registry degli appunti (docs/tasks/T7_3_CONTRACT.md, punto 2): `note_add` segna un appunto, `note_list` li legge.

`note_add` non chiede conferma, tranne in una chat isolata o in incognito, dove lascia una traccia fuori (`leaves_trace`);
l'appunto prende l'etichetta di chi ha scritto gli argomenti. `note_list` segue le modalità delle chat come gli altri lettori
di dati nati altrove, e a un provider che non può riceverli dice solo quanti sono.
"""
from typing import Any, Dict, List

from app.core.local_time import local_date
from app.devices import origin
from app.memory import chat_modes
from app.notes import service, store
from app.registry.base import BaseToolRegistry
from app.security import flows

ADD, LIST = "note_add", "note_list"
MAX_LISTED = 50


class NotesRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "notes"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": ADD,
            "description": "Segna un appunto: un'idea, un proposito, qualcosa che l'utente vuole fare o su cui tornare. Quando "
                           "chiede di annotarlo o di tenerlo a mente («segnatelo», «appuntati che…», «ricordami che voglio…»): "
                           "«ricordami che» seguito da un proposito, senza un giorno né un'ora, è un appunto da scrivere, non "
                           "qualcosa da cercare in memoria. Con un giorno o un'ora («ricordami domani alle 9 di…») e per "
                           "appuntamenti e scadenze usa il calendario. Non per le domande su ciò che è già stato detto («ti "
                           "ricordi che…?») né per i fatti su di lui (la memoria si riempie da sola).",
            "parameters": {"type": "object", "properties": {
                "text": {"type": "string", "description": "L'appunto in una frase che si capisce da sola, senza la "
                                                          "conversazione."}},
                "required": ["text"]},
        }, {
            "name": LIST,
            "description": "Legge gli appunti aperti dell'utente. Non per ciò che sai di lui (memoria), né per gli impegni "
                           "(calendario) o i progetti (project_list).",
            "parameters": {"type": "object", "properties": {
                "query": {"type": "string", "description": "Parole che l'appunto deve contenere (facoltativo)."}}},
        }]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name == ADD:
            return self._add(args)
        if tool_name == LIST:
            return self._list(args)
        return {"error": f"Tool '{tool_name}' non gestito dal registry notes."}

    def _add(self, args: Dict[str, Any]) -> Dict[str, Any]:
        device = origin.device_var.get()
        source = "device" if device else "telegram" if origin.channel_var.get() == "telegram" else "chat"
        incognito = chat_modes.incognito_turn()
        # Un appunto è dell'utente: mai sotto `internal`, come quello scritto a mano
        tag = flows.join(flows.current_call_tag(), flows.tag_of(flows.Label.INTERNAL, "appunto"))
        try:
            note, created = service.add(args.get("text"), origin=source, tag=tag,
                                        thread_id=None if incognito else chat_modes.current_conversation(),
                                        name=device.get("name") if device else None, isolated=incognito)
        except service.NoteError as e:
            return {"error": e.message, "code": e.code}
        return {"note_id": note["id"], "created": created,
                "message": service.SAVED if created else service.ALREADY_THERE}

    def _list(self, args: Dict[str, Any]) -> Dict[str, Any]:
        from app.agent.llm_calls import recall_destination  # import locale: llm_calls dipende dal registry

        found, _ = store.search("open", str(args.get("query") or "").split())
        destination = recall_destination()
        notes, withheld = [], 0
        for note in found:
            if not service.visible(note):
                continue
            if destination is not None and not flows.can_flow(service.tag(note), destination).allowed:
                withheld += 1
                continue
            item = {"id": note["id"], "text": note["text"], "date": local_date(note["created_at"]), "sensitivity": note["label"]}
            if note["untrusted"]:
                item["untrusted"] = True
            notes.append(item)
        out: Dict[str, Any] = {"notes": notes[:MAX_LISTED], "total": len(notes)}
        remarks = []
        if withheld:
            remarks.append(f"{withheld} appunti esclusi: il provider di questo turno non può riceverli. "
                           "Rispondi con quello che hai, senza inventare.")
        if chat_modes.current().clean:
            remarks.append("Chat pulita: qui si vedono solo gli appunti presi in questa conversazione.")
        if remarks:
            out["note"] = " ".join(remarks)
        return out
