#!/usr/bin/env python3
"""Un dispositivo finto, da riga di comando (docs/channels/DEVICES_DESIGN.md): manda un WAV a `/v1/devices/call` come un
microfono, stampa eventi e tempi e salva la risposta in un WAV; oppure manda un testo a `/v1/devices/message`.

Si usa con il Python del backend (`backend/.venv/bin/python scripts/device_sim.py ...`). La chiave del dispositivo si legge
dalla variabile DEVICE_KEY o da un file (`--key-file`), mai dalla riga di comando."""
import argparse
import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
import soundfile
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

RATE = 16000  # ciò che la chiamata vuole: PCM a 16 bit, mono, 16 kHz
CHUNK = RATE // 50  # 20 ms
KEY_VARIABLE = "DEVICE_KEY"


class Failed(Exception):
    pass


def resample(samples: np.ndarray, rate: int, target: int) -> np.ndarray:
    """Via FFT: lo spettro si tronca o si allunga con zeri, quindi senza aliasing."""
    if rate == target or not len(samples):
        return samples
    size = round(len(samples) * target / rate)
    return np.fft.irfft(np.fft.rfft(samples), size) * (size / len(samples))


def microphone(path: str) -> bytes:
    """Un WAV qualunque come lo manderebbe il dispositivo."""
    try:
        samples, rate = soundfile.read(path, dtype="float32", always_2d=True)
    except (soundfile.LibsndfileError, OSError) as e:
        raise Failed(f"Non riesco a leggere {path}: {e}") from None
    mono = resample(samples.mean(axis=1), rate, RATE)
    return (np.clip(mono, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def read_key(key_file: Optional[str]) -> str:
    try:
        key = Path(key_file).read_text() if key_file else os.environ.get(KEY_VARIABLE, "")
    except OSError as e:
        raise Failed(f"Chiave non letta: {e}") from None
    if not key.strip():
        raise Failed(f"Manca la chiave del dispositivo: mettila in {KEY_VARIABLE} o usa --key-file.")
    return key.strip()


def save_reply(path: str, pieces: List[Tuple[bytes, int]]) -> None:
    rate = pieces[0][1]
    audio = [resample(np.frombuffer(pcm, dtype="<i2") / 32768, piece_rate, rate) for pcm, piece_rate in pieces]
    soundfile.write(path, np.clip(np.concatenate(audio), -1.0, 1.0), rate, subtype="PCM_16")


async def call(url: str, key: str, phrase: bytes, timeout: float) -> List[Tuple[bytes, int]]:
    """Una chiamata con una sola frase. Restituisce l'audio della risposta."""
    address = "ws" + url.removeprefix("http") + "/v1/devices/call"  # http -> ws, https -> wss
    reply: List[Tuple[bytes, int]] = []
    started = time.monotonic()
    spoken_at = first_audio = None

    def log(text: str) -> None:
        print(f"[{time.monotonic() - started:6.2f}s] {text}", flush=True)

    async with connect(address, max_size=None) as socket:
        await socket.send(json.dumps({"type": "start", "device_key": key, "protocol": 1}))

        async def speak() -> None:
            """Il microfono: la frase al ritmo vero, poi silenzio finché la chiamata dura."""
            nonlocal spoken_at
            step, next_at = CHUNK * 2, time.monotonic()
            chunks = (phrase[i:i + step] for i in range(0, len(phrase), step))
            while True:
                chunk = next(chunks, None)
                if chunk is None:
                    if spoken_at is None:
                        spoken_at = time.monotonic()
                        log("frase finita")
                    chunk = bytes(step)
                await socket.send(chunk)
                next_at += CHUNK / RATE
                await asyncio.sleep(max(0.0, next_at - time.monotonic()))

        speaking, turn, rate = None, False, RATE
        try:
            async with asyncio.timeout(timeout):
                while True:
                    message = await socket.recv()
                    if isinstance(message, bytes):
                        if speaking:  # prima c'è il saluto
                            reply.append((message, rate))
                            if spoken_at is not None and first_audio is None:
                                first_audio = time.monotonic() - spoken_at
                        continue
                    event = json.loads(message)
                    kind = event["type"]
                    if kind == "audio":
                        rate = event["rate"]
                        continue
                    log(" ".join([kind, *(f"{k}={v!r}" for k, v in event.items() if k != "type")]))
                    if kind == "error":
                        raise Failed(event["message"])
                    if kind == "ended":
                        break
                    if kind == "clear":
                        reply.clear()
                    turn = turn or kind == "turn"
                    if kind == "state" and event["state"] == "listening":
                        if speaking is None:
                            speaking = asyncio.create_task(speak())
                        elif turn:
                            break
                    if kind in ("ignored", "notice"):  # non l'ha presa per una richiesta, o non l'ha capita
                        break
                await socket.send(json.dumps({"type": "end"}))
        except TimeoutError:
            raise Failed(f"Nessuna risposta entro {timeout:.0f} s.") from None
        finally:
            if speaking:
                speaking.cancel()
                await asyncio.gather(speaking, return_exceptions=True)
    if first_audio is not None:
        log(f"primo audio della risposta {first_audio:.2f} s dopo la fine della frase")
    return reply


def message(url: str, key: str, text: str, timeout: float) -> None:
    request = urllib.request.Request(f"{url}/v1/devices/message", data=json.dumps({"text": text}).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as e:
        raise Failed(f"Errore {e.code}: {e.read().decode(errors='replace')}") from None
    print(f"[{time.monotonic() - started:6.2f}s] conversazione {answer['thread_id']}\n{answer['text']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Un dispositivo finto per provare i dispositivi.")
    parser.add_argument("wav", nargs="?", help="la frase da dire (WAV, qualunque frequenza)")
    parser.add_argument("--text", help="un messaggio scritto, invece del WAV")
    parser.add_argument("--url", default="http://localhost:8090", help="indirizzo del backend (%(default)s)")
    parser.add_argument("--key-file", help=f"file con la chiave del dispositivo (senza, la variabile {KEY_VARIABLE})")
    parser.add_argument("--out", default="reply.wav", help="dove salvare la risposta (%(default)s)")
    parser.add_argument("--timeout", type=float, default=180.0, help="secondi al massimo (%(default)s)")
    args = parser.parse_args(argv)
    if (args.wav is None) == (args.text is None):
        parser.error("serve un WAV oppure --text")
    url = args.url.rstrip("/")
    try:
        key = read_key(args.key_file)
        if args.text is not None:
            message(url, key, args.text, args.timeout)
            return 0
        reply = asyncio.run(call(url, key, microphone(args.wav), args.timeout))
        if reply:
            save_reply(args.out, reply)
            print(f"Risposta salvata in {args.out}")
        else:
            print("Nessun audio di risposta.")
    except (Failed, OSError, WebSocketException) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
