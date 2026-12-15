"""Etichette degli eventi: un nome e un colore scelto da una tavolozza fissa.

Il colore di un evento viene dall'etichetta (poi dal calendario): raggruppa gli eventi per genere ("Lavoro teatro")
senza che il colore perda il significato di "quale calendario". La tavolozza è una sola, qui; il frontend ne tiene
la copia in `frontend/src/utils/calendarLabels.ts` e un test controlla che coincidano.
"""

import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.calendar.db import get_db_connection

LABEL_NAME_MAX = 40

# chiave, nome italiano, esadecimale (minuscolo), colorId di Google Calendar più vicino (1-11)
PALETTE: List[Dict[str, Any]] = [
    {"key": "red", "name": "Rosso", "color": "#dc2626", "google_color_id": 11},
    {"key": "orange", "name": "Arancione", "color": "#f97316", "google_color_id": 6},
    {"key": "yellow", "name": "Giallo", "color": "#eab308", "google_color_id": 5},
    {"key": "green", "name": "Verde", "color": "#16a34a", "google_color_id": 10},
    {"key": "teal", "name": "Turchese", "color": "#14b8a6", "google_color_id": 2},
    {"key": "blue", "name": "Blu", "color": "#3b82f6", "google_color_id": 7},
    {"key": "indigo", "name": "Indaco", "color": "#6366f1", "google_color_id": 9},
    {"key": "purple", "name": "Viola", "color": "#a855f7", "google_color_id": 3},
    {"key": "pink", "name": "Rosa", "color": "#ec4899", "google_color_id": 4},
    {"key": "gray", "name": "Grigio", "color": "#6b7280", "google_color_id": 8},
]

DEFAULT_LABEL_COLOR = PALETTE[5]["color"]


class LabelError(ValueError):
    """Errore di validazione di un'etichetta (nome o colore non validi, nome già usato)."""


def resolve_color(value: Optional[str]) -> Optional[str]:
    """Colore della tavolozza (esadecimale, chiave o nome italiano, senza badare alle maiuscole), altrimenti None."""
    needle = (value or "").strip().lower()
    if not needle:
        return None
    for entry in PALETTE:
        if needle in (entry["color"], entry["key"], entry["name"].lower()):
            return entry["color"]
    return None


def color_key(color: Optional[str]) -> Optional[str]:
    """La chiave della tavolozza di un colore esadecimale (o di un nome), `None` se non è nella tavolozza."""
    resolved = resolve_color(color)
    return next((e["key"] for e in PALETTE if e["color"] == resolved), None) if resolved else None


def palette_keys() -> List[str]:
    return [e["key"] for e in PALETTE]


def _clean_name(name: Optional[str]) -> str:
    clean = (name or "").strip()
    if not clean:
        raise LabelError("Il nome dell'etichetta è obbligatorio.")
    if len(clean) > LABEL_NAME_MAX:
        raise LabelError(f"Il nome dell'etichetta può avere al massimo {LABEL_NAME_MAX} caratteri.")
    return clean


def _clean_color(color: Optional[str]) -> str:
    resolved = resolve_color(color)
    if not resolved:
        names = ", ".join(f"{e['name']} ({e['color']})" for e in PALETTE)
        raise LabelError(f"Colore non nella tavolozza. Colori ammessi: {names}.")
    return resolved


def _row(row: sqlite3.Row) -> Dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "color": row["color"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


def list_labels(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Le etichette, in ordine alfabetico, ciascuna col numero di eventi che la usano."""
    conn = get_db_connection(db_path)
    try:
        rows = conn.execute("""
            SELECT l.*, (SELECT COUNT(*) FROM calendar_events e WHERE e.label_id = l.id) AS event_count
            FROM calendar_labels l ORDER BY l.name COLLATE NOCASE ASC;
        """).fetchall()
        return [{**_row(r), "event_count": r["event_count"]} for r in rows]
    finally:
        conn.close()


def get_label(label_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    conn = get_db_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM calendar_labels WHERE id = ?;", (label_id,)).fetchone()
        return _row(row) if row else None
    finally:
        conn.close()


def find_label_by_name(name: Optional[str], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """L'etichetta con quel nome, senza badare alle maiuscole né agli spazi ai lati."""
    needle = (name or "").strip().casefold()
    if not needle:
        return None
    for label in list_labels(db_path):
        if label["name"].casefold() == needle:
            return label
    return None


def labels_of_events(uids: List[str], db_path: Optional[str] = None) -> Dict[str, Optional[str]]:
    """Il nome dell'etichetta di ciascun evento che esiste (`None` se non ne ha); gli uid che non esistono mancano."""
    found: Dict[str, Optional[str]] = {}
    if not uids:
        return found
    conn = get_db_connection(db_path)
    try:
        for start in range(0, len(uids), 400):
            chunk = uids[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            for row in conn.execute(f"""
                SELECT e.uid, l.name FROM calendar_events e LEFT JOIN calendar_labels l ON e.label_id = l.id
                WHERE e.uid IN ({marks});
            """, chunk):
                found[row[0]] = row[1]
        return found
    finally:
        conn.close()


def event_ids_of_label(label_id: str, db_path: Optional[str] = None) -> List[str]:
    """Gli uid degli eventi che hanno quell'etichetta."""
    conn = get_db_connection(db_path)
    try:
        return [r[0] for r in conn.execute("SELECT uid FROM calendar_events WHERE label_id = ? ORDER BY uid;", (label_id,))]
    finally:
        conn.close()


def _check_unique(name: str, except_id: Optional[str], db_path: Optional[str]) -> None:
    other = find_label_by_name(name, db_path)
    if other and other["id"] != except_id:
        raise LabelError(f"Esiste già un'etichetta '{other['name']}'.")


def create_label(name: str, color: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    clean = _clean_name(name)
    resolved = _clean_color(color or DEFAULT_LABEL_COLOR)
    _check_unique(clean, None, db_path)
    now = datetime.now(timezone.utc).isoformat()
    label_id = f"lbl_{uuid.uuid4().hex[:10]}"
    conn = get_db_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO calendar_labels (id, name, color, created_at, updated_at) VALUES (?, ?, ?, ?, ?);",
            (label_id, clean, resolved, now, now),
        )
        conn.commit()
    finally:
        conn.close()
    return get_label(label_id, db_path)  # type: ignore[return-value]


def update_label(label_id: str, name: Optional[str] = None, color: Optional[str] = None,
                 db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    existing = get_label(label_id, db_path)
    if not existing:
        return None
    new_name = _clean_name(name) if name is not None else existing["name"]
    new_color = _clean_color(color) if color is not None else existing["color"]
    _check_unique(new_name, label_id, db_path)
    conn = get_db_connection(db_path)
    try:
        conn.execute(
            "UPDATE calendar_labels SET name = ?, color = ?, updated_at = ? WHERE id = ?;",
            (new_name, new_color, datetime.now(timezone.utc).isoformat(), label_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_label(label_id, db_path)


def delete_label(label_id: str, db_path: Optional[str] = None) -> bool:
    """Elimina l'etichetta e la toglie dagli eventi che la avevano: gli eventi restano, col colore del calendario."""
    conn = get_db_connection(db_path)
    try:
        conn.execute("UPDATE calendar_events SET label_id = NULL WHERE label_id = ?;", (label_id,))
        deleted = conn.execute("DELETE FROM calendar_labels WHERE id = ?;", (label_id,)).rowcount > 0
        conn.commit()
        return deleted
    finally:
        conn.close()
