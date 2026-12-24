"""La tabella dell'utente vista e modificata dalle impostazioni (docs/home/HOME_DESIGN.md, 5). Nessun tool dell'agente
arriva qui: chi decide cosa si può aprire è solo l'utente."""
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

from app.connectors import guard, registry, service, store
from app.connectors.base import LEVELS, PRIVATE, PROTECTED, Connector, ConnectorError, Resource
from app.connectors.store import Entry
from app.security import audit_log, permissions


class TableError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.detail = {"code": code, "message": message, **extra}


@dataclass(frozen=True)
class Change:
    """`level` None: la cosa esce dalla tabella. `actions` None: tutte quelle che il servizio offre adesso."""
    id: str
    level: Optional[str]
    actions: Optional[Sequence[str]] = None


def connector(connector_id: str) -> Connector:
    found = registry.get(connector_id)
    if found is None:
        raise TableError(404, "unknown_connector", f"Connettore '{connector_id}' sconosciuto.")
    return found


def list_connectors() -> List[Dict[str, Any]]:
    table = store.entries()
    return [{"id": c.id, "name": c.name, "integration": c.integration, "configured": c.configured(),
             "things": sum(key[0] == c.id for key in table)} for c in registry.CONNECTORS.values()]


# --- Vista ------------------------------------------------------------------------------------------------

def view(connector_id: str) -> Dict[str, Any]:
    """Le risorse del servizio lette adesso, con ciò che l'utente ha scelto. Se il servizio non risponde restano le righe
    della tabella, che si possono togliere."""
    found = connector(connector_id)
    table = store.entries(connector_id)
    try:
        live, error = {r.id: r for r in found.resources()}, None
    except ConnectorError as e:
        live, error = {}, str(e)
    before = {e.identity: e.resource_id for e in table.values() if e.identity and e.resource_id not in live}
    names = service.shown_names(live)
    resources = [_row(connector_id, r, table.get((connector_id, r.id)), live, table, names, before) for r in live.values()]
    resources += [_missing(e, "unknown" if error else "missing") for e in table.values() if e.resource_id not in live]
    resources.sort(key=lambda r: (r["area"] is None, (r["area"] or "").casefold(), r["name"].casefold(), r["id"]))
    return {"reachable": error is None, "error": error, "resources": resources}


def _row(connector_id: str, resource: Resource, entry: Optional[Entry], live: Mapping[str, Resource],
         table: Mapping[store.Key, Entry], names: Mapping[str, str], before: Mapping[str, str]) -> Dict[str, Any]:
    # Come se l'utente accettasse il livello del tipo: per un gruppo conta ciò che contiene
    as_proposed = _entry(connector_id, Change(resource.id, resource.proposed), resource)
    proposed, members = service.effective_level(as_proposed, resource, live, table, names)
    status, setting, effective = "off", None, None
    if entry is not None:
        status = "ok" if entry.identity == resource.identity else "changed"
        setting = _setting(entry, proposed)
        effective = service.effective_level(entry, resource, live, table, names)[0]
    return {"id": resource.id, "name": resource.name, "area": resource.area, "kind": resource.kind,
            "kind_label": resource.kind_label, "state": resource.reading.state, "available": resource.reading.available,
            "actions": [a.describe() for a in resource.actions], "proposed": proposed, "status": status,
            "setting": setting, "effective_level": effective, "members": [m.shown_name for m in members], "opaque": resource.opaque,
            "renamed_from": before.get(resource.identity) if entry is None and resource.identity else None}


def _setting(entry: Entry, proposed: str) -> Dict[str, Any]:
    return {"level": entry.level, "actions": list(entry.actions),
            "origin": "proposed" if entry.level == proposed else "user"}


def _missing(entry: Entry, status: str) -> Dict[str, Any]:
    return {"id": entry.resource_id, "name": entry.name, "area": entry.area, "kind": entry.kind, "kind_label": None,
            "state": None, "available": False, "actions": [], "proposed": entry.proposed, "status": status,
            "setting": _setting(entry, entry.proposed), "effective_level": None, "members": [], "opaque": False, "renamed_from": None}


# --- Modifica ---------------------------------------------------------------------------------------------

def update(connector_id: str, changes: Sequence[Change], confirm: bool = False) -> Dict[str, Any]:
    """Applica tutte le modifiche o nessuna. Un livello meno stretto di quello proposto per un tipo protetto o privato
    vuole `confirm`. I permessi già dati su una cosa che cambia si tolgono: erano per le regole di prima."""
    found = connector(connector_id)
    ids = [c.id for c in changes]
    if len(set(ids)) != len(ids):
        raise TableError(422, "duplicate", "La stessa cosa compare due volte.")
    removed = [c for c in changes if c.level is None]
    kept = [c for c in changes if c.level is not None]
    live: Dict[str, Resource] = {}
    if kept:
        try:
            live = {r.id: r for r in found.resources()}
        except ConnectorError as e:
            raise TableError(502, "unreachable", str(e)) from e
    errors = {c.id: problem for c in kept if (problem := _problem(c, live.get(c.id)))}
    if errors:
        raise TableError(422, "invalid", "Alcune scelte non sono valide.", errors=errors)
    lowered = [c.id for c in kept if _lowers(c.level, live[c.id].proposed)]
    if lowered and not confirm:
        raise TableError(409, "confirm_required", "Queste cose avrebbero regole meno strette di quelle proposte per il "
                         "loro tipo.", ids=lowered)

    # Prima i permessi, poi le regole: se qualcosa si ferma a metà, resta una conferma in più e non una in meno
    for c in changes:
        permissions.revoke_prefix(guard.ACT, guard.resource_prefix(connector_id, c.id))
    store.save([_entry(connector_id, c, live[c.id]) for c in kept], [(connector_id, c.id) for c in removed])
    for c in changes:
        audit_log.log_tool_call("settings_things", {"connector": connector_id, "id": c.id, "level": c.level,
                                                    "actions": None if c.actions is None else list(c.actions), "by": "user"},
                                registry="settings", result={"ok": True})
    return view(connector_id)


def _problem(change: Change, resource: Optional[Resource]) -> Optional[str]:
    if resource is None:
        return "Il servizio non ha questa cosa."
    if change.level not in LEVELS:
        return f"Livello sconosciuto: {change.level}."
    unknown = set(change.actions or ()) - {a.id for a in resource.actions}
    if unknown:
        return f"Azioni che questa cosa non ha: {', '.join(sorted(unknown))}."
    if change.level == PRIVATE and change.actions:
        return "Una cosa privata si legge soltanto."
    return None


def _lowers(level: Optional[str], proposed: str) -> bool:
    """Una cosa protetta che non lo sarebbe più, o una privata il cui stato potrebbe andare a un modello qualunque."""
    return proposed in (PRIVATE, PROTECTED) and level not in (proposed, PROTECTED)


def _entry(connector_id: str, change: Change, resource: Resource) -> Entry:
    offered = [a.id for a in resource.actions]
    if change.level == PRIVATE:
        allowed: List[str] = []
    else:
        allowed = offered if change.actions is None else [a for a in offered if a in change.actions]
    return Entry(connector_id, resource.id, change.level or "", tuple(allowed), resource.name, resource.kind,
                 resource.proposed, resource.area, resource.identity)
