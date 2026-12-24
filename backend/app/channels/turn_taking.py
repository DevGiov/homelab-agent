"""Quando l'utente parla e quando ha finito, in una chiamata: il microfono arriva a pezzi, escono frasi intere.

Il rilevatore è Silero VAD v6.3 (`silero_vad/`, licenza MIT), una rete di 2 MB che gira su un solo core: dice quanto è probabile
che 32 ms di audio contengano voce. Attorno, `Endpointer` decide l'inizio (abbastanza voce di fila da non essere un colpo di
tosse) e la fine (una pausa lunga `pause_ms`)."""
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import numpy as np

RATE = 16_000  # la frequenza del rilevatore, e quella con cui il browser manda il microfono
FRAME = 512  # campioni per decisione: 32 ms
FRAME_MS = 1000 * FRAME // RATE
_CONTEXT = 64  # il modello vuole davanti a ogni pezzo la coda di quello prima

VOICE = 0.5  # da qui in su è voce
QUIET = 0.35  # sotto è silenzio; in mezzo non si cambia idea
START_MS = 192  # voce di fila perché sia una frase: 6 pezzi
# Mentre parla l'agente ne serve di più, ma non tanta da perdere uno «stop»: a seconda di dove cadono i pezzi ne riempie solo 8
INTERRUPT_MS = 256
BEFORE_MS = 700  # audio tenuto da prima dell'inizio: la prima sillaba è spesso sotto la soglia
MAX_MS = 60_000  # una frase più lunga si chiude qui

_MODEL = Path(__file__).parent / "silero_vad" / "silero_vad.onnx"
_session = None
_session_lock = threading.Lock()


def _load():
    """La rete, caricata una volta: non ha stato, quello sta in chi la usa."""
    global _session
    with _session_lock:
        if _session is None:
            import onnxruntime

            options = onnxruntime.SessionOptions()
            options.inter_op_num_threads = options.intra_op_num_threads = 1
            _session = onnxruntime.InferenceSession(str(_MODEL), options, providers=["CPUExecutionProvider"])
        return _session


class VoiceDetector:
    def __init__(self) -> None:
        self._net = _load()
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(_CONTEXT, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        """La probabilità che `frame` (FRAME campioni a 16 bit) sia voce. I pezzi vanno dati in ordine."""
        samples = np.concatenate([self._context, frame.astype(np.float32) / 32768])
        self._context = samples[-_CONTEXT:]
        out, self._state = self._net.run(None, {"input": samples[None], "state": self._state, "sr": np.array(RATE, dtype=np.int64)})
        return float(out[0, 0])


@dataclass(frozen=True)
class Heard:
    """`samples` None: l'utente ha cominciato a parlare. Con i campioni (16 bit, mono, `RATE`): ha finito la frase."""
    samples: Optional[np.ndarray] = None


class Endpointer:
    def __init__(self, pause_ms: int, detector=None) -> None:
        self._detect = detector or VoiceDetector()
        self._pause = max(1, round(pause_ms / FRAME_MS))
        self._rest = b""
        self._before: deque = deque(maxlen=BEFORE_MS // FRAME_MS)
        self._voiced = 0
        self._phrase: List[np.ndarray] = []
        self._silence = 0

    @property
    def speaking(self) -> bool:
        return bool(self._phrase)

    def finish(self) -> Heard:
        """Chiude la frase in corso così com'è: il microfono non manda più niente."""
        phrase, self._phrase = self._phrase, []
        return Heard(np.concatenate(phrase))

    def feed(self, pcm: bytes, interrupting: bool = False) -> List[Heard]:
        """Il microfono, a pezzi di qualunque lunghezza. `interrupting`: l'agente sta parlando."""
        data = self._rest + pcm
        size = FRAME * 2
        whole = len(data) - len(data) % size
        self._rest = data[whole:]
        events = []
        for at in range(0, whole, size):
            event = self._frame(np.frombuffer(data, dtype="<i2", count=FRAME, offset=at), interrupting)
            if event:
                events.append(event)
        return events

    def _frame(self, frame: np.ndarray, interrupting: bool) -> Optional[Heard]:
        p = self._detect(frame)
        if not self._phrase:
            self._before.append(frame)
            self._voiced = self._voiced + 1 if p >= VOICE else 0 if p < QUIET else self._voiced
            if self._voiced * FRAME_MS < (INTERRUPT_MS if interrupting else START_MS):
                return None
            self._phrase, self._silence = list(self._before), 0
            self._before.clear()
            self._voiced = 0
            return Heard()
        self._phrase.append(frame)
        self._silence = 0 if p >= VOICE else self._silence + 1 if p < QUIET or self._silence else 0
        if self._silence < self._pause and len(self._phrase) * FRAME_MS < MAX_MS:
            return None
        return self.finish()
