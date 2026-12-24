"""Foto su Telegram (fase C4): foto, immagini mandate come file e album, convertite come un caricamento dalla Web UI.
Nessuna rete: la Bot API è finta (test_telegram) e l'attesa dell'album è breve."""
import base64
import io
import json
import logging
import time
from dataclasses import replace

import httpx
import pytest
from PIL import Image

from app.agent.nodes.retrieve_memory import _messages_tag
from app.channels import hub, render, telegram
from app.channels.hub import IMAGE_REASON
from app.core.config import settings
from app.llm import providers
from app.memory import thread_store
from app.security import audit_log, flows
from app.security.flows import Label, Tag
from tests.test_telegram import TOKEN, FakeGraph, callback, message, tg  # noqa: F401  (tg è una fixture)

DESCRIBE = "Analizza e descrivi l'immagine allegata."


def picture(width, height=8, format="PNG"):
    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(out, format=format)
    return out.getvalue()


def size_of(data_url):
    """Le misure dell'immagine di un data URL: ogni file dei test ha la sua larghezza, che ne dice l'ordine."""
    head, payload = data_url.split(",", 1)
    assert head == "data:image/jpeg;base64"
    return Image.open(io.BytesIO(base64.b64decode(payload))).size


class EchoGraph(FakeGraph):
    """La risposta porta l'etichetta del turno, come quella del grafo vero."""

    def invoke(self, state, config=None):
        return {**super().invoke(state, config), "tag": state["tag"]}


@pytest.fixture
def bot(tg, monkeypatch):  # noqa: F811
    """La Bot API di test_telegram, più getFile e il download: `files` va da file_id al contenuto (assente = 404)."""
    tg.files, tg.downloads = {}, []
    tg.channel.album_wait = 0.15
    # Cosa vede il modello si chiede al server del provider: qui non ce n'è uno da interrogare
    monkeypatch.setattr(providers.OpenAICompatProvider, "_refresh_capabilities", lambda self: None)
    plain = tg.api.handler

    def handler(request):
        path = request.url.path
        if path.startswith("/file/"):
            file_id = path.rsplit("/", 1)[1]
            tg.downloads.append(file_id)
            content = tg.files.get(file_id)
            return httpx.Response(404) if content is None else httpx.Response(200, content=content)
        if path.endswith("/getFile"):
            plain(request)
            file_id = json.loads(request.content)["file_id"]
            return httpx.Response(200, json={"ok": True, "result": {"file_path": f"photos/{file_id}"}})
        return plain(request)

    tg.channel._client = telegram._make_bot_client(TOKEN, httpx.MockTransport(handler))

    def take_all(*updates):
        """Gli update in fila, come in un lotto di getUpdates, poi aspetta i thread che hanno avviato."""
        workers = [tg.channel._take(u) for u in updates]
        for worker in filter(None, workers):
            worker.join(10)
            assert not worker.is_alive()
        return workers

    tg.take_all = take_all
    return tg


def photo(update_id, user, file_id, width=None, bot=None, **extra):
    """Una foto in una misura sola; con `width` il contenuto del file si prepara qui."""
    if bot is not None and width is not None:
        bot.files[file_id] = picture(width)
    return message(update_id, user, photo=[{"file_id": file_id, "width": width or 10, "height": 8}], **extra)


def document(update_id, user, file_id, mime="image/png", name="scontrino.png", **extra):
    return message(update_id, user, document={"file_id": file_id, "mime_type": mime, "file_name": name}, **extra)


# --- Una foto --------------------------------------------------------------------------------------

def test_the_largest_size_of_a_photo_becomes_the_image_of_the_turn(bot):
    bot.files = {"small": picture(9), "large": picture(128, 96, "JPEG"), "medium": picture(32, 24)}
    sizes = [{"file_id": "small", "width": 9, "height": 8}, {"file_id": "large", "width": 128, "height": 96},
             {"file_id": "medium", "width": 32, "height": 24}]
    bot.take(message(1, bot.alice, photo=sizes))
    assert bot.api.of("getFile") == [{"file_id": "large"}] and bot.downloads == ["large"]
    [state] = bot.graph.states
    assert [size_of(u) for u in state["images"]] == [(128, 96)] and state["task"] == DESCRIBE
    assert bot.api.texts() == ["Risposta del grafo"]


def test_an_image_sent_as_a_file_is_a_photo_and_its_name_stays_out_of_the_logs(bot, caplog):
    caplog.set_level(logging.DEBUG)
    bot.files["doc"] = picture(3000, 100)
    bot.take(document(1, bot.alice, "doc", name="referto-di-mario.png", caption="cosa c'è scritto?"))
    [state] = bot.graph.states
    assert state["task"] == "cosa c'è scritto?"
    assert [size_of(u)[0] for u in state["images"]] == [2048]  # ridimensionata come da POST /v1/upload
    bot.files["doc"] = b"contenuto che non e' un'immagine"
    bot.take(document(2, bot.alice, "doc", name="referto-di-mario.png", caption="didascalia riservata"))
    assert bot.api.texts()[-1] == telegram.PHOTO_FAILED and len(bot.graph.states) == 1
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("channels"))
    assert "Immagine non letta" in logged
    assert not any(secret in logged for secret in ("referto", "riservata", "contenuto che", "cosa c'è scritto"))
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("extra", [{"document": {"file_id": "d", "mime_type": "application/pdf", "file_name": "a.pdf"}},
                                   {"document": {"file_id": "d"}}, {"video": {"file_id": "v"}},
                                   {"sticker": {"file_id": "s"}}, {"photo": []}])
def test_other_files_get_the_list_of_what_is_read(bot, extra):
    bot.take(message(1, bot.alice, caption="guarda", **extra))
    assert bot.api.texts() == [telegram.READS] and bot.graph.states == [] and bot.api.of("getFile") == []


def test_a_user_who_is_not_allowed_sends_a_photo_that_is_never_downloaded(bot):
    bot.take(photo(1, bot.eve, "a", 10, bot))
    assert bot.downloads == [] and bot.api.texts() == [] and bot.graph.states == []


@pytest.mark.parametrize("caption", ["/nuova", "/stop", "/link", "/start"])
def test_a_caption_is_never_a_command(bot, caption):
    bot.take(message(1, bot.alice, "ciao"))
    first = bot.thread()
    bot.take(photo(2, bot.alice, "a", 10, bot, caption=caption))
    assert bot.thread() == first and [s["task"] for s in bot.graph.states] == ["ciao", caption]
    assert len(bot.graph.states[1]["images"]) == 1


def test_a_photo_is_private_and_untrusted(bot):
    bot.graph = EchoGraph()
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="che cos'è?"))
    tag = Tag.from_dict(bot.graph.states[0]["tag"])
    assert tag.label == Label.PRIVATE and tag.untrusted and f"untrusted:{IMAGE_REASON}" in tag.reasons
    assert not flows.is_forwarded(tag)
    [saved] = [m for m in thread_store.get_thread_messages(bot.thread()) if m["sender"] == "user"]
    assert saved["sensitivity"]["label"] == "private"
    assert saved["sensitivity"]["reasons"] and not saved["sensitivity"]["untrusted"]


# --- «Mostra qui» non serve per una foto mandata in quella stessa chat ----------------------------------------------

HELD = "La risposta contiene dati privati."
IBAN = "IT60X0542811101000000123456"


class ThreadGraph(FakeGraph):
    """L'etichetta del turno come la calcola il grafo vero: la richiesta, i messaggi di prima e ciò che il turno legge."""

    def __init__(self, reads=None):
        super().__init__()
        self.reads = reads

    def invoke(self, state, config=None):
        before = thread_store.get_history(state["thread_id"])
        if before and before[-1]["role"] == "user" and before[-1]["content"] == state["task"]:
            before = before[:-1]
        tag = flows.join(Tag.from_dict(state["tag"]), _messages_tag(before), self.reads)
        return {**super().invoke(state, config), "tag": tag.to_dict()}


def outcomes(bot):
    return [r["flow"] for r in reversed(audit_log.get_recent(thread_id=bot.thread())) if r["registry"] == "channel"]


def test_the_answer_about_a_photo_of_this_chat_needs_no_tap_and_neither_do_the_next_ones(bot):
    bot.graph = ThreadGraph()
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="che cos'è?"))
    bot.take(message(2, bot.alice, "e di che colore è?"))
    bot.take(message(3, bot.alice, "grazie"))
    assert bot.api.texts() == ["Risposta del grafo"] * 3
    # Restano private per tutto il resto: il provider, il web, un'altra chat
    assert [m["sensitivity"] for m in thread_store.get_history(bot.thread())][-1] == "private"
    assert outcomes(bot) == ["permitted"] * 3


@pytest.mark.parametrize("reads", [flows.tag_of(Label.PRIVATE, "tool:calendar_list_events"), flows.tag_of(Label.PRIVATE, "memoria:fatto"),
                                   flows.tag_of(Label.PRIVATE, "messaggio:riassunto")])
def test_any_other_private_data_still_asks_now_and_in_the_next_turns(bot, reads):
    bot.graph = ThreadGraph(reads)
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="è libero quel giorno?"))
    bot.graph.reads = None
    bot.take(message(2, bot.alice, "e il giorno dopo?"))
    assert bot.api.texts() == [HELD, HELD] and outcomes(bot) == ["ask", "ask"]


@pytest.mark.parametrize("first, second", [(f"bonifico a {IBAN}", None), ("ciao", f"bonifico a {IBAN}")])
def test_private_text_of_the_user_still_asks_before_or_after_the_photo(bot, first, second):
    bot.graph = ThreadGraph()
    bot.take(message(1, bot.alice, first))
    bot.take(photo(2, bot.alice, "a", 10, bot, caption=second or "guarda"))
    bot.take(message(3, bot.alice, "e quindi?"))
    assert bot.api.texts()[1:] == [HELD, HELD]


def test_a_private_conversation_and_messages_without_a_reason_still_ask(bot):
    bot.graph = ThreadGraph()
    thread_store.save_assistant_message(bot.thread(), {"response": "una risposta di prima delle etichette"})
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="guarda"))
    thread_store.set_thread_sensitivity(bot.thread(), "private")
    bot.take(photo(2, bot.alice, "b", 10, bot))
    assert bot.api.texts() == [HELD, HELD]


def test_too_many_reasons_and_a_public_channel_still_ask(bot, monkeypatch):
    many = Tag(Label.PRIVATE, False, (IMAGE_REASON,) * flows.MAX_REASONS)
    channel = bot.channel
    own = Tag(Label.PRIVATE, True, (IMAGE_REASON, f"untrusted:{IMAGE_REASON}"))
    assert hub._only_own_images(channel, bot.thread(), own) and not hub._only_own_images(channel, bot.thread(), many)
    assert not hub._only_own_images(channel, bot.thread(), Tag(Label.SECRET, False, (IMAGE_REASON,)))
    # Sotto `private` può esserci dell'interno, e un canale pubblico non lo riceve
    monkeypatch.setattr(channel, "_caps", replace(channel._caps, clearance=Label.PUBLIC))
    assert not hub._only_own_images(channel, bot.thread(), own)


def test_a_conversation_that_cannot_be_read_still_asks(bot, monkeypatch):
    bot.graph = ThreadGraph()
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="guarda"))
    history = Tag(Label.PRIVATE, False, ("messaggio:user",))
    assert hub._only_own_images(bot.channel, bot.thread(), history)
    monkeypatch.setattr(hub.thread_store, "get_history", lambda thread: 1 / 0)
    assert not hub._only_own_images(bot.channel, bot.thread(), history)


def test_the_result_of_a_task_and_an_approval_follow_the_same_rule_but_a_run_does_not(bot):
    own = Tag(Label.PRIVATE, True, (IMAGE_REASON,)).to_dict()
    chat = str(bot.alice)
    details = {"tool_name": "stop_container", "arguments": {"vmid": 101}}
    bot.hub.notify("telegram", chat, "Il volantino dice 24 dicembre", own, thread_id=bot.thread(), task_id="t1")
    bot.hub.ask_approval("telegram", chat, "apr_1", own, thread_id=bot.thread(), details=details)
    assert bot.api.texts()[0] == "Il volantino dice 24 dicembre" and "stop_container" in bot.api.texts()[1]
    bot.hub.notify("telegram", None, "esito", own, run_id="r1", withheld="Finita.")
    bot.hub.ask_approval("telegram", None, "apr_2", own, run_id="r1", details=details)
    assert bot.api.texts()[2].startswith("Finita.") and bot.api.texts()[3].startswith(hub.APPROVAL_WITHHELD)


def test_a_forwarded_photo_stays_forwarded(bot):
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="/nuova", forward_origin={"type": "user"}))
    tag = Tag.from_dict(bot.graph.states[0]["tag"])
    assert tag.label == Label.PRIVATE and tag.untrusted and flows.is_forwarded(tag)
    assert [m["untrusted"] for m in thread_store.get_history(bot.thread()) if m["role"] == "user"] == [True]


def test_a_photo_in_reply_to_a_task_is_a_turn_not_a_note(bot, monkeypatch):
    notes = []
    monkeypatch.setattr(bot.hub, "_note_for_task", lambda channel, chat, reply_to, text: notes.append(text) or True)
    reply = {"reply_to_message": {"message_id": 5}}
    bot.take(photo(1, bot.alice, "a", 10, bot, caption="aggiungi questa", **reply))
    assert notes == [] and [s["task"] for s in bot.graph.states] == ["aggiungi questa"]
    assert len(bot.graph.states[0]["images"]) == 1
    bot.take(message(2, bot.alice, "solo testo", **reply))
    assert notes == ["solo testo"] and len(bot.graph.states) == 1


def test_a_file_declared_too_large_is_not_downloaded(bot):
    bot.take(message(1, bot.alice, document={"file_id": "big", "mime_type": "image/jpeg",
                                             "file_size": telegram.MAX_PHOTO_BYTES + 1}))
    assert bot.api.texts() == [telegram.PHOTO_TOO_LARGE]
    assert bot.api.of("getFile") == [] and bot.graph.states == []


def test_a_download_that_goes_past_the_limit_is_cut(bot, monkeypatch):
    monkeypatch.setattr(telegram, "MAX_PHOTO_BYTES", 20)
    bot.take(photo(1, bot.alice, "a", 10, bot))
    assert bot.api.texts() == [telegram.PHOTO_TOO_LARGE] and bot.graph.states == []


def test_a_photo_that_cannot_be_downloaded_is_said(bot):
    bot.take(photo(1, bot.alice, "assente"))
    assert bot.api.texts() == [telegram.PHOTO_FAILED] and bot.graph.states == []


def test_the_notices_say_what_the_bot_reads_now(bot, monkeypatch):
    bot.take(message(1, bot.alice, "/start"))
    assert "foto" in bot.api.texts()[0] and "vocali" not in bot.api.texts()[0]
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    bot.take(message(2, bot.alice, "/start"))
    bot.take(message(3, bot.alice, sticker={"file_id": "s"}))
    assert telegram.START_VOICE_LINE in bot.api.texts()[1] and bot.api.texts()[2] == telegram.READS_WITH_VOICE
    assert "photo" in bot.channel.capabilities.accepted_inputs


# --- Album -----------------------------------------------------------------------------------------

def test_an_album_is_one_turn_with_the_photos_in_order(bot):
    group = {"media_group_id": "g1"}
    workers = bot.take_all(photo(12, bot.alice, "c", 14, bot, **group), photo(10, bot.alice, "a", 10, bot, **group),
                           photo(11, bot.alice, "b", 12, bot, caption="quale scelgo?", **group))
    assert [w is not None for w in workers] == [True, False, False]  # un thread solo per tutto l'album
    [state] = bot.graph.states
    assert [size_of(u)[0] for u in state["images"]] == [10, 12, 14]
    assert state["task"] == "quale scelgo?" and bot.api.texts() == ["Risposta del grafo"]
    assert Tag.from_dict(state["tag"]).label == Label.PRIVATE
    assert bot.channel._albums == {}


def test_the_album_waits_again_after_each_new_photo(bot):
    bot.channel.album_wait = 0.3
    group = {"media_group_id": "g1"}
    worker = bot.channel._take(photo(1, bot.alice, "a", 10, bot, **group))
    for update_id, file_id, width in ((2, "b", 12), (3, "c", 14)):
        time.sleep(0.18)
        assert bot.graph.states == []  # oltre 0,3 s dalla prima foto, ma non dall'ultima
        assert bot.channel._take(photo(update_id, bot.alice, file_id, width, bot, **group)) is None
    worker.join(10)
    [state] = bot.graph.states
    assert [size_of(u)[0] for u in state["images"]] == [10, 12, 14]


def test_waiting_for_an_album_blocks_neither_the_polling_lock_nor_other_messages(bot):
    bot.channel.album_wait = 0.3
    group = {"media_group_id": "g1"}
    with bot.channel._lock:  # il ciclo di polling lo tiene mentre smista un lotto
        album = bot.channel._take(photo(1, bot.alice, "a", 10, bot, **group))
        bot.take(message(2, bot.bob, "intanto io"))
        assert [s["task"] for s in bot.graph.states] == ["intanto io"]
        album.join(10)
        assert not album.is_alive() and len(bot.graph.states) == 2


def test_albums_and_messages_at_the_same_time_do_not_mix(bot):
    first, second = {"media_group_id": "g1"}, {"media_group_id": "g2"}
    bot.take_all(photo(1, bot.alice, "a1", 10, bot, caption="primo", **first),
                 photo(2, bot.bob, "b1", 20, bot, caption="di bob", **first),  # stesso id di gruppo, altra chat
                 photo(3, bot.alice, "a3", 30, bot, caption="secondo", **second),
                 message(4, bot.alice, "un messaggio"),
                 photo(5, bot.alice, "a2", 12, bot, **first), photo(6, bot.bob, "b2", 22, bot, **first),
                 photo(7, bot.alice, "a4", 32, bot, **second))
    # I turni della stessa chat si accodano: si aspetta l'ultimo
    assert bot.api.wait_for(lambda: len(bot.graph.states) == 4)
    turns = {s["task"]: [size_of(u)[0] for u in s["images"] or []] for s in bot.graph.states}
    assert turns == {"primo": [10, 12], "di bob": [20, 22], "secondo": [30, 32], "un messaggio": []}
    threads = {s["task"]: s["thread_id"] for s in bot.graph.states}
    assert threads["di bob"] == bot.thread(bot.bob) and threads["primo"] == threads["secondo"] == bot.thread(bot.alice)
    assert bot.api.wait_for(lambda: bot.api.texts().count("Risposta del grafo") == 4)


def test_an_album_goes_on_without_the_photos_that_fail(bot):
    group = {"media_group_id": "g1"}
    bot.take_all(photo(1, bot.alice, "a", 10, bot, **group), photo(2, bot.alice, "assente", **group),
                 photo(3, bot.alice, "c", 14, bot, caption="ecco", **group))
    [state] = bot.graph.states
    assert [size_of(u)[0] for u in state["images"]] == [10, 14]
    assert bot.api.texts() == [render_of(bot, telegram.ALBUM_ONE_MISSING), "Risposta del grafo"]
    bot.take_all(photo(4, bot.alice, "a", media_group_id="g2"), photo(5, bot.alice, "x", media_group_id="g2"),
                 photo(6, bot.alice, "y", media_group_id="g2"))
    assert bot.api.texts()[2] == render_of(bot, telegram.ALBUM_MISSING.format(count=2))
    assert len(bot.graph.states) == 2


def test_an_album_with_no_readable_photo_gets_only_the_notice(bot):
    group = {"media_group_id": "g1"}
    bot.take_all(photo(1, bot.alice, "x", caption="guarda", **group), photo(2, bot.alice, "y", **group))
    assert bot.api.texts() == [telegram.ALBUM_FAILED] and bot.graph.states == []


def test_the_videos_of_an_album_get_one_notice(bot):
    group = {"media_group_id": "g1"}
    video = {"video": {"file_id": "v"}, **group}
    bot.take_all(message(1, bot.alice, caption="le vacanze", **video), photo(2, bot.alice, "a", 10, bot, **group),
                 message(3, bot.alice, **video))
    assert bot.api.texts() == [render_of(bot, telegram.ALBUM_OTHERS), "Risposta del grafo"]
    assert [(s["task"], len(s["images"])) for s in bot.graph.states] == [("le vacanze", 1)]
    bot.take_all(message(4, bot.alice, video={"file_id": "v"}, media_group_id="g2"),
                 message(5, bot.alice, video={"file_id": "w"}, media_group_id="g2"))
    assert bot.api.texts()[2:] == [telegram.READS] and len(bot.graph.states) == 1


def test_an_album_takes_at_most_ten_photos(bot):
    bot.take_all(*(photo(i, bot.alice, f"f{i}", 10 + i, bot, media_group_id="g1") for i in range(12)))
    [state] = bot.graph.states
    assert [size_of(u)[0] for u in state["images"]] == list(range(10, 20))
    assert bot.api.texts()[0] == render_of(bot, telegram.ALBUM_MISSING.format(count=2))


def test_an_old_album_gets_one_notice_and_starts_nothing(bot):
    old = {"media_group_id": "g1", "date": int(time.time()) - 3600}
    bot.take_all(photo(1, bot.alice, "a", 10, bot, **old), photo(2, bot.alice, "b", 12, bot, **old))
    [notice] = bot.api.texts()
    assert "60 minuti fa" in notice and bot.graph.states == [] and bot.downloads == []
    assert bot.channel.ignored["stale"] == 2


def render_of(bot, text):
    """Il testo fisso come parte per Telegram (con l'escape)."""
    return render.literal(text, bot.channel.capabilities)
