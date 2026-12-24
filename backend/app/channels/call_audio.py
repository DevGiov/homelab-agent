"""L'audio delle frasi delle chiamate, conservato un giorno per misurare l'ascolto (docs/channels/VOICE_DESIGN.md, 5.6).

Ogni frase è una coppia `<ms>-<casuale>.wav` e `.json` in `settings.call_audio_path`: l'età viene dal nome, e nessun testo
(nemmeno l'id della conversazione) entra in un percorso. Qui si tocca solo ciò che ha un nome di quella forma.

Nulla di ciò che l'agente esegue importa questo modulo, e nessuna route restituisce audio o parole.
"""
import io
import itertools
import json
import logging
import os
import re
import secrets
import threading
import time
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from app.channels import voice_config
from app.channels.turn_taking import RATE
from app.core.config import settings

logger = logging.getLogger("channels.call_audio")

KEEP_HOURS = 24
MAX_BYTES = 500 * 1024 * 1024
CLEAN_EVERY_SECONDS = 3600
_WAV_HEADER_BYTES = 44
_NAME = re.compile(r"\d{13}-[0-9a-f]{16}\.(?:wav|json)(?:\.tmp)?")

# Non si prende mai il lock delle impostazioni tenendo questo: `runtime_settings.update` cancella (`enforce`) tenendo il suo
_LOCK = threading.Lock()
_marks = itertools.count(1)
_wiped = 0  # il momento (`mark`) dell'ultima cancellazione di tutto
_deleted: Dict[str, int] = {}  # conversazione -> il momento in cui è stata eliminata
_threads: Dict[str, str] = {}  # chiamata -> la sua conversazione, da quando si conosce

_cleaner_stop: Optional[threading.Event] = None


def enabled() -> bool:
    return voice_config.current().keep_call_audio


def mark() -> int:
    """Da prendere quando la frase è chiusa: una cancellazione chiesta dopo vale anche per lei, se non è ancora salvata."""
    return next(_marks)


# --- I file ------------------------------------------------------------------------------------------

def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="seconds")


def _made_at(stem: str) -> int:
    return int(stem.split("-")[0])


def _phrases() -> Dict[str, List[Path]]:
    """I file di ogni frase, dalla più vecchia."""
    try:
        entries = sorted(settings.call_audio_path.iterdir())
    except FileNotFoundError:
        return {}
    phrases: Dict[str, List[Path]] = {}
    for path in entries:
        if _NAME.fullmatch(path.name):
            phrases.setdefault(path.name.split(".")[0], []).append(path)
    return phrases


def _complete(files: List[Path]) -> Optional[Path]:
    """Il WAV di una frase scritta per intero."""
    by_suffix = {path.suffix: path for path in files}
    return by_suffix.get(".wav") if ".json" in by_suffix else None


def _remove(files: List[Path]) -> None:
    # L'audio prima: se la cancellazione si ferma a metà resta il JSON, che dice ancora di quale conversazione è
    for path in sorted(files, key=lambda p: ".json" in p.name):
        path.unlink(missing_ok=True)


def _temporary(path: Path) -> Path:
    return path.with_name(f"{path.name}.tmp")


def _write(path: Path, data: bytes) -> None:
    temporary = _temporary(path)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)
    os.replace(temporary, path)


def _record(path: Path) -> Optional[Dict[str, Any]]:
    try:
        record = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _encode(record: Dict[str, Any]) -> bytes:
    return json.dumps(record, ensure_ascii=False).encode()


def _wav(samples: np.ndarray) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(samples.astype("<i2").tobytes())
    return out.getvalue()


# --- Salvare e legare alla conversazione -------------------------------------------------------------

def save(samples: np.ndarray, *, since: int, call_id: str, thread_id: Optional[str], heard: str, kind: str, text: str,
         situation: str) -> None:
    """Una frase di una chiamata, se l'opzione è accesa. Non solleva: la chiamata va avanti comunque."""
    try:
        config = voice_config.current()
        if not config.keep_call_audio:
            return
        ms = _now_ms()
        stem = f"{ms:013d}-{secrets.token_hex(8)}"
        directory = settings.call_audio_path
        audio, details = directory / f"{stem}.wav", directory / f"{stem}.json"
        record = {
            "at": _iso(ms), "mark": since, "call_id": call_id, "heard": heard, "kind": kind, "text": text, "situation": situation,
            "listener": "server" if config.listen_engine == voice_config.SERVER else config.listen_model,
        }
        with _LOCK:
            thread_id = thread_id or _threads.get(call_id)
            if since < _wiped or since < _deleted.get(thread_id or "", 0):
                return
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory.chmod(0o700)  # c'era già, per esempio creata da Docker per il volume
            try:
                # Il JSON prima: senza, di un WAV rimasto a metà non si saprebbe la conversazione
                _write(details, _encode({**record, "thread_id": thread_id}))
                _write(audio, _wav(samples))
            except OSError:
                _remove([audio, details, _temporary(audio), _temporary(details)])
                raise
        if not enabled():  # spenta mentre si scriveva
            with _LOCK:
                _remove([audio, details])
        clean()
    except Exception as e:
        logger.warning(f"Frase della chiamata non conservata: {type(e).__name__}")


def bind(call_id: str, thread_id: str) -> None:
    """La conversazione di una chiamata ora si conosce: le frasi salvate prima sono sue."""
    try:
        with _LOCK:
            _threads[call_id] = thread_id
            for files in _phrases().values():
                for path in (p for p in files if p.suffix == ".json"):
                    record = _record(path)
                    if record and record.get("call_id") == call_id and not record.get("thread_id"):
                        if record.get("mark", 0) < _deleted.get(thread_id, 0):  # eliminata prima che la frase avesse il suo nome
                            _remove(files)
                            continue
                        try:
                            _write(path, _encode({**record, "thread_id": thread_id}))
                        except OSError:
                            _remove(files)  # senza conversazione, eliminandola resterebbe
                            raise
    except Exception as e:
        logger.warning(f"Frasi della chiamata non legate alla conversazione: {type(e).__name__}")


def forget(call_id: str) -> None:
    """La chiamata è finita."""
    with _LOCK:
        _threads.pop(call_id, None)


# --- Cancellare --------------------------------------------------------------------------------------

def wipe() -> int:
    """Cancella tutto, anche le frasi che si stanno ancora salvando. Restituisce quante frasi c'erano."""
    global _wiped
    with _LOCK:
        _wiped = next(_marks)
        phrases = _phrases()
        for files in phrases.values():
            _remove(files)
    return sum(1 for files in phrases.values() if _complete(files))


def delete_thread(thread_id: str) -> None:
    """Le frasi di una conversazione eliminata, comprese quelle che si stanno ancora salvando."""
    with _LOCK:
        _deleted[thread_id] = next(_marks)
        for files in _phrases().values():
            records = [_record(p) for p in files if ".json" in p.name]
            # Un JSON illeggibile è il resto di una scrittura interrotta: non si sa di chi è, si toglie
            if any(r is None or r.get("thread_id") == thread_id for r in records):
                _remove(files)


def clean() -> None:
    """Toglie le frasi scadute, e le più vecchie oltre il tetto di spazio."""
    with _LOCK:
        expired = _now_ms() - KEEP_HOURS * 3600 * 1000
        kept = []
        for stem, files in _phrases().items():
            if _made_at(stem) <= expired:
                _remove(files)
            else:
                kept.append((files, sum(p.stat().st_size for p in files)))
        total = sum(size for _, size in kept)
        for files, size in kept:
            if total <= MAX_BYTES:
                break
            _remove(files)
            total -= size


def enforce() -> None:
    """Con l'opzione spenta non resta nulla; accesa, valgono la scadenza e il tetto."""
    if enabled():
        clean()
    else:
        wipe()


def summary() -> Dict[str, Any]:
    """Quante frasi, quanto durano e quando scade la prima: dai nomi e dalle dimensioni, senza leggere le parole."""
    enforce()
    with _LOCK:
        kept = [(_made_at(stem), wav.stat().st_size) for stem, files in _phrases().items() if (wav := _complete(files))]
    oldest = kept[0][0] if kept else None
    return {
        "enabled": enabled(),
        "count": len(kept),
        "seconds": round(sum(size - _WAV_HEADER_BYTES for _, size in kept) / (2 * RATE), 1),
        "oldest_at": None if oldest is None else _iso(oldest),
        "next_expiry": None if oldest is None else _iso(oldest + KEEP_HOURS * 3600 * 1000),
    }


# --- La pulizia periodica ----------------------------------------------------------------------------

def _clean_every_hour(stop: threading.Event) -> None:
    while True:
        try:
            enforce()
        except Exception as e:
            logger.warning(f"Pulizia dell'audio delle chiamate non riuscita: {type(e).__name__}")
        if stop.wait(CLEAN_EVERY_SECONDS):
            return


def start_cleaner() -> None:
    """Pulisce subito e poi ogni ora, in un thread."""
    global _cleaner_stop
    if _cleaner_stop is None:
        _cleaner_stop = threading.Event()
        threading.Thread(target=_clean_every_hour, args=(_cleaner_stop,), name="call-audio-cleaner", daemon=True).start()


def stop_cleaner() -> None:
    global _cleaner_stop
    if _cleaner_stop is not None:
        _cleaner_stop.set()
        _cleaner_stop = None
