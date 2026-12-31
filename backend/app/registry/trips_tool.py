"""Registry dei viaggi (docs/maps/TRIP_CARD_CONTRACT.md, 7): un viaggio già calcolato va in calendario o sul telefono. Il modello
dà solo l'id, o niente se il viaggio è l'ultimo della conversazione: titolo, tappe e orari li legge il codice da Horizon.

Senza `HORIZON_URL` i due strumenti non ci sono. `trip_to_phone` manda dati privati fuori casa: che cosa esce lo dice
`flows` (`ToolFlow.sends`), e la conferma la dà sempre una persona.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from app.agent.stream_session import current_session_var
from app.memory import chat_modes, thread_store
from app.registry.base import BaseToolRegistry
from app.trips import horizon, share

TO_CALENDAR, TO_PHONE = "trip_to_calendar", "trip_to_phone"

_TRIP_ID = {"type": "string", "description": "`trip_id` from the result of the trip tool. Leave it out if you do not see one: it is "
                                             "then the last trip of this conversation. Never make one up."}
NO_TRIP = "In questa conversazione non c'è un viaggio calcolato: calcolalo prima, o chiedi all'utente quale."
USE_THE_NEW_ONE = "In questo turno hai calcolato un viaggio: passa il suo `trip_id`, che è nel risultato."
NOT_AN_ID = "Questo non è l'id di un viaggio: copialo dal risultato, o lascialo vuoto per l'ultimo della conversazione."
ASK_WHEN = ("Il viaggio non ha un'ora di partenza. Chiedi all'utente quando parte, senza sceglierla tu; poi aggiorna il viaggio con "
            "quell'ora e usa di nuovo questo strumento.")


class TripsRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "trips"

    def get_tools(self) -> List[Dict[str, Any]]:
        if not horizon.configured():
            return []
        parameters = {"type": "object", "properties": {"trip_id": _TRIP_ID}}
        return [{
            "name": TO_CALENDAR,
            "description": "Mette in calendario un viaggio già calcolato con le mappe («mettilo in calendario», «segnami questo "
                           "viaggio»): un evento dalla partenza all'arrivo, con tappe, orari e link. Per un viaggio usa sempre "
                           "questo, non calendar_create_event: gli orari li mette il codice. Se il viaggio è cambiato aggiorna lo "
                           "stesso evento.",
            "parameters": parameters,
        }, {
            "name": TO_PHONE,
            "description": "Manda un viaggio già calcolato con le mappe sul telefono dell'utente, su Telegram («mandamelo sul "
                           "telefono», «inviamelo su Telegram»): tappe, orari e il link per il navigatore. Solo se l'utente lo "
                           "chiede.",
            "parameters": parameters,
        }]

    def cannot_run(self, tool_name: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        problem = share.phone_problem() if tool_name == TO_PHONE else None
        return _error(problem) if problem else None

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name not in (TO_CALENDAR, TO_PHONE):
            return {"error": f"Tool '{tool_name}' non gestito dal registry trips."}
        if not args.get("trip_id") and _planned_now():
            return {"error": USE_THE_NEW_ONE}
        trip_id = trip_of(args)
        if not trip_id:
            return {"error": NO_TRIP}
        if not horizon.TRIP_ID.fullmatch(trip_id):
            return {"error": NOT_AN_ID}
        try:
            trip = _read(trip_id)
            if tool_name == TO_PHONE:
                # Qui si arriva solo dopo l'approvazione, che ha già scritto l'uscita nell'audit
                share.to_phone(trip, recorded=True)
                return {"status": "sent", "message": "Viaggio mandato sul telefono, nella chat di Telegram."}
            done = share.to_calendar(trip)
        except share.NoDeparture as e:
            return {"error": ASK_WHEN, "code": e.code}
        except horizon.TripError as e:
            return _error(e)
        what = "messo in calendario" if done["status"] == "created" else "aggiornato in calendario, nello stesso evento"
        return {**done, "message": f"Viaggio {what}: [Apri nel calendario](#event-{done['uid']})"}


def _error(problem: horizon.TripError) -> Dict[str, Any]:
    return {"error": problem.message, "code": problem.code}


def _read(trip_id: str) -> horizon.Trip:
    """La lettura in un thread suo: chi esegue i tool può avere già un ciclo di eventi."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(horizon.read_trip(trip_id, with_map=False))).result()


def trip_of(args: Dict[str, Any]) -> Optional[str]:
    """L'id dato dal modello, com'è, o quello dell'ultimo viaggio della conversazione."""
    return str(args.get("trip_id") or "").strip() or last_trip(chat_modes.current_conversation())


def _planned_now() -> bool:
    """Il turno in corso ha già calcolato un viaggio, che la conversazione salvata non ha ancora."""
    steps = getattr(current_session_var.get(), "execution_trace", None) or []
    return any(horizon.TRIP_TOOL.search(str(s.get("tool_name") or "")) and s.get("ok") is not False for s in steps)


def last_trip(thread_id: Optional[str]) -> Optional[str]:
    """L'ultimo viaggio calcolato, cambiato o riletto nella conversazione: gli stessi passi che fanno nascere la scheda."""
    for step in reversed(thread_store.recent_steps(thread_id)):
        result = step.get("result", step.get("output"))
        trip_id = result.get("trip_id") if isinstance(result, dict) and not result.get("error") else None
        if horizon.TRIP_TOOL.search(str(step.get("tool_name") or "")) and isinstance(trip_id, str) \
                and horizon.TRIP_ID.fullmatch(trip_id):
            return trip_id
    return None
