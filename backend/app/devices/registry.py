"""Il registro dei dispositivi: una tabella nel database delle conversazioni, creata all'avvio (`startup.init_storage`).

La chiave di un dispositivo sono 32 byte casuali, restituiti solo da `create` e `new_key`; si salva il suo hash. Chi la
controlla è `app.devices.auth`."""
import hashlib
import json
import secrets
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.security.flows import Label

KINDS = ("speaker", "wearable", "glasses", "phone", "other")
INPUTS = ("audio", "text", "image")
OUTPUTS = ("audio", "text", "screen")
# `secret` non si dice da nessuna parte: non è una scelta
CLEARANCES = ("public", "internal", "private")

# I valori iniziali secondo il tipo: (ingressi, uscite, clearance). Ciò che sta in una stanza lo sentono altri (`internal`),
# ciò che si porta addosso no (`private`)
_DEFAULTS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...], str]] = {
    "speaker": (("audio",), ("audio",), "internal"),
    "wearable": (("audio",), ("audio", "screen"), "private"),
    "glasses": (("audio", "image"), ("audio", "screen"), "private"),
    "phone": (("audio", "text", "image"), ("audio", "text", "screen"), "private"),
    "other": (("audio", "text"), ("audio", "text"), "internal"),
}
_FIELDS = ("name", "room", "kind", "inputs", "outputs", "clearance", "enabled")


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    room: str
    kind: str
    inputs: Tuple[str, ...]
    outputs: Tuple[str, ...]
    clearance: Label
    enabled: bool
    created_at: str
    last_seen: Optional[str]
    key_hash: str = field(repr=False)

    def public(self) -> Dict[str, Any]:
        """Ciò che l'API mostra: tutto tranne l'hash della chiave."""
        data = asdict(self)
        del data["key_hash"]
        return {**data, "inputs": list(self.inputs), "outputs": list(self.outputs), "clearance": self.clearance.key}


def _get_conn() -> sqlite3.Connection:
    return sqlite3.connect(settings.checkpoint_db_path)


def init_db() -> None:
    conn = _get_conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS devices (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                room TEXT NOT NULL,
                kind TEXT NOT NULL,
                inputs TEXT NOT NULL,
                outputs TEXT NOT NULL,
                clearance TEXT NOT NULL,
                enabled INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                last_seen TEXT,
                key_hash TEXT NOT NULL
            )
        """)
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_key(key: str) -> str:
    # La chiave è casuale e lunga: non serve una derivazione lenta come per una password
    return hashlib.sha256(key.encode()).hexdigest()


def clean_text(value: str) -> str:
    """Nome e stanza su una riga sola: finiscono nel titolo di una conversazione e nel prompt."""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())


def _column(name: str, value: Any) -> Any:
    if name in ("inputs", "outputs"):
        return json.dumps(list(dict.fromkeys(value)))
    if name in ("name", "room"):
        return clean_text(value)
    return int(value) if name == "enabled" else value


def _device(row: sqlite3.Row) -> Device:
    data = dict(row)
    return Device(**{**data, "inputs": tuple(json.loads(data["inputs"])), "outputs": tuple(json.loads(data["outputs"])),
                     "clearance": Label.parse(data["clearance"], Label.PUBLIC), "enabled": bool(data["enabled"])})


def _select(where: str = "", params: Tuple[Any, ...] = ()) -> List[Device]:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    try:
        return [_device(row) for row in conn.execute(f"SELECT * FROM devices {where} ORDER BY created_at, rowid", params)]
    finally:
        conn.close()


def list_devices() -> List[Device]:
    return _select()


def get(device_id: str) -> Optional[Device]:
    return next(iter(_select("WHERE id = ?", (device_id,))), None)


def _execute(sql: str, params: Tuple[Any, ...]) -> int:
    conn = _get_conn()
    try:
        changed = conn.execute(sql, params).rowcount
        conn.commit()
        return changed
    finally:
        conn.close()


def create(name: str, kind: str, *, room: str = "", inputs: Optional[List[str]] = None, outputs: Optional[List[str]] = None,
           clearance: Optional[str] = None, enabled: bool = True) -> Tuple[Device, str]:
    """Il dispositivo nuovo e la sua chiave in chiaro, che da qui in poi non si può più leggere."""
    default_inputs, default_outputs, default_clearance = _DEFAULTS[kind]
    key, device_id = secrets.token_urlsafe(32), f"dev_{uuid.uuid4().hex[:12]}"
    values = {"name": name, "room": room, "kind": kind, "inputs": default_inputs if inputs is None else inputs,
              "outputs": default_outputs if outputs is None else outputs, "clearance": clearance or default_clearance,
              "enabled": enabled}
    row = {"id": device_id, **{k: _column(k, v) for k, v in values.items()}, "created_at": _now(), "key_hash": hash_key(key)}
    _execute(f"INSERT INTO devices ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    return get(device_id), key


def update(device_id: str, **changes: Any) -> Optional[Device]:
    """Cambia i campi dati (`_FIELDS`). None se il dispositivo non c'è."""
    values = {name: _column(name, changes[name]) for name in _FIELDS if name in changes}
    if values:
        _execute(f"UPDATE devices SET {', '.join(f'{name} = ?' for name in values)} WHERE id = ?", (*values.values(), device_id))
    return get(device_id)


def new_key(device_id: str) -> Optional[str]:
    """Una chiave nuova al posto di quella di prima, che smette di valere. None se il dispositivo non c'è."""
    key = secrets.token_urlsafe(32)
    return key if _execute("UPDATE devices SET key_hash = ? WHERE id = ?", (hash_key(key), device_id)) else None


def delete(device_id: str) -> bool:
    return bool(_execute("DELETE FROM devices WHERE id = ?", (device_id,)))


def seen(device_id: str) -> None:
    _execute("UPDATE devices SET last_seen = ? WHERE id = ?", (_now(), device_id))
