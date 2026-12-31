"""Un viaggio messo in calendario o mandato sul telefono (docs/maps/TRIP_CARD_CONTRACT.md, 7). Titolo, orari e tappe li legge il
codice da Horizon in quel momento: né la pagina né il modello li ricopiano. I nomi dei luoghi li scrivono altri: solo testo."""
import hashlib
import sqlite3
import threading
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from app.calendar import db as calendar_db
from app.channels.base import Action
from app.security.flows import Label
from app.trips import horizon
from app.trips.horizon import Trip, TripStop

# Quante tappe intermedie accetta un link di Google Maps: nell'app, e nel browser di un telefono
# (https://developers.google.com/maps/documentation/urls/get-started)
MAPS_WAYPOINTS = 9
MAPS_WAYPOINTS_IN_BROWSER = 3
MAPS_MODES = {"car": "driving", "bike": "bicycling", "foot": "walking"}
MODES = {"car": "in auto", "bike": "in bici", "foot": "a piedi"}
MAX_NAME = 100
PHONE_CHANNEL = "telegram"
# Un viaggio dice dove va una persona, e quando
LABEL = Label.PRIVATE

_DAYS = "lunedì martedì mercoledì giovedì venerdì sabato domenica".split()
_MONTHS = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()


class NoDeparture(horizon.TripError):
    status, code, message = 409, "no_departure", "Manca l'ora di partenza: scrivi in chat quando parti, poi riprova."


class CalendarFailed(horizon.TripError):
    status, code, message = 502, "calendar_failed", "Il calendario non ha salvato l'evento: riprova."


class NotConnected(horizon.TripError):
    status, code, message = 409, "not_connected", "Telegram non è collegato: si collega da Impostazioni > Canali."


class NoChat(horizon.TripError):
    status, code, message = 409, "no_chat", "Telegram non sa in quale chat scriverti: apri il bot, scrivigli /start e riprova."


class NotAllowed(horizon.TripError):
    status, code, message = 409, "not_allowed", "Telegram qui non può ricevere un viaggio."


class NotSent(horizon.TripError):
    status, code, message = 502, "not_sent", "Telegram non ha ricevuto il messaggio: riprova tra poco."


# --- In parole --------------------------------------------------------------------------------------

def _name(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_NAME else text[:MAX_NAME - 1].rstrip() + "…"


def _duration(seconds: float) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{minutes} min" if not hours else f"{hours} h {minutes} min" if minutes else f"{hours} h"


def _distance(meters: float) -> str:
    if meters < 1000:
        return f"{round(meters / 10) * 10} m"
    return f"{meters / 1000:.1f} km".replace(".0 ", " ").replace(".", ",") if meters < 10_000 else f"{round(meters / 1000)} km"


def _at(value: Optional[str]) -> Optional[datetime]:
    """L'ora del posto, con il suo scarto da UTC."""
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        raise horizon.Unavailable from None


def _day(day: date) -> str:
    return f"{_DAYS[day.weekday()]} {day.day} {_MONTHS[day.month - 1]}"


def _clock(at: datetime, day: Optional[date]) -> str:
    """L'ora, con il giorno se non è `day`."""
    return f"{at:%H:%M}" if at.date() == day else f"{_day(at.date())}, {at:%H:%M}"


def _stop_line(stop: TripStop, first: bool, last: bool, day: Optional[date]) -> str:
    arrive, leave = _at(stop.arrive), _at(stop.leave)
    if first:
        times, what = [leave], "partenza"
    elif last:
        times, what = [arrive], "arrivo"
    else:
        times = [arrive, leave if leave != arrive else None]
        what = f"{'pausa' if stop.rest else 'sosta'} di {_duration(stop.minutes * 60)}" if stop.minutes else ""
        if stop.rest and stop.hours:
            what = ", ".join(filter(None, (what, _name(stop.hours))))
    shown = "–".join(_clock(t, day if i == 0 else times[0].date()) for i, t in enumerate(times) if t)
    return f"• {shown + ' ' if shown else ''}{_name(stop.name)}{f' ({what})' if what else ''}"


def _stop_lines(trip: Trip) -> List[str]:
    leave = _at(trip.stops[0].leave)
    day = leave.date() if leave else None
    last = len(trip.stops) - 1
    return [_stop_line(stop, i == 0, i == last, day) for i, stop in enumerate(trip.stops)]


def _total(trip: Trip) -> str:
    text = " ".join(filter(None, (_distance(trip.meters), MODES.get(trip.mode)))) + f", {_duration(trip.seconds)}"
    return text + (f" ({_duration(trip.seconds + trip.stopped_seconds)} con le soste)" if trip.stopped_seconds else "")


def _warnings(trip: Trip) -> List[str]:
    lines = ["Tempi senza il traffico."]
    if trip.late:
        lines.append("Partendo a quell'ora arrivi dopo l'orario che hai chiesto.")
    lines += [f"Controlla che sia il posto giusto: {_name(s.name)} ({_name(s.unsure)})." for s in trip.stops if s.unsure]
    return lines + [_name(note) for note in trip.break_notes or []]


# --- Calendario -------------------------------------------------------------------------------------

_calendar_lock = threading.Lock()


def event_uid(trip_id: str) -> str:
    """L'evento di un viaggio è sempre lo stesso. Il suo id si vede negli indirizzi e nei log, e da lì non si torna al viaggio."""
    return f"trip_{hashlib.sha256(trip_id.encode()).hexdigest()[:24]}"


def _event(trip: Trip) -> Dict[str, Any]:
    start, end = _at(trip.stops[0].leave), _at(trip.stops[-1].arrive)
    if start is None or end is None:
        raise NoDeparture
    # Il calendario tiene l'ora locale senza fuso
    dtstart, dtend = (t.astimezone().replace(tzinfo=None) for t in (start, end))
    if dtend <= dtstart:  # la notte in cui l'orologio torna indietro
        dtend = dtstart + max(end - start, timedelta(minutes=1))
    text = [*_stop_lines(trip), "", _total(trip) + ".", *_warnings(trip)]
    if link := horizon.page(trip.id):
        text += ["", link]
    return {"summary": _name(trip.title), "description": "\n".join(text), "location": _name(trip.stops[-1].name),
            "dtstart": dtstart.isoformat(), "dtend": dtend.isoformat(), "all_day": False, "status": "confirmed"}


def to_calendar(trip: Trip) -> Dict[str, Any]:
    """`{status: created | updated, uid, start}`. Un evento per viaggio: la seconda volta si aggiorna quello, e restano il
    calendario, l'etichetta e il promemoria scelti dall'utente."""
    event, uid = _event(trip), event_uid(trip.id)
    try:
        with _calendar_lock:
            updated = calendar_db.update_event(uid, event)
            if updated is None:
                calendar_db.save_event({**event, "uid": uid, "category": "flight", "source_type": "trip"})
    except sqlite3.Error:
        raise CalendarFailed from None
    return {"status": "updated" if updated else "created", "uid": uid, "start": event["dtstart"]}


# --- Telefono ---------------------------------------------------------------------------------------

def maps_link(trip: Trip) -> Tuple[str, List[str]]:
    """Il link che apre il percorso in Google Maps, con le sole coordinate, e i nomi delle tappe che non ci stanno: prima si
    tolgono le pause trovate da Horizon, poi le ultime tappe."""
    between = trip.stops[1:-1]
    kept = sorted(range(len(between)), key=lambda i: (bool(between[i].rest), i))[:MAPS_WAYPOINTS]
    point = lambda s: f"{s.lat:.6f},{s.lon:.6f}"  # noqa: E731
    query = {"api": "1", "origin": point(trip.stops[0]), "destination": point(trip.stops[-1])}
    if kept:
        query["waypoints"] = "|".join(point(between[i]) for i in sorted(kept))
    if trip.mode in MAPS_MODES:
        query["travelmode"] = MAPS_MODES[trip.mode]
    left_out = [_name(s.name) for i, s in enumerate(between) if i not in kept]
    return f"https://www.google.com/maps/dir/?{urlencode(query)}", left_out


def phone_message(trip: Trip) -> Tuple[str, List[Action]]:
    leave, arrive = _at(trip.stops[0].leave), _at(trip.stops[-1].arrive)
    lines = [_name(trip.title)]
    if leave and arrive:
        lines.append(f"Partenza {_day(leave.date())}, {leave:%H:%M} · arrivo {_clock(arrive, leave.date())}")
    link, left_out = maps_link(trip)
    lines += [_total(trip), "", *_stop_lines(trip), "", *_warnings(trip)]
    if left_out:
        lines.append(f"In Google Maps non ci stanno più di {MAPS_WAYPOINTS} tappe: restano fuori {', '.join(left_out)}.")
    if len(trip.stops) - 2 > MAPS_WAYPOINTS_IN_BROWSER:
        lines.append(f"Google Maps va aperto nell'app: nel browser del telefono tiene solo {MAPS_WAYPOINTS_IN_BROWSER} tappe.")
    if trip.attribution:
        lines.append(f"Strade: {_name(trip.attribution)}")
    actions = [Action("link", "Apri in Google Maps", url=link)]
    if page := horizon.page(trip.id):
        actions.append(Action("link", "Apri il viaggio", url=page))
    return "\n".join(lines), actions


_NOT_DELIVERED = {e.code: e for e in (NotConnected, NoChat, NotAllowed, NotSent)}


def phone_problem() -> Optional[horizon.TripError]:
    """Perché adesso un messaggio non può partire, prima di chiedere una conferma inutile."""
    from app.channels.hub import get_hub  # il hub importa l'agente, che importa i registry

    channel = get_hub().get(PHONE_CHANNEL)
    return NotConnected() if channel is None else None if channel.owner_chat() else NoChat()


def to_phone(trip: Trip, *, recorded: bool = False) -> None:
    """Manda il viaggio nella chat dell'utente. Lo ha scelto una persona per questo messaggio: con il pulsante della scheda, o
    approvando la richiesta dell'agente (`recorded`: allora l'uscita è già nell'audit)."""
    from app.channels.hub import NotDelivered, get_hub

    text, actions = phone_message(trip)
    try:
        get_hub().send_chosen(PHONE_CHANNEL, text, LABEL, actions, what="viaggio", recorded=recorded)
    except NotDelivered as e:
        raise _NOT_DELIVERED[e.code] from None
