"""Password salvate con scrypt (libreria standard). I parametri stanno nell'hash: si alzano senza invalidare quelle vecchie."""
import hashlib
import secrets
import threading
from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

MIN_CHARS = 10
MAX_CHARS = 200
_N, _R, _P = 2 ** 15, 8, 3  # circa 32 MB e un decimo di secondo


# Molti login insieme non devono occupare la memoria, i core e i thread con cui risponde tutto il resto: due calcolano,
# altri quattro aspettano, chi arriva dopo riprova
_slots = threading.BoundedSemaphore(2)
_places = threading.BoundedSemaphore(6)


class Busy(Exception):
    pass


@contextmanager
def place() -> Iterator[None]:
    """Un posto per controllare una password, o `Busy`. Da prendere prima di contare il tentativo."""
    if not _places.acquire(blocking=False):
        raise Busy
    try:
        yield
    finally:
        _places.release()


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${_derive(password, salt, _N, _R, _P).hex()}"


def matches(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    return secrets.compare_digest(_derive(password, bytes.fromhex(salt), int(n), int(r), int(p)), bytes.fromhex(digest))


@lru_cache(maxsize=1)
def nobody() -> str:
    """L'hash da confrontare quando il nome non esiste: la risposta ci mette lo stesso tempo."""
    return hash_password(secrets.token_hex(16))
