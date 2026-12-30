"""Precedenza alla conversazione sul provider locale (TASKS_DESIGN 5.2, opzione A; T1_CONTRACT, punto 4).

Un modello locale può servire una richiesta alla volta: una chiamata di un task di 30 s farebbe aspettare 30 s la domanda
dell'utente. Ogni chiamata al provider locale (quello di ripiego) passa da qui, in `LLMProvider.chat`, con una di due
classi:

- **interattiva** (ogni chiamata fuori da un task: i turni della conversazione, i titoli, il router): non aspetta mai
  qui. Al massimo il server la serve dopo la chiamata del task già partita, che non si interrompe;
- **di task** (`task_id_var` impostata dal lavoratore del task): prima di partire aspetta finché c'è una chiamata
  interattiva in corso o in attesa del server, e per `INTERACTIVE_GRACE_SECONDS` dopo l'ultima, così non si infila tra
  due chiamate dello stesso turno (il router e la risposta). Le chiamate dei task passano una alla volta.
- **di fondo** (`background_var` impostata, per esempio dalla percezione): la precedenza più bassa. Aspetta le
  conversazioni e anche i task, in corso o in attesa, e parte una alla volta.

**Con più posti** (il modello caricato ne dichiara più di uno, `LLMProvider.parallel_slots`) uno resta sempre alla
conversazione, e negli altri un task o un lavoro di fondo va avanti anche mentre lei risponde, senza la pausa. Con due
posti: una chiamata interattiva e una di task insieme; con due conversazioni in corso il task aspetta. Durante una
chiamata a voce vale la regola di un posto solo: lì mezzo secondo in più si sente.

Le chiamate ai provider cloud non passano dal semaforo. Una chiamata di task che aspetta si arrende se la sessione del
task viene fermata (annullamento), una di fondo se lo dice la sua funzione: `GateAborted`.
"""
import contextvars
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

from app.agent import guest_gate
from app.agent.stream_session import current_session_var

# L'id del task che il lavoratore sta eseguendo: le chiamate fatte nel suo contesto sono di classe "task"
task_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("task_id", default=None)

# Impostata da chi fa un lavoro di fondo: la funzione dice se chi aspetta deve rinunciare
background_var: contextvars.ContextVar[Optional[Callable[[], bool]]] = contextvars.ContextVar("background", default=None)

# Dopo l'ultima chiamata interattiva un task aspetta ancora un poco: il turno che l'ha fatta di solito ne fa un'altra
INTERACTIVE_GRACE_SECONDS = 1.0
_POLL_SECONDS = 0.1


class GateAborted(Exception):
    """La chiamata che aspettava il suo turno non parte: il task o il lavoro di fondo è stato fermato."""


class PriorityGate:
    def __init__(self, grace_seconds: Optional[float] = None) -> None:
        self._cond = threading.Condition()
        self._interactive = 0
        self._task_calls = 0
        self._tasks_waiting = 0
        self._background_calls = 0
        self._last_interactive = float("-inf")
        self._last_task = float("-inf")
        self._grace = grace_seconds

    @property
    def grace(self) -> float:
        return INTERACTIVE_GRACE_SECONDS if self._grace is None else self._grace

    @contextmanager
    def interactive(self) -> Iterator[None]:
        with self._cond:
            self._interactive += 1
        try:
            yield
        finally:
            with self._cond:
                self._interactive -= 1
                self._last_interactive = time.monotonic()
                self._cond.notify_all()

    def _no_room(self, slots: int) -> bool:
        """Con più posti: un'altra chiamata non interattiva toglierebbe quello della conversazione, o non ne resta uno."""
        others = self._task_calls + self._background_calls
        return others >= slots - 1 or self._interactive + others >= slots

    def _task_wait(self, slots: int = 1) -> Optional[float]:
        """None se la chiamata di un task può partire, altrimenti quanto aspettare prima di riguardare."""
        if slots > 1:
            return _POLL_SECONDS if self._no_room(slots) else None
        if self._interactive or self._task_calls or self._background_calls:
            return _POLL_SECONDS
        remaining = self.grace - (time.monotonic() - self._last_interactive)
        return remaining if remaining > 0 else None

    def _background_wait(self, slots: int = 1) -> Optional[float]:
        """Come `_task_wait`, ma cede il passo anche ai task: non si infila tra due chiamate di un task."""
        if slots > 1:
            return _POLL_SECONDS if self._tasks_waiting or self._no_room(slots) else None
        if self._interactive or self._task_calls or self._tasks_waiting or self._background_calls:
            return _POLL_SECONDS
        remaining = self.grace - (time.monotonic() - max(self._last_interactive, self._last_task))
        return remaining if remaining > 0 else None

    @contextmanager
    def task(self, aborted: Callable[[], bool] = lambda: False, slots: int = 1) -> Iterator[None]:
        with self._cond:
            self._tasks_waiting += 1
            try:
                while (wait := self._task_wait(slots)) is not None:
                    if aborted():
                        raise GateAborted()
                    self._cond.wait(timeout=min(wait, _POLL_SECONDS))
            finally:
                self._tasks_waiting -= 1
            self._task_calls += 1
        try:
            yield
        finally:
            with self._cond:
                self._task_calls -= 1
                self._last_task = time.monotonic()
                self._cond.notify_all()

    @contextmanager
    def background(self, aborted: Callable[[], bool] = lambda: False, slots: int = 1) -> Iterator[None]:
        with self._cond:
            while (wait := self._background_wait(slots)) is not None:
                if aborted():
                    raise GateAborted()
                self._cond.wait(timeout=min(wait, _POLL_SECONDS))
            self._background_calls += 1
        try:
            yield
        finally:
            with self._cond:
                self._background_calls -= 1
                self._cond.notify_all()

    def busy(self) -> dict:
        with self._cond:
            return {"interactive": self._interactive, "task": self._task_calls}


GATE = PriorityGate()


def _task_stopped() -> bool:
    sess = current_session_var.get()
    return bool(sess and sess.is_stopped())


def _in_voice_call() -> bool:
    from app.channels import call
    return call.active()


@contextmanager
def provider_call(local: bool, slots: Callable[[], int] = lambda: 1, model: Optional[str] = None) -> Iterator[None]:
    """Il passaggio di una chiamata: libero per i provider cloud, con la sua classe per quello locale. `slots`: quante
    richieste insieme serve il modello; si chiede solo per un task o un lavoro di fondo, una volta, prima di aspettare. `model`: quello della chiamata."""
    if not local:
        yield
        return
    if aborted := background_var.get():
        with GATE.background(aborted, 1 if _in_voice_call() else slots()):
            yield
        return
    if task_id_var.get():
        room = 1 if _in_voice_call() else slots()
        # Con due posti uno è della conversazione: un utente nell'altro farebbe aspettare il task per tutta la sua risposta
        guest_gate.preempt(everyone=room < 3, model=model)
        with GATE.task(_task_stopped, room):
            yield
        return
    guest_gate.preempt(model=model)  # anche un'automazione: il turno di un utente lascia il posto
    with GATE.interactive():
        yield
