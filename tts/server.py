"""Server di sintesi vocale con Piper, sulla sola CPU, con l'API di OpenAI che usa anche llama-server.

- `POST /v1/audio/speech` `{"input", "voice"?}` → WAV mono a 16 bit
- `GET /v1/audio/voices` → `{"voices": [...]}`; la prima è quella usata senza `voice`

Le voci sono i file `<nome>.onnx` di `VOICES_DIR`, scaricati nell'immagine. Il testo non finisce nei log. Il servizio sta nella
rete interna del compose, senza porte pubblicate: non ha autenticazione.
"""
import io
import json
import os
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY_BYTES = 64 * 1024
MAX_TEXT_CHARS = 5000


class Voices:
    """Le voci trovate in una cartella; ognuna si carica alla prima richiesta (circa mezzo secondo) e resta in memoria."""

    def __init__(self, folder, load):
        self.names = sorted(p.stem for p in Path(folder).glob("*.onnx"))
        self._folder, self._load, self._loaded = Path(folder), load, {}
        self._lock = threading.Lock()  # una sintesi alla volta: ognuna usa già tutti i core

    def wav(self, text: str, name: str) -> bytes:
        with self._lock:
            if name not in self._loaded:
                self._loaded[name] = self._load(str(self._folder / f"{name}.onnx"))
            out = io.BytesIO()
            with wave.open(out, "wb") as f:
                self._loaded[name].synthesize_wav(text, f)
            return out.getvalue()


def handler_for(voices: Voices):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _error(self, status: int, message: str) -> None:
            self.close_connection = True  # il corpo della richiesta può non essere stato letto
            self._send(status, json.dumps({"error": {"message": message}}).encode())

        def do_GET(self) -> None:
            if self.path == "/v1/audio/voices":
                return self._send(200, json.dumps({"voices": voices.names}).encode())
            self._error(404, "not found")

        def do_POST(self) -> None:
            if self.path != "/v1/audio/speech":
                return self._error(404, "not found")
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) > MAX_BODY_BYTES:
                return self._error(413, "body missing or too large")
            try:
                body = json.loads(self.rfile.read(int(length)))
                text, name = body["input"], body.get("voice") or voices.names[0]
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._error(400, "expected a JSON object with 'input'")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
                return self._error(400, f"'input' must be 1-{MAX_TEXT_CHARS} characters")
            if name not in voices.names:  # il nome diventa un percorso: solo quelli dell'elenco
                return self._error(400, "unknown voice")
            try:
                wav = voices.wav(text, name)
            except Exception as e:
                print(f"sintesi fallita: {type(e).__name__}", flush=True)
                return self._error(500, "synthesis failed")
            self._send(200, wav, "audio/wav")

        def log_message(self, *args) -> None:
            pass

    return Handler


def main() -> None:
    from piper_tts import PiperVoice

    voices = Voices(os.environ.get("VOICES_DIR", "/voices"), PiperVoice.load)
    if not voices.names:
        raise SystemExit("nessuna voce in VOICES_DIR")
    voices.wav("Pronto.", voices.names[0])  # la prima richiesta trova la voce già caricata
    print(f"voci: {', '.join(voices.names)}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8092"))), handler_for(voices)).serve_forever()


if __name__ == "__main__":
    main()
