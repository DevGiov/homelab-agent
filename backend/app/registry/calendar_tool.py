"""Registry per strumenti di gestione Calendario ed Eventi per l'Agent e le Automazioni.

Fornisce:
- calendar_list_calendars: elenca i calendari disponibili
- calendar_list_events: ricerca e visualizza eventi in un intervallo temporale
- calendar_get_event: recupera dettagli di un singolo evento per UID
- calendar_create_event: creazione di eventi con supporto ad alias, durate in linguaggio naturale,
                         batching automatico, deduplicazione intelligente e ancore Markdown cliccabili.
- calendar_update_event: aggiornamento di eventi esistenti
- calendar_delete_event: eliminazione di eventi con tracciamento tombstone
- calendar_check_availability: ricerca deterministica di slot orari liberi
- calendar_list_labels / calendar_create_label / calendar_update_label / calendar_delete_label: etichette degli eventi
- calendar_label_events: mette (o toglie) un'etichetta a molti eventi in una chiamata sola (W20)

Tool interni, non esposti al modello: `calendar_restore_event` ricrea un evento eliminato con lo stesso uid e
`calendar_restore_label` un'etichetta eliminata con i suoi eventi (li usa solo il ritorno indietro, T3_CONTRACT).
"""

import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from app.calendar import db as calendar_db
from app.calendar import labels as calendar_labels
from app.core.local_time import localized
from app.registry.base import BaseToolRegistry

logger = logging.getLogger("registry.calendar")

# calendar_list_events per il modello (W20): pochi campi per evento e una pagina alla volta. L'API REST della UI non cambia
LIST_LIMIT_DEFAULT = 200
LIST_LIMIT_MAX = 500
DESCRIPTION_MAX = 120
# Il ciclo dell'agente taglia i risultati di un turno a TRUNCATION_LIMIT (40.000 caratteri) e il modello prende un
# elenco tagliato per incompleto: la lista si ferma prima, con `truncated`, invece di farsi tagliare
LIST_CHAR_BUDGET = 28000
# calendar_label_events: eventi per chiamata
LABEL_EVENTS_MAX = 500
UNKNOWN_IDS_SHOWN = 20


def _local_time(value: Any) -> Any:
    """L'inizio o la fine di un evento come li scrive il calendario: ora locale senza fuso. Un istante con il fuso (scritto
    con `Z` o con lo scarto) si converte; il resto resta com'è."""
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) and len(value) > 10 else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        return value
    return parsed.astimezone().replace(tzinfo=None).isoformat()


def compact_event(ev: Dict[str, Any]) -> Dict[str, Any]:
    """L'evento come lo legge il modello: senza colori, id doppi, campi di sincronizzazione. I campi vuoti mancano."""
    out: Dict[str, Any] = {"uid": ev["uid"], "summary": ev.get("summary"), "start": _local_time(ev.get("dtstart")),
                           "end": _local_time(ev.get("dtend")), "all_day": bool(ev.get("all_day"))}
    if ev.get("location"):
        out["location"] = ev["location"]
    label = ev.get("label")
    if label and label.get("name"):
        out["label"] = label["name"]
    out["calendar"] = ev.get("calendar_name")
    if ev.get("status") and ev["status"] != "confirmed":
        out["status"] = ev["status"]
    if ev.get("rrule"):
        out["recurring"] = True
    description = " ".join(str(ev.get("description") or "").split())
    if description:
        out["description"] = description if len(description) <= DESCRIPTION_MAX else description[:DESCRIPTION_MAX - 1] + "…"
    return out


def _normalize_iso_datetime(dt_str: str, default_date: Optional[date] = None) -> str:
    """Normalizza stringhe di data/ora in formato ISO-8601 YYYY-MM-DDTHH:MM:SS."""
    if not dt_str:
        return datetime.now().strftime("%Y-%m-%dT%H:%M:00")

    s = dt_str.strip()

    # Se è solo un orario HH:MM o HH:MM:SS
    if re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", s):
        ref_d = default_date or date.today()
        parts = s.split(":")
        hh = int(parts[0])
        mm = int(parts[1])
        ss = int(parts[2]) if len(parts) > 2 else 0
        return datetime(ref_d.year, ref_d.month, ref_d.day, hh, mm, ss).isoformat()

    # Se contiene ' ' al posto di 'T'
    if " " in s and "T" not in s:
        s = s.replace(" ", "T")

    # Rimuovi millisecondi o suffissi complessi se presenti
    return s


class CalendarRegistry(BaseToolRegistry):
    """Tool Registry per operazioni sul calendario locale e sincronizzato."""

    @property
    def name(self) -> str:
        return "calendar"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "calendar_list_calendars",
                "description": "Elenca i calendari (ID, nome, colore, sorgente, conteggio eventi) e le etichette (nome, colore; le gestisci con calendar_list_labels e gli altri calendar_*_label).",
                "parameters": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "calendar_list_events",
                "description": "Recupera gli eventi in un intervallo (campi essenziali, al massimo 'limit' per volta: se 'truncated' restringi le date o usa 'offset'). Filtri opzionali per categoria o testo.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "start_date": {
                            "type": "string",
                            "description": "Data/ora di inizio intervallo (ISO-8601 es. '2026-09-24' o '2026-09-24T00:00:00'). Se omesso, default a oggi.",
                        },
                        "end_date": {
                            "type": "string",
                            "description": "Data/ora di fine intervallo (ISO-8601 es. '2026-10-01' o '2026-10-01T23:59:59'). Se omesso, default a +7 giorni.",
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "ID del calendario specifico da cui filtrare gli eventi (opzionale).",
                        },
                        "category": {
                            "type": "string",
                            "description": "Categoria evento (es. 'meeting', 'personal', 'home', 'flight', 'reminder').",
                        },
                        "query": {
                            "type": "string",
                            "description": "Termine di ricerca nel titolo, descrizione o luogo dell'evento.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": f"Numero massimo di eventi da restituire (default {LIST_LIMIT_DEFAULT}, massimo {LIST_LIMIT_MAX}).",
                            "default": LIST_LIMIT_DEFAULT,
                        },
                        "offset": {
                            "type": "integer",
                            "description": "Eventi da saltare, per leggere la pagina successiva (default 0).",
                            "default": 0,
                        },
                    },
                },
            },
            {
                "name": "calendar_get_event",
                "description": "Recupera i dettagli completi di un singolo evento specificando il suo identificatore univoco UID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "event_id": {
                            "type": "string",
                            "description": "UID dell'evento da recuperare.",
                        },
                    },
                    "required": ["event_id"],
                },
            },
            {
                "name": "calendar_create_event",
                "description": "Crea uno o più eventi nel calendario con deduplicazione automatica e supporto a durate ed orari. Restituisce link Markdown cliccabile all'evento.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "summary": {
                            "type": "string",
                            "description": "Titolo o riepilogo dell'evento (es. 'Riunione con Mario', 'Cambio gomme').",
                        },
                        "start_time": {
                            "type": "string",
                            "description": "Data e ora di inizio (ISO-8601, es. '2026-09-24T15:00:00'). Accetta anche alias 'dtstart' o 'when'.",
                        },
                        "end_time": {
                            "type": "string",
                            "description": "Data e ora di fine (ISO-8601, es. '2026-09-24T16:00:00'). Se omesso, viene calcolato dalla durata.",
                        },
                        "duration": {
                            "type": "string",
                            "description": "Durata dell'evento (es. '30m', '1h', '1h30m'). Default 1 ora se non specificato né end_time.",
                        },
                        "location": {
                            "type": "string",
                            "description": "Luogo fisico o link a meeting virtuale (es. Google Meet, Zoom, Microsoft Teams).",
                        },
                        "description": {
                            "type": "string",
                            "description": "Note, ordine del giorno, PIN o dettagli aggiuntivi dell'evento.",
                        },
                        "category": {
                            "type": "string",
                            "description": "Categoria dell'evento (default 'meeting'). Opzioni: 'meeting', 'personal', 'home' (casa e impianti), 'flight', 'reminder'.",
                            "default": "meeting",
                        },
                        "label": {
                            "type": "string",
                            "description": "Nome di un'etichetta esistente (colore dell'evento), senza badare alle maiuscole. Si crea con calendar_create_label.",
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "ID del calendario in cui creare l'evento. Se omesso, usa il calendario predefinito.",
                        },
                        "all_day": {
                            "type": "boolean",
                            "description": "Se True indica un evento che dura l'intera giornata (es. compleanni, ferie).",
                            "default": False,
                        },
                        "reminder_minutes": {
                            "type": "integer",
                            "description": "Minuti di anticipo per la notifica o promemoria (es. 15, 60).",
                        },
                        "events": {
                            "type": "array",
                            "description": "Lista di eventi multipli da creare in batch (supporta output massivo da email o estrazioni complesse).",
                            "items": {"type": "object"},
                        },
                    },
                },
            },
            {
                "name": "calendar_update_event",
                "description": "Modifica un evento esistente specificandone l'UID e i campi da aggiornare.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "event_id": {
                            "type": "string",
                            "description": "UID dell'evento da modificare.",
                        },
                        "summary": {"type": "string", "description": "Nuovo titolo dell'evento"},
                        "start_time": {"type": "string", "description": "Nuova data/ora di inizio"},
                        "end_time": {"type": "string", "description": "Nuova data/ora di fine"},
                        "location": {"type": "string", "description": "Nuovo luogo o link virtuale"},
                        "description": {"type": "string", "description": "Nuova descrizione o note"},
                        "category": {"type": "string", "description": "Nuova categoria"},
                        "label": {"type": "string", "description": "Nome di un'etichetta esistente; stringa vuota per toglierla. Molti eventi: calendar_label_events"},
                        "status": {"type": "string", "description": "Stato ('confirmed', 'tentative', 'cancelled')"},
                    },
                    "required": ["event_id"],
                },
            },
            {
                "name": "calendar_delete_event",
                "description": "Elimina un evento dal calendario dato il suo UID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "event_id": {
                            "type": "string",
                            "description": "UID dell'evento da eliminare.",
                        },
                    },
                    "required": ["event_id"],
                },
            },
            {
                "name": "calendar_check_availability",
                "description": "Verifica gli slot orari liberi disponibili per una determinata giornata lavorativa per pianificare nuove call o impegni.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Data da verificare in formato 'YYYY-MM-DD' (default a oggi se omessa).",
                        },
                        "duration_minutes": {
                            "type": "integer",
                            "description": "Durata minima desiderata per lo slot in minuti (default 30 min).",
                            "default": 30,
                        },
                        "start_hour": {
                            "type": "integer",
                            "description": "Ora inizio orario di lavoro (default 9 = 09:00).",
                            "default": 9,
                        },
                        "end_hour": {
                            "type": "integer",
                            "description": "Ora fine orario di lavoro (default 18 = 18:00).",
                            "default": 18,
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "Filtra la disponibilità su uno specifico calendario (opzionale).",
                        },
                    },
                },
            },
            {
                "name": "calendar_create_calendar",
                "description": "Crea un nuovo calendario (es. 'Lavoro', 'Palestra', 'Famiglia') specificando nome, colore esadecimale e descrizione.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Nome del nuovo calendario.",
                        },
                        "color": {
                            "type": "string",
                            "description": "Colore esadecimale (es. '#10b981', '#f59e0b', '#3b82f6'). Default '#3b82f6'.",
                        },
                        "description": {
                            "type": "string",
                            "description": "Descrizione facoltativa dello scopo del calendario.",
                        },
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "calendar_update_calendar",
                "description": "Modifica o rinomina un calendario esistente (nome, colore o visibilità).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "calendar_id": {
                            "type": "string",
                            "description": "ID o nome del calendario da modificare.",
                        },
                        "name": {
                            "type": "string",
                            "description": "Nuovo nome del calendario (opzionale).",
                        },
                        "color": {
                            "type": "string",
                            "description": "Nuovo colore esadecimale (opzionale).",
                        },
                        "is_visible": {
                            "type": "boolean",
                            "description": "Visibilità del calendario (opzionale).",
                        },
                    },
                    "required": ["calendar_id"],
                },
            },
            {
                "name": "calendar_delete_calendar",
                "description": "Elimina un calendario e tutti i suoi eventi associati.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "calendar_id": {
                            "type": "string",
                            "description": "ID o nome del calendario da eliminare.",
                        },
                    },
                    "required": ["calendar_id"],
                },
            },
            {
                "name": "calendar_list_labels",
                "description": "Elenca le etichette degli eventi (nome, colore, numero di eventi) e le chiavi dei colori ammessi.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "calendar_create_label",
                "description": "Crea un'etichetta con un colore della tavolozza (chiave o nome, es. 'blue', 'Rosso'). Poi si assegna con calendar_label_events.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": f"Nome dell'etichetta (massimo {calendar_labels.LABEL_NAME_MAX} caratteri, unico senza badare alle maiuscole)."},
                        "color": {"type": "string", "description": "Colore: chiave o nome della tavolozza (default blue)."},
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "calendar_update_label",
                "description": "Rinomina o ricolora un'etichetta esistente (la riconosce per nome, senza badare alle maiuscole).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "Nome attuale dell'etichetta."},
                        "name": {"type": "string", "description": "Nuovo nome (opzionale)."},
                        "color": {"type": "string", "description": "Nuovo colore: chiave o nome della tavolozza (opzionale)."},
                    },
                    "required": ["label"],
                },
            },
            {
                "name": "calendar_delete_label",
                "description": "Elimina un'etichetta per nome; i suoi eventi restano, senza etichetta.",
                "parameters": {
                    "type": "object",
                    "properties": {"label": {"type": "string", "description": "Nome dell'etichetta da eliminare."}},
                    "required": ["label"],
                },
            },
            {
                "name": "calendar_label_events",
                "description": f"Mette un'etichetta a molti eventi in una chiamata (al massimo {LABEL_EVENTS_MAX} uid); label vuota la toglie. Meglio di un calendar_update_event per evento.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "Nome di un'etichetta esistente; stringa vuota per toglierla agli eventi."},
                        "event_ids": {"type": "array", "items": {"type": "string"}, "description": "UID degli eventi (da calendar_list_events)."},
                    },
                    "required": ["label", "event_ids"],
                },
            },
            {
                "name": "calendar_import_feed",
                "description": "Sottoscrive o importa un feed esterno iCal o Google Calendar tramite URL.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL del feed (es. indirizzo segreto iCal di Google Calendar https://calendar.google.com/calendar/ical/.../basic.ics o webcal://).",
                        },
                        "name": {
                            "type": "string",
                            "description": "Nome da assegnare al calendario (opzionale).",
                        },
                        "color": {
                            "type": "string",
                            "description": "Colore esadecimale (opzionale).",
                        },
                    },
                    "required": ["url"],
                },
            },
        ]

    def internal_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": "calendar_restore_event",
            "description": "Ricrea un evento eliminato, con lo stesso uid e gli stessi campi.",
            "parameters": {"type": "object", "properties": {"event": {"type": "object"}}, "required": ["event"]},
        }, {
            "name": "calendar_restore_label",
            "description": "Ricrea un'etichetta eliminata (nome e colore) e la rimette agli eventi che l'avevano.",
            "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "color": {"type": "string"},
                                                            "event_ids": {"type": "array", "items": {"type": "string"}}},
                           "required": ["name"]},
        }]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        try:
            if tool_name == "calendar_restore_event":
                return self._restore_event(args)
            if tool_name == "calendar_restore_label":
                return self._restore_label(args)
            if tool_name == "calendar_list_calendars":
                return self._list_calendars()
            elif tool_name == "calendar_list_labels":
                return self._list_labels()
            elif tool_name == "calendar_create_label":
                return self._create_label(args)
            elif tool_name == "calendar_update_label":
                return self._update_label(args)
            elif tool_name == "calendar_delete_label":
                return self._delete_label(args)
            elif tool_name == "calendar_label_events":
                return self._label_events(args)
            elif tool_name == "calendar_create_calendar":
                return self._create_calendar(args)
            elif tool_name == "calendar_update_calendar":
                return self._update_calendar(args)
            elif tool_name == "calendar_delete_calendar":
                return self._delete_calendar(args)
            elif tool_name == "calendar_import_feed":
                return self._import_feed(args)
            elif tool_name == "calendar_list_events":
                return self._list_events(args)
            elif tool_name == "calendar_get_event":
                return self._get_event(args)
            elif tool_name == "calendar_create_event":
                return self._create_event(args)
            elif tool_name == "calendar_update_event":
                return self._update_event(args)
            elif tool_name == "calendar_delete_event":
                return self._delete_event(args)
            elif tool_name == "calendar_check_availability":
                return self._check_availability(args)
            else:
                return {"error": f"Tool '{tool_name}' non gestito dal registry calendar"}
        except Exception as e:
            logger.error(f"Errore esecuzione tool '{tool_name}': {e}", exc_info=True)
            return {"error": f"Errore interno calendar: {str(e)}"}

    def _list_calendars(self) -> Dict[str, Any]:
        cals = calendar_db.list_calendars()
        return {
            "status": "success",
            "count": len(cals),
            "calendars": localized(cals),
            "labels": [{"id": lab["id"], "name": lab["name"], "color": lab["color"]} for lab in calendar_labels.list_labels()],
        }

    @staticmethod
    def _resolve_label(name: Any) -> Dict[str, Any]:
        """`{"label_id": id}` per il nome dato (maiuscole indifferenti), `{"label_id": None}` per il vuoto (toglie),
        `{"error": ...}` con le etichette che esistono se il nome non c'è."""
        clean = str(name or "").strip()
        if not clean:
            return {"label_id": None}
        found = calendar_labels.find_label_by_name(clean)
        if found:
            return {"label_id": found["id"]}
        existing = ", ".join(f"'{lab['name']}'" for lab in calendar_labels.list_labels())
        return {"error": f"Etichetta '{clean}' non trovata. " + (f"Etichette esistenti: {existing}." if existing else "Non esiste alcuna etichetta.")}

    @staticmethod
    def _label_view(label: Dict[str, Any]) -> Dict[str, Any]:
        """L'etichetta come la legge il modello: nome, colore (chiave della tavolozza) e numero di eventi."""
        return {"name": label["name"], "color": calendar_labels.color_key(label["color"]) or label["color"],
                "events": label.get("event_count", 0)}

    @staticmethod
    def _unknown_label(clean: str) -> Dict[str, Any]:
        existing = ", ".join(f"'{lab['name']}'" for lab in calendar_labels.list_labels())
        return {"status": "error", "error": f"Etichetta '{clean}' non trovata. "
                + (f"Etichette esistenti: {existing}." if existing else "Non esiste alcuna etichetta.")}

    @staticmethod
    def _bad_color(color: Any) -> Dict[str, Any]:
        palette = ", ".join(f"{e['key']} ({e['name']})" for e in calendar_labels.PALETTE)
        return {"status": "error", "error": f"Colore '{color}' non nella tavolozza. Colori ammessi: {palette}."}

    def _list_labels(self) -> Dict[str, Any]:
        labels = calendar_labels.list_labels()
        return {"status": "success", "count": len(labels), "labels": [self._label_view(lab) for lab in labels],
                "palette": calendar_labels.palette_keys()}

    def _create_label(self, args: Dict[str, Any]) -> Dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            return {"status": "error", "error": "Parametro 'name' obbligatorio"}
        color = args.get("color")
        if color and not calendar_labels.resolve_color(str(color)):
            return self._bad_color(color)
        try:
            label = calendar_labels.create_label(name, str(color) if color else None)
        except calendar_labels.LabelError as err:
            return {"status": "error", "error": str(err)}
        return {"status": "created", "label": self._label_view({**label, "event_count": 0}),
                "message": f"Etichetta '{label['name']}' creata."}

    def _update_label(self, args: Dict[str, Any]) -> Dict[str, Any]:
        clean = str(args.get("label") or "").strip()
        if not clean:
            return {"status": "error", "error": "Parametro 'label' obbligatorio"}
        found = calendar_labels.find_label_by_name(clean)
        if not found:
            return self._unknown_label(clean)
        new_name, new_color = args.get("name"), args.get("color")
        if new_name is None and new_color is None:
            return {"status": "error", "error": "Indica almeno 'name' o 'color' da cambiare."}
        if new_color is not None and not calendar_labels.resolve_color(str(new_color)):
            return self._bad_color(new_color)
        try:
            updated = calendar_labels.update_label(found["id"], name=new_name, color=new_color)
        except calendar_labels.LabelError as err:
            return {"status": "error", "error": str(err)}
        if not updated:
            return self._unknown_label(clean)
        return {"status": "updated", "label": self._label_view({**updated, "event_count": found["event_count"]}),
                "message": f"Etichetta '{updated['name']}' aggiornata."}

    def _delete_label(self, args: Dict[str, Any]) -> Dict[str, Any]:
        clean = str(args.get("label") or "").strip()
        if not clean:
            return {"status": "error", "error": "Parametro 'label' obbligatorio"}
        found = calendar_labels.find_label_by_name(clean)
        if not found:
            return self._unknown_label(clean)
        if not calendar_labels.delete_label(found["id"]):
            return {"status": "error", "error": f"Impossibile eliminare l'etichetta '{found['name']}'"}
        return {"status": "deleted", "label": found["name"], "events_cleared": found["event_count"],
                "message": f"Etichetta '{found['name']}' eliminata; {found['event_count']} eventi restano senza etichetta."}

    @staticmethod
    def _event_id_list(raw: Any) -> Optional[List[str]]:
        """Gli uid distinti, nell'ordine dato; None se non è una lista (una stringa si divide su virgole e spazi)."""
        if isinstance(raw, str):
            raw = [part for part in re.split(r"[\s,;]+", raw) if part]
        if not isinstance(raw, list):
            return None
        return list(dict.fromkeys(str(item).strip() for item in raw if str(item).strip()))

    def _label_events(self, args: Dict[str, Any]) -> Dict[str, Any]:
        uids = self._event_id_list(args.get("event_ids"))
        if not uids:
            return {"status": "error", "error": "Parametro 'event_ids' obbligatorio: la lista degli uid degli eventi"}
        if len(uids) > LABEL_EVENTS_MAX:
            return {"status": "error", "error": f"Al massimo {LABEL_EVENTS_MAX} eventi per chiamata (ne hai dati {len(uids)}): dividi in più chiamate."}
        if "label" not in args or args["label"] is None:
            return {"status": "error", "error": "Parametro 'label' obbligatorio: il nome dell'etichetta, o \"\" per toglierla"}
        label = self._resolve_label(args.get("label"))
        if "error" in label:
            return {"status": "error", "error": label["error"]}
        target = calendar_labels.get_label(label["label_id"]) if label["label_id"] else None
        current = calendar_labels.labels_of_events(uids)
        unknown = [uid for uid in uids if uid not in current]
        if len(unknown) == len(uids):
            return {"status": "error", "error": "Nessuno degli eventi esiste.", "unknown_ids": unknown[:UNKNOWN_IDS_SHOWN]}
        changed = unchanged = 0
        for uid in uids:
            if uid not in current:
                continue
            same = (current[uid] or "").casefold() == (target["name"].casefold() if target else "")
            if same:
                unchanged += 1
                continue
            calendar_db.update_event(uid, {"label_id": label["label_id"]})
            changed += 1
        result: Dict[str, Any] = {"status": "success", "label": target["name"] if target else "", "changed": changed,
                                  "unchanged": unchanged}
        if unknown:
            result["unknown"] = len(unknown)
            result["unknown_ids"] = unknown[:UNKNOWN_IDS_SHOWN]
        parts = [(f"Etichetta '{target['name']}' messa a" if target else "Etichetta tolta a") + f" {changed} eventi"]
        if unchanged:
            parts.append(f"{unchanged} l'avevano già")
        if unknown:
            parts.append(f"{len(unknown)} uid non trovati")
        result["message"] = "; ".join(parts) + "."
        return result

    def _restore_label(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Interno (ritorno indietro): l'etichetta eliminata torna con nome e colore, poi si rimette agli eventi."""
        name = str(args.get("name") or "").strip()
        if not name:
            return {"error": "Parametro 'name' obbligatorio"}
        found = calendar_labels.find_label_by_name(name)
        if not found:
            try:
                found = calendar_labels.create_label(name, args.get("color"))
            except calendar_labels.LabelError as err:
                return {"error": str(err)}
        restored = 0
        for uid in self._event_id_list(args.get("event_ids")) or []:
            if calendar_db.update_event(uid, {"label_id": found["id"]}):
                restored += 1
        return {"status": "restored", "label": found["name"], "events": restored,
                "message": f"Etichetta '{found['name']}' ripristinata su {restored} eventi."}

    def _find_calendar_id(self, cal_id_or_name: str) -> Optional[str]:
        if not cal_id_or_name:
            return None
        cals = calendar_db.list_calendars()
        for c in cals:
            if c["id"] == cal_id_or_name or c["name"].lower() == cal_id_or_name.lower():
                return c["id"]
        return None

    def _create_calendar(self, args: Dict[str, Any]) -> Dict[str, Any]:
        name = args.get("name", "").strip()
        if not name:
            return {"error": "Nome calendario obbligatorio"}
        color = args.get("color") or "#3b82f6"
        desc = args.get("description", "")
        cal = calendar_db.create_calendar({
            "name": name,
            "color": color,
            "description": desc,
            "source": "local",
            "is_visible": True,
            "is_read_only": False,
        })
        return {
            "status": "created",
            "calendar": localized(cal),
            "message": f"Calendario '{name}' creato con successo (ID: {cal['id']})."
        }

    def _update_calendar(self, args: Dict[str, Any]) -> Dict[str, Any]:
        cal_id_or_name = args.get("calendar_id", "").strip()
        target_id = self._find_calendar_id(cal_id_or_name)
        if not target_id:
            return {"error": f"Calendario '{cal_id_or_name}' non trovato"}
        updates: Dict[str, Any] = {}
        if "name" in args and args["name"]:
            updates["name"] = args["name"].strip()
        if "color" in args and args["color"]:
            updates["color"] = args["color"].strip()
        if "is_visible" in args:
            updates["is_visible"] = bool(args["is_visible"])
        cal = calendar_db.update_calendar(target_id, updates)
        return {
            "status": "updated",
            "calendar": localized(cal),
            "message": f"Calendario '{target_id}' aggiornato con successo."
        }

    def _delete_calendar(self, args: Dict[str, Any]) -> Dict[str, Any]:
        cal_id_or_name = args.get("calendar_id", "").strip()
        target_id = self._find_calendar_id(cal_id_or_name)
        if not target_id:
            return {"error": f"Calendario '{cal_id_or_name}' non trovato"}
        cals = calendar_db.list_calendars()
        if len(cals) <= 1:
            return {"error": "Impossibile eliminare l'unico calendario rimasto nel sistema."}
        deleted = calendar_db.delete_calendar(target_id)
        return {
            "status": "deleted" if deleted else "not_found",
            "calendar_id": target_id,
            "message": f"Calendario '{cal_id_or_name}' eliminato con successo." if deleted else "Errore eliminazione."
        }

    def _import_feed(self, args: Dict[str, Any]) -> Dict[str, Any]:
        url = args.get("url", "").strip()
        if not url:
            return {"error": "URL feed obbligatorio"}
        # L'indirizzo lo sceglie il modello: stesse regole di http_get (host ammessi, conferma, niente rete locale fuori
        # lista). Può sollevare ApprovalRequired, gestita dal ToolRegistryManager. I feed aggiunti dall'utente dalla UI
        # e la loro sincronizzazione periodica non passano di qui
        from app.security import network
        check_url = "https://" + url[len("webcal://"):] if url.lower().startswith("webcal://") else url
        try:
            network.require_approval_unless_listed("calendar_import_feed", check_url)
        except network.NetworkBlocked as e:
            return {"error": str(e), "blocked": True}
        from app.calendar import sync as calendar_sync
        provider = "google" if "google.com" in url.lower() else "webcal"
        name = args.get("name") or ("Google Calendar" if provider == "google" else "Feed Sottoscritto")
        color = args.get("color") or ("#4285f4" if provider == "google" else "#06b6d4")
        cal = calendar_db.create_calendar({
            "name": name,
            "color": color,
            "source": provider,
            "sync_url": url,
            "is_visible": True,
            "is_read_only": False,
        })
        sync_res = calendar_sync.fetch_and_sync_ical_feed(url, calendar_id=cal["id"])
        return {
            "status": "success",
            "calendar": localized(calendar_db.get_calendar(cal["id"])),
            "synced_events": sync_res.get("synced_count", 0),
            "message": f"Feed importato con successo nel calendario '{name}': {sync_res.get('synced_count', 0)} eventi sincronizzati."
        }

    def _list_events(self, args: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now()
        start_d = args.get("start_date") or now.strftime("%Y-%m-%d")
        end_d = args.get("end_date") or (now + timedelta(days=7)).strftime("%Y-%m-%d")

        # Assicura formato con timestamp se è solo data YYYY-MM-DD
        if len(start_d) == 10:
            start_d += "T00:00:00"
        if len(end_d) == 10:
            end_d += "T23:59:59"

        cal_id = args.get("calendar_id")
        filters = {"start_dt": start_d, "end_dt": end_d, "calendar_ids": [cal_id] if cal_id else None,
                   "category": args.get("category"), "query": args.get("query")}
        try:
            limit = int(args.get("limit") or LIST_LIMIT_DEFAULT)
            offset = int(args.get("offset") or 0)
        except (TypeError, ValueError):
            return {"status": "error", "error": "'limit' e 'offset' devono essere numeri interi"}
        limit = max(1, min(limit, LIST_LIMIT_MAX))
        offset = max(0, offset)

        events = calendar_db.list_events(**filters, limit=limit, offset=offset)
        total = calendar_db.count_events(**filters)
        result: Dict[str, Any] = {
            "status": "success",
            "range": {"start": start_d, "end": end_d},
            "total": total,
            "returned": len(events),
            "events": [],
        }
        used = 0
        for ev in events:
            item = compact_event(ev)
            used += len(json.dumps(item, ensure_ascii=False, default=str)) + 2
            if result["events"] and used > LIST_CHAR_BUDGET:
                break
            result["events"].append(item)
        result["returned"] = len(result["events"])
        if offset:
            result["offset"] = offset
        shown = offset + result["returned"]
        if shown < total:
            result["truncated"] = True
            result["hint"] = (f"Ci sono altri {total - shown} eventi: restringi start_date/end_date "
                              f"o leggi la pagina successiva con offset={shown}.")
        return result

    def _get_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        uid = args.get("event_id") or args.get("uid")
        if not uid:
            return {"error": "Parametro 'event_id' obbligatorio"}

        ev = calendar_db.get_event(uid)
        if not ev:
            return {"status": "not_found", "error": f"Evento {uid} non trovato"}

        times = {key: _local_time(ev.get(key)) for key in ("dtstart", "dtend")}
        return localized({"status": "success", "event": {**ev, **times}})

    def _create_single_event(self, item: Dict[str, Any]) -> Dict[str, Any]:
        summary = item.get("summary") or item.get("title") or "Nuovo Evento"

        # Tolleranza alias per start_time
        start_raw = item.get("start_time") or item.get("dtstart") or item.get("start") or item.get("when")
        dtstart = _normalize_iso_datetime(start_raw)

        # Gestione end_time e duration
        end_raw = item.get("end_time") or item.get("dtend") or item.get("end")
        duration_raw = item.get("duration")

        if end_raw:
            dtend = _normalize_iso_datetime(end_raw)
        else:
            duration_mins = calendar_db.parse_natural_duration(duration_raw) or 60
            try:
                s_dt = datetime.fromisoformat(dtstart.replace("Z", "").split("+")[0])
                dtend = (s_dt + timedelta(minutes=duration_mins)).isoformat()
            except Exception:
                dtend = dtstart

        cal_id = item.get("calendar_id")

        label = self._resolve_label(item.get("label")) if item.get("label") else {"label_id": None}
        if "error" in label:
            return {"status": "error", "error": label["error"], "summary": summary}

        # Deduplicazione automatica intelligente
        existing = calendar_db.find_existing_event(
            summary=summary,
            dtstart=dtstart,
            calendar_id=cal_id,
        )
        if existing:
            uid = existing["uid"]
            return {
                "status": "already_exists",
                "uid": uid,
                "summary": summary,
                "dtstart": dtstart,
                "dtend": existing.get("dtend"),
                "markdown_link": f"[{summary}](#event-{uid})",
                "message": f"Evento già presente nel calendario: [{summary}](#event-{uid}) ({dtstart})",
                "duplicate": True,
            }

        # Salvataggio nuovo evento
        ev_data = {
            "calendar_id": cal_id,
            "summary": summary,
            "description": item.get("description", ""),
            "location": item.get("location", ""),
            "dtstart": dtstart,
            "dtend": dtend,
            "all_day": bool(item.get("all_day", False)),
            "category": item.get("category", "meeting"),
            "importance": item.get("importance", "normal"),
            "label_id": label["label_id"],
            "reminder_minutes": item.get("reminder_minutes"),
            "source_type": item.get("source_type", "agent"),
            "source_id": item.get("source_id"),
        }

        created = calendar_db.save_event(ev_data)
        uid = created["uid"]

        return {
            "status": "created",
            "uid": uid,
            "event": localized(created),
            "summary": summary,
            "dtstart": dtstart,
            "dtend": dtend,
            "location": created.get("location", ""),
            "markdown_link": f"[{summary}](#event-{uid})",
            "message": f"Evento creato con successo: [{summary}](#event-{uid}) per {dtstart}",
            "duplicate": False,
        }

    def _create_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        # Supporto batching automatico se viene fornita una lista di eventi
        events_batch = args.get("events")
        if isinstance(events_batch, list) and events_batch:
            created_list = []
            duplicate_count = 0
            for item in events_batch:
                res = self._create_single_event(item)
                if res.get("duplicate"):
                    duplicate_count += 1
                created_list.append(res)
            error_count = sum(1 for r in created_list if r.get("status") == "error")
            return {
                "status": "batch_completed",
                "total": len(created_list),
                "created_count": len(created_list) - duplicate_count - error_count,
                "duplicates_count": duplicate_count,
                "results": created_list,
            }

        # Creazione singolo evento
        return self._create_single_event(args)

    def _update_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        uid = args.get("event_id") or args.get("uid")
        if not uid:
            return {"error": "Parametro 'event_id' obbligatorio"}

        existing = calendar_db.get_event(uid)
        if not existing:
            return {"status": "not_found", "error": f"Evento {uid} non trovato"}

        update_dict = dict(existing)
        if "summary" in args:
            update_dict["summary"] = args["summary"]
        if "start_time" in args or "dtstart" in args:
            update_dict["dtstart"] = _normalize_iso_datetime(args.get("start_time") or args.get("dtstart"))
        if "end_time" in args or "dtend" in args:
            update_dict["dtend"] = _normalize_iso_datetime(args.get("end_time") or args.get("dtend"))
        if "location" in args:
            update_dict["location"] = args["location"]
        if "description" in args:
            update_dict["description"] = args["description"]
        if "category" in args:
            update_dict["category"] = args["category"]
        if "status" in args:
            update_dict["status"] = args["status"]
        if "label" in args:
            label = self._resolve_label(args["label"])
            if "error" in label:
                return {"status": "error", "error": label["error"]}
            update_dict["label_id"] = label["label_id"]

        updated = calendar_db.save_event(update_dict)
        return {
            "status": "updated",
            "uid": uid,
            "summary": updated["summary"],
            "dtstart": updated["dtstart"],
            "dtend": updated["dtend"],
            "label": (updated.get("label") or {}).get("name"),
            "message": f"Evento [{updated['summary']}](#event-{uid}) aggiornato con successo.",
        }

    def _delete_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        uid = args.get("event_id") or args.get("uid")
        if not uid:
            return {"error": "Parametro 'event_id' obbligatorio"}

        existing = calendar_db.get_event(uid)
        if not existing:
            return {"status": "not_found", "error": f"Evento {uid} non trovato"}

        deleted = calendar_db.delete_event(uid)
        if deleted:
            return {
                "status": "deleted",
                "uid": uid,
                "summary": existing.get("summary"),
                "message": f"Evento '{existing.get('summary')}' rimosso dal calendario.",
            }
        return {"status": "error", "error": f"Impossibile eliminare l'evento {uid}"}

    def _restore_event(self, args: Dict[str, Any]) -> Dict[str, Any]:
        event = args.get("event")
        if not isinstance(event, dict) or not event.get("uid"):
            return {"error": "Parametro 'event' con l'uid obbligatorio"}
        restored = calendar_db.restore_event(event)
        return {
            "status": "restored",
            "uid": restored["uid"],
            "summary": restored["summary"],
            "message": f"Evento [{restored['summary']}](#event-{restored['uid']}) ripristinato.",
        }

    def _check_availability(self, args: Dict[str, Any]) -> Dict[str, Any]:
        target_date = args.get("date") or datetime.now().strftime("%Y-%m-%d")
        duration_minutes = int(args.get("duration_minutes", 30))
        start_hour = int(args.get("start_hour", 9))
        end_hour = int(args.get("end_hour", 18))
        cal_id = args.get("calendar_id")
        cal_ids = [cal_id] if cal_id else None

        slots = calendar_db.find_free_slots(
            target_date=target_date,
            duration_minutes=duration_minutes,
            start_hour=start_hour,
            end_hour=end_hour,
            calendar_ids=cal_ids,
        )

        return {
            "status": "success",
            "date": target_date,
            "work_hours": f"{start_hour:02d}:00 - {end_hour:02d}:00",
            "requested_duration_minutes": duration_minutes,
            "free_slots_count": len(slots),
            "free_slots": slots,
        }
