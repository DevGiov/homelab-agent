"""La sezione `voice` delle impostazioni (Web UI, scheda "Voce e modelli"): chi ascolta e chi legge.

Si ascolta con un modello del provider locale. Si legge con un modello dello stesso provider oppure con un server di
sintesi a parte (`SPEECH_URL`, per esempio il servizio `tts` di questo repository, che usa solo la CPU). L'indirizzo di quel
server sta solo nel `.env`: riceve il testo delle risposte, che può essere privato. Il resto vale subito, a ogni richiesta.
"""
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from app.core import runtime_settings as rs
from app.core.config import settings

logger = logging.getLogger("channels.voice")

SECTION_ID = "voice"
MODEL, SERVER = "model", "server"
MAX_NAME_CHARS = 200
SERVER_TIMEOUT_SECONDS = 2.0
MIN_PAUSE_MS, MAX_PAUSE_MS, PAUSE_MS = 300, 2000, 600
_LANGUAGE = re.compile(r"[a-z]{2,3}")


@dataclass(frozen=True)
class VoiceConfig:
    listen_model: str
    speech_engine: str
    speech_model: str
    voice_name: str
    server_voice: str
    language: str
    call_pause_ms: int

    @property
    def can_listen(self) -> bool:
        return bool(self.listen_model)

    @property
    def can_speak(self) -> bool:
        return bool(speech_url() if self.speech_engine == SERVER else self.speech_model)


def speech_url() -> str:
    return settings.speech_url.strip().rstrip("/")


def clean_name(value: Any) -> str:
    if not isinstance(value, str) or len(value.strip()) > MAX_NAME_CHARS or not value.strip().isprintable():
        raise rs.invalid(f"Il campo vuole un nome di al più {MAX_NAME_CHARS} caratteri, o vuoto.")
    return value.strip()


def _engine(value: Any) -> str:
    if value not in (MODEL, SERVER):
        raise rs.invalid(f"'speech_engine' vuole '{MODEL}' o '{SERVER}'.")
    if value == SERVER and not speech_url():
        raise rs.invalid("Non c'è un server di sintesi: imposta SPEECH_URL nel .env del backend.")
    return value


def _language(value: Any) -> str:
    text = value.strip().lower() if isinstance(value, str) else None
    if text is None or (text and not _LANGUAGE.fullmatch(text)):
        raise rs.invalid("La lingua vuole un codice come 'it' o 'en', o vuoto.")
    return text


def _pause(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_PAUSE_MS <= value <= MAX_PAUSE_MS:
        raise rs.invalid(f"La pausa di fine frase va da {MIN_PAUSE_MS} a {MAX_PAUSE_MS} millisecondi.")
    return value


def _strip(raw: Any) -> str:
    return str(raw or "").strip()


def server_voices() -> Optional[List[str]]:
    """Le voci del server di sintesi; None se non risponde."""
    try:
        res = httpx.get(f"{speech_url()}/audio/voices", timeout=SERVER_TIMEOUT_SECONDS)
        res.raise_for_status()
        return [str(v) for v in res.json()["voices"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        logger.warning(f"Voci del server di sintesi non lette: {type(e).__name__}")
        return None


def _status(r: rs.Resolved) -> Dict[str, Any]:
    from app.llm.providers import fallback_provider_name

    voices = server_voices() if speech_url() else None
    return {"provider": fallback_provider_name(), "server_configured": bool(speech_url()), "server_reachable": voices is not None, "server_voices": voices or []}


VOICE = rs.Section(
    id=SECTION_ID,
    fields=(rs.Field("listen_model", clean_name, attr="voice_model", from_env=_strip, default=""),
            rs.Field("speech_engine", _engine, default=MODEL),
            # Vuoto = lo stesso modello che ascolta
            rs.Field("speech_model", clean_name, default=""),
            rs.Field("voice_name", clean_name, attr="voice_name", from_env=_strip, default=""),
            rs.Field("server_voice", clean_name, default=""),
            rs.Field("language", _language, attr="voice_language", from_env=_strip, default=""),
            # Nella chiamata: dopo quanto silenzio la frase dell'utente è finita
            rs.Field("call_pause_ms", _pause, default=PAUSE_MS)),
    status=_status,
)

SECTIONS = (VOICE,)


def current() -> VoiceConfig:
    r = rs.snapshot(SECTION_ID)
    listen = r.value("listen_model")
    return VoiceConfig(listen, r.value("speech_engine"), r.value("speech_model") or listen, r.value("voice_name"),
                       r.value("server_voice"), r.value("language"), r.value("call_pause_ms"))
