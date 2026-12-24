"""La sezione `voice` delle impostazioni (Web UI, scheda "Voce e modelli"): chi ascolta, chi legge e come.

Ognuno dei due è un modello del provider locale oppure un server a parte: `LISTEN_URL` trascrive e `SPEECH_URL` legge (per esempio
i servizi `stt` e `tts` di questo repository, che usano solo la CPU). Quegli indirizzi stanno solo nel `.env`: ricevono l'audio del
microfono e il testo delle risposte, che possono essere privati. Il resto vale subito, a ogni richiesta.
"""
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

import httpx

from app.core import runtime_settings as rs
from app.core.config import settings

logger = logging.getLogger("channels.voice")

SECTION_ID = "voice"
MODEL, SERVER = "model", "server"
ON, OFF = "on", "off"
MAX_NAME_CHARS = 200
MAX_VOCABULARY_CHARS = 2000
SERVER_TIMEOUT_SECONDS = 2.0
MIN_PAUSE_MS, MAX_PAUSE_MS, PAUSE_MS = 300, 2000, 600
_LANGUAGE = re.compile(r"[a-z]{2,3}")


@dataclass(frozen=True)
class VoiceConfig:
    listen_engine: str
    listen_model: str
    speech_engine: str
    speech_model: str
    voice_name: str
    server_voice: str
    language: str
    call_pause_ms: int
    vocabulary: str
    check_heard: bool
    keep_call_audio: bool

    @property
    def can_listen(self) -> bool:
        return bool(listen_url() if self.listen_engine == SERVER else self.listen_model)

    @property
    def can_speak(self) -> bool:
        return bool(speech_url() if self.speech_engine == SERVER else self.speech_model)


def speech_url() -> str:
    return settings.speech_url.strip().rstrip("/")


def listen_url() -> str:
    return settings.listen_url.strip().rstrip("/")


def clean_name(value: Any) -> str:
    if not isinstance(value, str) or len(value.strip()) > MAX_NAME_CHARS or not value.strip().isprintable():
        raise rs.invalid(f"Il campo vuole un nome di al più {MAX_NAME_CHARS} caratteri, o vuoto.")
    return value.strip()


def _engine(field: str, url: Callable[[], str], missing: str) -> Callable[[Any], str]:
    def clean(value: Any) -> str:
        if value not in (MODEL, SERVER):
            raise rs.invalid(f"'{field}' vuole '{MODEL}' o '{SERVER}'.")
        if value == SERVER and not url():
            raise rs.invalid(missing)
        return value
    return clean


def _vocabulary(value: Any) -> str:
    """Le parole dell'utente, separate da virgole o da righe: in una riga sola, senza ripetizioni."""
    if not isinstance(value, str) or len(value) > MAX_VOCABULARY_CHARS:
        raise rs.invalid(f"Il vocabolario è un testo di al più {MAX_VOCABULARY_CHARS} caratteri, con le parole separate da virgole.")
    words = [" ".join(w.split()) for w in re.split(r"[,;\n]", value)]
    return ", ".join(dict.fromkeys(w for w in words if w))


def _switch(value: Any) -> str:
    if value not in (ON, OFF):
        raise rs.invalid(f"Il campo vuole '{ON}' o '{OFF}'.")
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


def _apply() -> None:
    from app.channels import call_audio  # qui e non in cima: call_audio legge queste impostazioni

    call_audio.enforce()  # spenta: l'audio conservato si cancella subito


def server_voices() -> Optional[List[str]]:
    """Le voci del server di sintesi; None se non risponde."""
    try:
        res = httpx.get(f"{speech_url()}/audio/voices", timeout=SERVER_TIMEOUT_SECONDS)
        res.raise_for_status()
        return [str(v) for v in res.json()["voices"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        logger.warning(f"Voci del server di sintesi non lette: {type(e).__name__}")
        return None


def _listening_server_answers() -> bool:
    try:
        return httpx.get(f"{listen_url()}/models", timeout=SERVER_TIMEOUT_SECONDS).status_code == 200
    except httpx.HTTPError as e:
        logger.warning(f"Il server di trascrizione non risponde: {type(e).__name__}")
        return False


def _status(r: rs.Resolved) -> Dict[str, Any]:
    from app.llm.providers import fallback_provider_name

    voices = server_voices() if speech_url() else None
    return {"provider": fallback_provider_name(), "server_configured": bool(speech_url()), "server_reachable": voices is not None, "server_voices": voices or [],
            "listen_server_configured": bool(listen_url()), "listen_server_reachable": bool(listen_url()) and _listening_server_answers()}


VOICE = rs.Section(
    id=SECTION_ID,
    fields=(rs.Field("listen_engine", _engine("listen_engine", listen_url, "Non c'è un server di trascrizione: imposta LISTEN_URL nel .env del backend."),
                     default=MODEL),
            rs.Field("listen_model", clean_name, attr="voice_model", from_env=_strip, default=""),
            rs.Field("speech_engine", _engine("speech_engine", speech_url, "Non c'è un server di sintesi: imposta SPEECH_URL nel .env del backend."),
                     default=MODEL),
            # Vuoto = lo stesso modello che ascolta
            rs.Field("speech_model", clean_name, default=""),
            rs.Field("voice_name", clean_name, attr="voice_name", from_env=_strip, default=""),
            rs.Field("server_voice", clean_name, default=""),
            rs.Field("language", _language, attr="voice_language", from_env=_strip, default=""),
            # Nella chiamata: dopo quanto silenzio la frase dell'utente è finita
            rs.Field("call_pause_ms", _pause, default=PAUSE_MS),
            # I nomi che un riconoscitore sbaglia: il controllo di ciò che si è sentito li conosce (app.channels.hearing)
            rs.Field("vocabulary", _vocabulary, default=""),
            rs.Field("check_heard", _switch, default=ON),
            # Le frasi delle chiamate, per un giorno (app.channels.call_audio)
            rs.Field("keep_call_audio", _switch, default=OFF)),
    apply=_apply,
    status=_status,
)

SECTIONS = (VOICE,)


def current() -> VoiceConfig:
    r = rs.snapshot(SECTION_ID)
    listen = r.value("listen_model")
    return VoiceConfig(r.value("listen_engine"), listen, r.value("speech_engine"), r.value("speech_model") or listen, r.value("voice_name"),
                       r.value("server_voice"), r.value("language"), r.value("call_pause_ms"), r.value("vocabulary"), r.value("check_heard") == ON,
                       r.value("keep_call_audio") == ON)
