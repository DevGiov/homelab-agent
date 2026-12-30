"""La chiamata: si parla con l'agente dalla Web UI, su un WebSocket (docs/channels/VOICE_DESIGN.md, sezione 3).

Il browser manda il microfono (PCM a 16 bit, mono, 16 kHz); da qui escono eventi JSON e, dopo ogni evento `audio`, un messaggio
binario con il suo PCM. Una frase dell'utente è un turno normale della conversazione, con il canale `voice`: la risposta è breve,
e i turni che lavorano diventano task in background (`tasks.delegation_other`), che la chiamata annuncia quando finiscono.

Tre attività insieme: `_listen` legge il microfono, `_converse` trascrive una frase alla volta e fa partire le risposte,
`_tell_news` dice le novità dei task alla prima pausa. Tutto lo stato si tocca solo dal ciclo di eventi; ciò che blocca
(modello, sintesi, database) gira in un thread.

Se l'utente l'ha scelto, l'audio di ogni frase si conserva per un giorno (app.channels.call_audio), senza far aspettare la
risposta.

Quando l'utente parla sopra, la voce si sospende subito (`hold`). Poi si guarda che cosa ha detto (app.channels.hearing): una
richiesta annulla la risposta (`clear`), «stop» la annulla senza altra risposta, un rumore o un «ok» la fanno riprendere da dove
era (`resume`).

Parlano da qui la Web UI e i dispositivi: ciò che cambia da un ingresso all'altro sta in `CallProfile`, e `serve` tiene una
chiamata per ingresso."""
import asyncio
import contextvars
import json
import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import numpy as np
from starlette.websockets import WebSocketDisconnect

from app.agent import guest_gate, mode_router, warmup
from app.agent.nodes.delegate import FIXED_REPLY
from app.agent.stream_session import StreamSession
from app.api import agent_runner
from app.channels import call_audio, call_news, hearing, voice, voice_config
from app.channels.base import VOICE
from app.channels.speech import SpokenStream
from app.channels.turn_taking import RATE, Endpointer, Heard
from app.llm import providers
from app.security import detectors, flows
from app.security.flows import FlowDenied, Label, Tag

logger = logging.getLogger("channels.call")

# La lunghezza segue la richiesta: con un tetto unico di 40 parole "approfondisci" riceveva 30 parole a qualunque livello di
# ragionamento. "Spoken aloud, like a person talking" faceva scrivere le cifre in lettere a un modello compresso, e sbagliarle
STYLE = (
    "This is a phone call: your answer will be read aloud as it is written, and the user can interrupt you at any time. Match its "
    "length to the request. A fact, a confirmation or small talk: one or two short sentences. A question that asks to explain or "
    "describe something: about 60-90 words. When the user asks for more, for details, or to go deeper: about 150-200 words that add "
    "new facts, examples or numbers, without repeating what you already said. Start with the answer itself, use short connected "
    "sentences, and stop when the content is over: no closing offers or questions such as \"if you want, I can...\". Write every "
    "word in the user's language, except names and technical terms that have no translation. Plain text only: no Markdown, lists, "
    "tables, code, links, emoji or ids. Numbers, years and times stay in digits, as in \"nel 1998\", \"alle 17:30\", \"6,6 GB\". The "
    "user's words come from speech recognition: if one looks wrong, understand it from the context."
)
READY = "Dimmi pure."
DELEGATED = "Ci penso io: ti avviso appena ho finito."
APPROVAL = "Per questo serve la tua conferma: la trovi nella chat."
NOT_ALOUD = "Questo non lo leggo ad alta voce: è nella chat."
FAILED = "Non ci sono riuscito: i dettagli sono nella chat."
PRIVATE_DATA = "È un dato privato, lo trovi nell'app."
TAKEN_OVER = "La chiamata continua su un altro dispositivo."
WEB = "web"  # l'ingresso della Web UI (`serve`); gli altri sono gli id dei dispositivi
QUEUED = "La conversazione sta ancora lavorando: rispondo appena finisce."
NOT_HEARD = "Ci ho messo troppo a trascrivere l'ultima frase: ripetila."
# Nel silenzio prima della risposta: (secondi dalla fine della frase, cosa dire). Di solito la voce parte in 3-4 secondi. La seconda serve a una ricerca sul web
WAITING = ((4.0, ("Vediamo.", "Un attimo.", "Fammi vedere.")), (10.0, ("Ci sto ancora lavorando.",)))

NEWS_INTERVAL = 2.0
NEWS_PAUSE = 1.0  # silenzio prima di una novità: non si parla sopra a chi sta riprendendo fiato
IDLE_SECONDS = 600.0  # senza parole per così tanto la chiamata si chiude: tiene acceso il microfono e un modello in memoria
QUEUE_WAIT_SECONDS = 300.0
UNFINISHED_SECONDS = 4.0  # quanto si aspetta il resto di una frase lasciata a metà («Scusa, intendevo...»)
MIC_GAP_SECONDS = 2.0  # il microfono manda anche il silenzio: se tace del tutto a metà di una frase (una telefonata, le cuffie staccate), la frase finisce lì
TRANSCRIBE_SECONDS = 30.0  # una frase dura al massimo un minuto, e il server la trascrive molto più in fretta
SAYING_CHARS = 400  # quanto di ciò che si sta leggendo vede il controllo, per riconoscerlo se torna dal microfono
_ANSWER_TAG = flows.tag_of(Label.PRIVATE, "risposta letta ad alta voce")
_POLL = 0.1
# L'audio che arriva: il rilevatore della voce gira sul ciclo di eventi (circa 10 ms per 2 s di audio), e senza un limite un
# client che manda più in fretta di quanto si parli lo fermerebbe per tutti. La Web UI manda pezzi di 64 ms
MAX_MESSAGE_SECONDS = 2.0
MAX_AHEAD_SECONDS = 10.0  # oltre l'orologio dall'inizio: una pagina sospesa, quando riparte, manda insieme ciò che ha trattenuto
MAX_PHRASES = 16  # frasi finite che aspettano di essere trascritte
TOO_LONG = "Chiamata chiusa: troppo audio in un solo messaggio."
TOO_FAST = "Chiamata chiusa: l'audio arriva più in fretta di quanto si parli."
TOO_MANY = "Chiamata chiusa: troppe frasi in attesa di essere capite."


class HungUp(Exception):
    """La chiamata è finita: `reason` è per l'utente, vuoto se ha chiuso lui."""


@dataclass(frozen=True)
class CallOptions:
    """Come un messaggio scritto nella stessa conversazione: conversazione, modello e livello."""
    thread_id: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    sensitivity: Optional[str] = None
    reasoning_effort: Optional[str] = None


def _same_conversation(thread_id: Optional[str]) -> Tuple[Optional[str], Dict[str, Any]]:
    return thread_id, {}


@dataclass(frozen=True)
class CallProfile:
    """Ciò che di una chiamata cambia secondo l'ingresso. I valori iniziali sono quelli della Web UI, dove chi parla è davanti
    alla sua conversazione; quello di un dispositivo lo dà `app.devices.profile`. Tutto si chiama fuori dal ciclo di eventi."""
    # L'etichetta più alta che si dice ad alta voce. La Web UI non ha un limite suo: un segreto lo ferma la voce
    clearance: Callable[[], Label] = field(default=lambda: Label.SECRET)
    # La conversazione della prossima frase e gli altri argomenti del suo turno
    turn: Callable[[Optional[str]], Tuple[Optional[str], Dict[str, Any]]] = field(default=_same_conversation)
    approval: Callable[[], str] = field(default=lambda: APPROVAL)  # cosa dire di un turno fermo su una conferma
    announces: Callable[[Dict[str, Any]], bool] = field(default=lambda task: True)  # quali lavori dire quando finiscono
    news: Callable[[Dict[str, Any]], Tuple[str, Tag]] = field(default=lambda task: call_news.spoken(task))
    revoked: Callable[[], Optional[str]] = field(default=lambda: None)  # perché l'ingresso non può continuare


class Call:
    def __init__(self, socket: Any, options: CallOptions, profile: CallProfile = CallProfile()) -> None:  # noqa: B008
        self.socket = socket
        self.profile = profile
        self.entry = WEB  # da dove si chiama: lo dice `serve`
        self._options = options
        self.thread_id = options.thread_id
        config = voice_config.current()
        self._ears = Endpointer(config.call_pause_ms)
        # Deciso all'inizio e detto nella barra: accenderla a chiamata in corso non vale per questa
        self._keeps_audio = config.keep_call_audio
        self._call_id = uuid.uuid4().hex
        self._storing: Set[asyncio.Task] = set()
        self._phrases: asyncio.Queue = asyncio.Queue(MAX_PHRASES)
        self._answer: Optional[asyncio.Task] = None
        self._submission: Optional[asyncio.Future] = None  # il messaggio mandato alla conversazione, finché il suo turno lavora
        self._loop = asyncio.get_running_loop()
        self._hung_up: asyncio.Future = self._loop.create_future()
        self._cut: Optional[str] = None
        self._understanding = False  # una frase si sta trascrivendo o controllando
        self._said: List[str] = []  # le parole di una frase non ancora finita
        self._question = ""  # la richiesta a cui si sta rispondendo
        self._saying: List[Tuple[str, Tag]] = []  # ciò che si sta leggendo, con la sua etichetta
        self._audible = False  # l'utente ne ha già sentito qualcosa: pronta ma sospesa, per lui la risposta non è cominciata
        self._turn = 0  # cambia a ogni interruzione: l'audio sintetizzato per il turno prima non parte più
        self._sending = asyncio.Lock()
        self._sound_ends = 0.0  # quando finirà ciò che il browser ha da suonare (orologio monotono)
        self._held_at: Optional[float] = None
        self._last_voice = self._last_words = time.monotonic()  # qualunque voce o rumore; parole dette all'agente
        self._waits = 0
        self._fillers: Dict[str, List[tuple]] = {}  # l'audio di `WAITING`, pronto: sintetizzarlo allora allungherebbe il silenzio
        self._news: Optional[call_news.TaskNews] = None
        self._state = ""

    # --- vita della chiamata -------------------------------------------------------------------

    def hang_up(self, reason: str) -> None:
        if not self._hung_up.done():
            self._hung_up.set_result(reason)

    def cut(self, reason: str) -> None:
        """L'ingresso non vale più: da qui non esce né entra altro. I suoi turni li ritira `revoke`. Si può chiamare da
        qualunque thread."""
        self._cut = reason
        self._loop.call_soon_threadsafe(self.hang_up, reason)

    async def _until_hung_up(self) -> None:
        raise HungUp(await self._hung_up)

    async def run(self) -> str:
        """Fino alla fine della chiamata. Restituisce il motivo, vuoto se ha chiuso l'utente. Un turno in corso non si
        ferma (lo ferma solo `revoke`): la risposta resta nella conversazione."""
        jobs = [asyncio.create_task(job()) for job in (
            self._listen, self._start, self._converse, self._tell_news, self._watch_silence, self._until_hung_up)]
        try:
            # `_start` finisce da sola; le altre solo se la chiamata è chiusa o per un errore
            while True:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    jobs.remove(job)
                    job.result()
        except HungUp as e:
            return str(e)
        finally:
            running = [*jobs, *([self._answer] if self._answer else [])]
            for job in running:
                job.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            if self._submission is not None:  # il turno che stava nascendo dà ancora un nome alla conversazione
                await asyncio.gather(self._submission, return_exceptions=True)
            await asyncio.gather(*self._storing, return_exceptions=True)
            call_audio.forget(self._call_id)

    def _store(self, work: Callable, *args: Any, **kwargs: Any) -> None:
        """Un lavoro sui file dell'audio, in un thread: la risposta non lo aspetta."""
        task = asyncio.create_task(asyncio.to_thread(work, *args, **kwargs))
        self._storing.add(task)
        task.add_done_callback(self._storing.discard)

    async def _start(self) -> None:
        """Scalda ciò che la prima frase troverebbe freddo: il modello che ascolta (fino a una decina di secondi), l'elenco dei
        tool del router, il modello della conversazione. Il saluto dice all'utente che può parlare."""
        await self._say_state("preparing")
        threading.Thread(target=contextvars.copy_context().run, args=(self._warm_model, self.thread_id), name="call-warm", daemon=True).start()
        self._news = await asyncio.to_thread(call_news.TaskNews)
        (_, hello), _, _ = await asyncio.gather(asyncio.to_thread(self._synthesize, READY, flows.PUBLIC_TAG),
                                           asyncio.to_thread(self._warm_ears),
                                           asyncio.to_thread(mode_router.get_dynamic_capabilities_summary))
        await self._send({"type": "ready", "keeps_audio": self._keeps_audio})
        await self._play(hello, self._turn)
        for text in (text for _, texts in WAITING for text in texts):
            self._fillers[text] = (await asyncio.to_thread(self._synthesize, text, flows.PUBLIC_TAG))[1]
        await self._until_silent()
        await self._rest()

    def _warm_model(self, thread_id: Optional[str]) -> None:
        """Il modello della conversazione e, nella sua cache, le istruzioni che la prima domanda gli farebbe rileggere, nell'ordine
        in cui serviranno. La chiamata non aspetta."""
        o = self._options
        hearing.warm(thread_id, o.provider, o.model, o.sensitivity)
        try:
            name, model = agent_runner.turn_selection(thread_id, o.provider, o.model)
            with providers.use_provider(providers.require_provider(name)):
                warmup.warm_call(model, STYLE, agent_runner._input_tag(thread_id or "", "", None, o.sensitivity, incognito=True), o.reasoning_effort)
        except providers.ProviderUnavailableError:
            pass  # lo dirà la prima risposta

    @staticmethod
    def _warm_ears() -> None:
        """Mezzo secondo di silenzio: la risposta arriva solo a modello caricato."""
        try:
            voice.transcribe_samples(np.zeros(RATE // 2, dtype=np.float32), RATE, flows.PUBLIC_TAG)
        except voice.VoiceUnavailable as e:
            raise HungUp(str(e)) from None
        except voice.VoiceError:
            pass  # non ha sentito parole, come deve

    async def _watch_silence(self) -> None:
        while True:
            await asyncio.sleep(5)
            if self._quiet() and time.monotonic() - max(self._last_words, self._sound_ends) > IDLE_SECONDS:
                raise HungUp("Chiamata chiusa: nessuno parlava da dieci minuti.")

    # --- ascoltare -----------------------------------------------------------------------------

    async def _listen(self) -> None:
        receiving: Optional[asyncio.Future] = None
        started, received = time.monotonic(), 0.0  # secondi di audio arrivati dall'inizio
        try:
            while True:
                receiving = receiving or asyncio.ensure_future(self.socket.receive())
                done, _ = await asyncio.wait([receiving], timeout=MIC_GAP_SECONDS if self._ears.speaking else None)
                if not done:
                    await self._on_voice(self._ears.finish())
                    continue
                message, receiving = receiving.result(), None
                if message["type"] == "websocket.disconnect":
                    raise HungUp("")
                if message.get("bytes"):
                    seconds = len(message["bytes"]) / (2 * RATE)  # PCM a 16 bit, mono
                    received += seconds
                    if seconds > MAX_MESSAGE_SECONDS:
                        raise HungUp(TOO_LONG)
                    if received > time.monotonic() - started + MAX_AHEAD_SECONDS:
                        raise HungUp(TOO_FAST)
                    for heard in self._ears.feed(message["bytes"], interrupting=self._talking()):
                        await self._on_voice(heard)
                elif message.get("text") and _kind(message["text"]) == "end":
                    raise HungUp("")
        finally:
            if receiving is not None:
                receiving.cancel()

    async def _on_voice(self, heard: Heard) -> None:
        self._last_voice = time.monotonic()
        if heard.samples is None:
            await self._hold()
        else:
            await self._say_state("thinking")
            try:
                self._phrases.put_nowait((heard.samples, time.monotonic()))
            except asyncio.QueueFull:
                raise HungUp(TOO_MANY) from None

    async def _converse(self) -> None:
        """Una frase alla volta. Se l'utente riprende a parlare prima che la si sia capita, non aveva finito: le parole si uniscono
        a quelle dopo, invece di rispondere a mezza domanda."""
        while True:
            try:
                samples, ended = await asyncio.wait_for(self._phrases.get(), UNFINISHED_SECONDS if self._said else None)
            except asyncio.TimeoutError:
                if self._ears.speaking:
                    continue
                if self._doing() != "idle":
                    # Non è andato avanti, e spesso era un rumore («e come»): non vale la risposta che si stava dando
                    await self._ignore(" ".join(self._said))
                else:
                    await self._answer_to(" ".join(self._said), time.monotonic())
                continue
            self._understanding = True
            try:
                heard = await self._understand(samples)
            finally:
                self._understanding = False
            if self._ears.speaking or not self._phrases.empty():
                continue
            if heard is None:
                await self._resume()
            elif heard.kind == hearing.UNFINISHED:
                self._said, self._last_words = [heard.text], time.monotonic()
                await self._say_state("listening")
            elif heard.kind == hearing.ASIDE:
                await self._ignore(heard.text)
            elif heard.kind == hearing.STOP and (self._talking() or self._answering()):
                self._said, self._last_words = [], time.monotonic()
                await self._send({"type": "heard", "text": heard.text})
                await self._interrupt()
                await self._rest()
            else:
                await self._answer_to(heard.text, ended, " ".join(self._said))

    async def _ignore(self, words: str) -> None:
        self._said = []
        await self._send({"type": "ignored", "text": words})
        await self._resume()

    async def _understand(self, samples: np.ndarray) -> Optional[hearing.Heard]:
        """Che cosa ha detto l'utente finora, e che cosa farne. None: solo un rumore, o ha ripreso a parlare."""
        since, words = call_audio.mark(), ""
        try:
            words = await asyncio.wait_for(
                asyncio.to_thread(voice.transcribe_samples, samples.astype(np.float32) / 32768, RATE,
                                  flows.tag_of(Label.PRIVATE, "microfono della chiamata")), TRANSCRIBE_SECONDS)
            self._said.append(words)
        except voice.VoiceUnavailable as e:
            await self._send({"type": "notice", "message": str(e)})
        except asyncio.TimeoutError:
            await self._send({"type": "notice", "message": NOT_HEARD})
        except voice.VoiceError:
            pass  # un rumore
        doing, heard = self._doing(), None
        if self._said and not self._ears.speaking and self._phrases.empty():
            heard = await asyncio.to_thread(hearing.check, " ".join(self._said), self._situation(), thread_id=self.thread_id, provider=self._options.provider,
                                            model=self._options.model, sensitivity=self._options.sensitivity)
        if self._keeps_audio:
            self._store(call_audio.save, samples, since=since, call_id=self._call_id, thread_id=self.thread_id, heard=words,
                        kind=heard.kind if heard else "", text=heard.text if heard else "", situation=doing)
        return heard

    def _doing(self) -> str:
        return "saying" if self._talking() and self._audible else "preparing" if self._answering() else "idle"

    def _situation(self) -> hearing.Situation:
        doing = self._doing()
        if doing == "saying":
            return hearing.Situation("saying", " ".join(text for text, _ in self._saying)[-SAYING_CHARS:],
                                     flows.join(*(tag for _, tag in self._saying)))
        return hearing.Situation("preparing the answer to", self._question) if doing == "preparing" else hearing.WAITING

    # --- rispondere ----------------------------------------------------------------------------

    async def _answer_to(self, words: str, ended: float, original: str = "") -> None:
        self._said, self._last_words = [], time.monotonic()
        changed = original and _plain(original) != _plain(words)
        await self._send({"type": "heard", "text": words, **({"original": original} if changed else {})})
        await self._interrupt()
        self._question = words
        self._answer = asyncio.create_task(self._reply(words, ended))

    async def _reply(self, words: str, ended: float) -> None:
        turn = self._turn
        pieces: asyncio.Queue = asyncio.Queue()
        reader = asyncio.create_task(self._read_aloud(pieces, turn))
        waiting = asyncio.create_task(self._fill_silence(turn, ended))
        try:
            await self._follow_turn(words, pieces, waiting)
            await pieces.put(None)
            await reader
            await self._until_silent()
            await self._rest()
        except (asyncio.CancelledError, HungUp):
            raise
        except Exception as e:
            logger.error(f"Risposta della chiamata non riuscita: {e}", exc_info=True)
            waiting.cancel()
            await self._speak(FAILED, turn)
            await self._rest()
        finally:
            for job in (reader, waiting):
                job.cancel()

    async def _follow_turn(self, words: str, pieces: asyncio.Queue, waiting: asyncio.Task) -> None:
        """Fa partire il turno e mette in `pieces` ciò che va letto, man mano che il modello lo scrive."""
        o = self._options

        def send() -> agent_runner.Submission:
            if reason := self.profile.revoked():
                self.cut(reason)
                raise HungUp(reason)
            thread_id, more = self.profile.turn(self.thread_id)
            submission = agent_runner.submit_turn(words, thread_id, channel=VOICE, style_hint=STYLE, provider=o.provider,
                                                  model=o.model, sensitivity=o.sensitivity,
                                                  reasoning_effort=o.reasoning_effort, **more)
            track(self.entry, submission)
            if reason := self.profile.revoked():  # revocato mentre il messaggio partiva: `revoke` può non averlo visto
                self.cut(reason)
                agent_runner.withdraw(submission)
            return submission

        self._submission = sent = asyncio.ensure_future(asyncio.to_thread(send))
        sent.add_done_callback(self._name_conversation)
        submission = await asyncio.shield(sent)  # chi interrompe adesso deve poter fermare il turno che sta nascendo
        session = submission.session
        if submission.queued is not None:  # c'è il turno di un messaggio scritto, o quello interrotto che si sta chiudendo
            self.thread_id = submission.queued.thread_id
            patience = self._loop.call_later(2.0, pieces.put_nowait, (QUEUED, flows.PUBLIC_TAG, None))
            try:
                session = await asyncio.to_thread(submission.queued.wait_started, QUEUE_WAIT_SECONDS)
            finally:
                patience.cancel()
            if session is None:
                raise RuntimeError("il turno in coda non è partito")
        self.thread_id = session.thread_id
        await self._send({"type": "turn", "thread_id": session.thread_id})
        await self._read_session(session, pieces, waiting)
        self._submission = None

    def _name_conversation(self, sent: asyncio.Future) -> None:
        """La conversazione di un messaggio mandato, anche se interrotto mentre partiva: la chiamata resta lì, e le frasi già
        conservate diventano sue (eliminandola se ne vanno)."""
        if sent.cancelled() or sent.exception() is not None:
            return
        submission = sent.result()
        self.thread_id = (submission.queued or submission.session).thread_id
        if self._keeps_audio:
            self._store(call_audio.bind, self._call_id, self.thread_id)

    async def _read_session(self, session: StreamSession, pieces: asyncio.Queue, waiting: asyncio.Task) -> None:
        events, snapshot = session.attach(always=True)
        stream, wrote = SpokenStream(), False

        def read(texts: List[str]) -> None:
            nonlocal wrote
            for text in texts:
                wrote = True
                waiting.cancel()
                pieces.put_nowait((text, None, session.content_tag))

        try:
            read(stream.feed((snapshot or {}).get("content") or ""))
            while not session.drained(events):
                try:
                    event = await asyncio.to_thread(events.get, timeout=_POLL)
                except queue.Empty:
                    continue
                kind = event.get("type") if isinstance(event, dict) else None
                if kind == "content":
                    read(stream.feed(event.get("delta") or ""))
                elif kind == "content_reset":
                    stream.reset()
                    while not pieces.empty():
                        pieces.get_nowait()
                elif kind == "error":
                    raise RuntimeError(event.get("error"))
                elif kind == "final":
                    read(stream.flush())
                    final = event.get("response") or {}
                    ending = await self._ending(final, wrote)
                    if ending:
                        waiting.cancel()
                        pieces.put_nowait(ending)
                    return
                elif event is None:
                    return
        finally:
            session.unsubscribe(events)

    async def _ending(self, final: dict, wrote: bool) -> Optional[Tuple[str, Optional[Tag], Optional[Tag]]]:
        """Ciò che resta da dire alla fine del turno, come pezzo di `_read_aloud`: di solito niente, il testo è già stato
        letto mentre arrivava."""
        task = final.get("task") or {}
        if task.get("task_id"):
            if self._news:
                self._news.follow(task["task_id"])
            return DELEGATED, flows.PUBLIC_TAG, None
        if final.get("approval_required"):
            return await asyncio.to_thread(self.profile.approval), flows.PUBLIC_TAG, None
        text = final.get("response") or ""
        if wrote or text == FIXED_REPLY:
            return None
        if not text:
            return FAILED, flows.PUBLIC_TAG, None
        label = final.get("sensitivity")
        return text, None, Tag.from_dict(label) if label else None

    async def _interrupt(self) -> None:
        """L'utente ha detto qualcosa: ciò che l'agente stava dicendo, o preparando, non serve più."""
        self._turn += 1
        answer, sent = self._answer, self._submission
        self._answer = None
        self._saying, self._audible = [], False
        if answer is not None:
            answer.cancel()
            await asyncio.gather(answer, return_exceptions=True)
        if sent is not None:
            # Chiudere adesso la chiamata non deve far perdere il nome della conversazione che sta nascendo: `shield` non annulla
            # il messaggio, e `run` lo aspetta finché è in `_submission`
            [submission] = await asyncio.gather(asyncio.shield(sent), return_exceptions=True)
            self._submission = None
            if isinstance(submission, agent_runner.Submission):
                await asyncio.to_thread(agent_runner.withdraw, submission)
        async with self._sending:
            self._sound_ends, self._held_at = 0.0, None
            await self._send({"type": "clear"})

    async def _fill_silence(self, turn: int, ended: float) -> None:
        for after, phrases in WAITING:
            await asyncio.sleep(max(0.0, ended + after - time.monotonic()))
            self._waits += 1
            text = phrases[self._waits % len(phrases)]
            if text in self._fillers:
                await self._play(self._fillers[text], turn)
            else:
                await self._speak(text, turn)

    async def _tell_news(self) -> None:
        """Le novità dei task, alla prima pausa. Una novità interrotta non si ripete: il risultato è nella chat."""
        while True:
            await asyncio.sleep(NEWS_INTERVAL)
            if self._news is None:
                continue
            for task in await asyncio.to_thread(self._news.check):
                if not self.profile.announces(task):
                    continue
                text, tag = await asyncio.to_thread(self.profile.news, task)
                while not (self._quiet() and time.monotonic() - max(self._sound_ends, self._last_voice) > NEWS_PAUSE):
                    await asyncio.sleep(_POLL)
                await self._send({"type": "news", "task_id": task["task_id"], "thread_id": task["thread_id"], "status": task["status"]})
                self._saying, self._audible = [], False
                await self._speak(text, self._turn, tag)
                await self._until_silent()
                if self._quiet():
                    await self._rest()

    # --- la voce -------------------------------------------------------------------------------

    def _synthesize(self, text: str, tag: Optional[Tag], origin: Optional[Tag] = None) -> Tuple[bool, List[tuple]]:
        """L'audio di un testo: da qui passa tutto ciò che la chiamata dice. `tag` None: l'ha scritto il modello, con un
        prompt di etichetta `origin` (None: non si sa, vale `private`), e si controlla frase per frase. Ciò che è sopra il
        limite dell'ingresso non si legge: al suo posto c'è `PRIVATE_DATA`, e il primo valore è True."""
        heard = tag
        if tag is None:
            found = detectors.tag_for(text, "risposta")
            tag, heard = flows.join(_ANSWER_TAG, found), flows.join(origin or _ANSWER_TAG, found)
        withheld = heard.label > self.profile.clearance()
        if withheld:
            text, tag = PRIVATE_DATA, flows.PUBLIC_TAG
        try:
            return withheld, list(voice.speak(text, tag))
        except FlowDenied:
            return withheld, list(voice.speak(NOT_ALOUD, flows.PUBLIC_TAG))
        except voice.VoiceUnavailable as e:
            logger.warning(f"Frase della chiamata non letta: {e}")
            return withheld, []
        except voice.VoiceError:
            return withheld, []  # niente da leggere: solo simboli

    async def _speak(self, text: str, turn: int, tag: Optional[Tag] = flows.PUBLIC_TAG, origin: Optional[Tag] = None) -> bool:
        """True se al posto di `text` si è detto che è un dato privato."""
        withheld, sound = await asyncio.to_thread(self._synthesize, text, tag, origin)
        if turn == self._turn:
            self._saying.append((PRIVATE_DATA, flows.PUBLIC_TAG) if withheld else (text, tag or _ANSWER_TAG))
        await self._play(sound, turn)
        if turn == self._turn and self._held_at is None:
            self._audible = True
        return withheld

    async def _read_aloud(self, pieces: asyncio.Queue, turn: int) -> None:
        withheld = False
        while (piece := await pieces.get()) is not None:
            text, tag, origin = piece
            if withheld and tag is None:
                continue  # detto una volta che è privata, il resto della risposta non serve
            # Mentre l'utente parla non si sintetizza: ascolto e sintesi usano la stessa CPU, e quella frase forse non serve più
            while self._user_is_talking():
                await asyncio.sleep(_POLL)
            withheld = await self._speak(text, turn, tag, origin) or withheld

    async def _play(self, sound: List[tuple], turn: int) -> None:
        for pcm, rate in sound:
            async with self._sending:
                if turn != self._turn:
                    return
                now = time.monotonic() if self._held_at is None else self._held_at  # sospesa, la voce è ferma a quel momento
                self._sound_ends = max(self._sound_ends, now) + len(pcm) / 2 / rate
                if self._held_at is None and self._user_is_talking():
                    self._held_at = now  # la voce è pronta, ma tocca a lui: riprende o si butta quando si sa che cosa ha detto
                    await self._send({"type": "hold"})
                if self._held_at is None:
                    await self._say_state("speaking")
                await self._send({"type": "audio", "rate": rate}, pcm)

    async def _hold(self) -> None:
        if self._talking() and self._held_at is None:
            self._held_at = time.monotonic()
            await self._send({"type": "hold"})
        await self._say_state("hearing")

    async def _resume(self) -> None:
        """Era un rumore: la voce sospesa riprende."""
        if self._held_at is not None:
            self._sound_ends += time.monotonic() - self._held_at
            self._held_at, self._audible = None, True
            await self._send({"type": "resume"})
        await self._say_state("speaking" if self._talking() else "thinking" if self._answering() else "listening")

    def _talking(self) -> bool:
        return self._held_at is not None or time.monotonic() < self._sound_ends

    def _answering(self) -> bool:
        return self._answer is not None and not self._answer.done()

    def _user_is_talking(self) -> bool:
        """Parla, o non si sa ancora che cosa ha detto."""
        return bool(self._ears.speaking or self._understanding or self._said or not self._phrases.empty())

    def _quiet(self) -> bool:
        """Nessuno parla e nessuno sta per farlo."""
        return not (self._talking() or self._answering() or self._user_is_talking())

    async def _until_silent(self) -> None:
        while self._talking():
            await asyncio.sleep(_POLL)

    async def _rest(self) -> None:
        """Finito di parlare: tocca all'utente, se non ha già cominciato."""
        if not self._ears.speaking and self._phrases.empty() and not self._understanding:
            await self._say_state("listening")

    async def _say_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            await self._send({"type": "state", "state": state})

    async def _send(self, event: dict, sound: Optional[bytes] = None) -> None:
        if self._cut is not None:
            raise HungUp(self._cut)
        try:
            await self.socket.send_text(json.dumps(event, ensure_ascii=False))
            if sound is not None:
                await self.socket.send_bytes(sound)
        except (WebSocketDisconnect, RuntimeError):  # RuntimeError: Starlette, su un collegamento già chiuso
            raise HungUp("") from None


# Le chiamate in corso, una per ingresso
_live: Dict[str, Call] = {}
# I messaggi mandati da ogni ingresso il cui turno non è finito, anche da una chiamata chiusa o sostituita: una revoca li
# ritira tutti
_sent: Dict[str, List[agent_runner.Submission]] = {}
_sent_lock = threading.Lock()


def _over(submission: agent_runner.Submission) -> bool:
    """Il turno è finito, o non partirà."""
    queued, session = submission.queued, submission.session
    if queued is not None:
        if not queued.settled():
            return False
        session = queued.session
    return session is None or not session.is_active()


def track(entry: str, submission: agent_runner.Submission) -> None:
    """Un messaggio mandato per conto di un ingresso: `revoke` lo ritira finché il suo turno non è finito."""
    with _sent_lock:
        _sent[entry] = [*(s for s in _sent.get(entry, ()) if not _over(s)), submission]


async def serve(call: Call, entry: str) -> None:
    """La chiamata di un ingresso (`WEB` o un dispositivo) sul suo socket già accettato, fino al motivo della fine. Una nuova
    chiude solo quella prima dello stesso ingresso: un telefono che ha perso la rete la lascia aperta."""
    call.entry = entry
    previous = _live.get(entry)
    if previous is not None:
        previous.hang_up(TAKEN_OVER)
    _live[entry] = call
    guest_gate.preempt(everyone=True)  # una chiamata passa davanti agli ospiti; dopo `_live`, così chi controlla la vede
    logger.info(f"Chiamata iniziata ({entry})")
    try:
        # L'ingresso può essere stato revocato mentre la chiamata nasceva, quando non c'era ancora niente da chiudere
        if reason := await asyncio.to_thread(call.profile.revoked):
            call.cut(reason)
        reason = await call.run()
    except Exception as e:
        logger.error(f"Chiamata interrotta: {e}", exc_info=True)
        reason = "La chiamata si è interrotta per un errore."
    finally:
        if _live.get(entry) is call:
            del _live[entry]
        logger.info(f"Chiamata finita ({entry})")
    await call.socket.send_json({"type": "ended", "reason": reason})
    await call.socket.close()


def active() -> bool:
    """C'è una chiamata in corso, da qualunque ingresso."""
    return bool(_live)


def revoke(entry: str, reason: str) -> None:
    """Chiude subito la chiamata in corso di un ingresso, se c'è, e ritira ogni suo turno non finito. Un lavoro già mandato
    in background continua. Si chiama dopo aver cambiato il registro."""
    if call := _live.get(entry):
        call.cut(reason)
    with _sent_lock:
        sent = _sent.pop(entry, [])
    for submission in reversed(sent):  # prima quelli in coda: fermato il turno in corso, partirebbero
        agent_runner.withdraw(submission)


def _plain(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


def _kind(text: str) -> Optional[str]:
    try:
        message = json.loads(text)
    except ValueError:
        return None
    return message.get("type") if isinstance(message, dict) else None
