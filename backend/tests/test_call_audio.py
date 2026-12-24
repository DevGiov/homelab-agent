"""L'audio delle chiamate, conservato un giorno (docs/channels/VOICE_DESIGN.md, 5.6): scadenza, tetto, cancellazioni, legame
con la conversazione, e le regole di riservatezza (chi può leggerlo, che cosa finisce nei log, nulla con l'opzione spenta)."""
import ast
import json
import logging
import os
import sqlite3
import stat
import threading
import time
import wave
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_call import LOUD, SILENT, Line, final, line, pcm, phone  # noqa: F401

from app.api import agent_runner
from app.api.main import api
from app.channels import call_audio, hearing
from app.core import runtime_settings
from app.core.config import BACKEND_DIR, settings
from app.registry import vision

SAMPLES = (np.arange(24_000) % 2000 - 1000).astype(np.int16)  # 1,5 s
DAY_MS = 24 * 3600 * 1000


def _forget_voice_settings():
    with sqlite3.connect(settings.mcp_db_path) as conn:
        conn.execute("DELETE FROM runtime_settings WHERE section = 'voice'")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """Una cartella dell'audio che non c'è ancora, e l'opzione spenta."""
    runtime_settings.init_db()
    directory = tmp_path / "audio"
    monkeypatch.setattr(settings, "call_audio_dir", str(directory))
    monkeypatch.setattr(call_audio, "_threads", {})
    _forget_voice_settings()
    yield directory
    _forget_voice_settings()


def switch(value):
    runtime_settings.update("voice", {"fields": {"keep_call_audio": value}})


@pytest.fixture
def on(folder):
    switch("on")
    return folder


def save(**changes):
    values = dict(since=call_audio.mark(), call_id="c1", thread_id="t1", heard="parole sentite", kind="request",
                  text="Parole corrette", situation="idle")
    call_audio.save(SAMPLES, **{**values, **changes})


def records(directory):
    return [json.loads(p.read_text()) for p in sorted(directory.glob("*.json"))]


def threads(directory):
    return sorted(str(r["thread_id"]) for r in records(directory))


def clock(monkeypatch, ms):
    monkeypatch.setattr(call_audio, "_now_ms", lambda: ms)


# --- I file ------------------------------------------------------------------------------------------

def test_with_the_option_off_nothing_is_written(folder):
    since = call_audio.mark()
    save(since=since)
    call_audio.bind("c1", "t1")
    call_audio.delete_thread("t1")
    call_audio.clean()
    call_audio.enforce()
    assert call_audio.wipe() == 0
    assert call_audio.summary() == {"enabled": False, "count": 0, "seconds": 0.0, "oldest_at": None, "next_expiry": None}
    assert not folder.exists()


def test_a_phrase_is_a_wav_with_its_record_readable_only_by_the_owner(on):
    on.mkdir(mode=0o755)  # come la crea Docker per il volume
    on.chmod(0o755)
    before = os.umask(0)
    try:
        save(thread_id="../../etc/passwd", heard="la cucina", situation="saying")
    finally:
        os.umask(before)
    files = sorted(on.iterdir())
    assert [p.suffix for p in files] == [".json", ".wav"] and files[0].stem == files[1].stem
    assert call_audio._NAME.fullmatch(files[0].name)
    assert stat.S_IMODE(on.stat().st_mode) == 0o700
    assert [stat.S_IMODE(p.stat().st_mode) for p in files] == [0o600, 0o600]
    with wave.open(str(files[1])) as f:
        assert (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (16_000, 1, 2)
        assert np.array_equal(np.frombuffer(f.readframes(f.getnframes()), dtype="<i2"), SAMPLES)
    [record] = records(on)
    assert datetime.fromisoformat(record.pop("at")).utcoffset() == timedelta(0) and record.pop("mark") > 0
    assert record == {"call_id": "c1", "thread_id": "../../etc/passwd", "heard": "la cucina", "kind": "request",
                      "text": "Parole corrette", "situation": "saying", "listener": runtime_settings.get("voice", "listen_model")}


def test_the_record_says_when_the_listening_server_heard_it(on, monkeypatch):
    monkeypatch.setattr(settings, "listen_url", "http://localhost:1/v1")
    runtime_settings.update("voice", {"fields": {"listen_engine": "server"}})
    save()
    assert records(on)[0]["listener"] == "server"


def test_a_file_takes_its_name_only_when_it_is_whole(on):
    on.mkdir()
    path = on / "1800000000000-0123456789abcdef.wav"
    with pytest.raises(TypeError):
        call_audio._write(path, "non sono byte")  # la scrittura si ferma a metà
    assert not path.exists()


def test_after_a_day_a_phrase_goes_and_the_age_is_in_the_name(on, monkeypatch):
    now = 1_800_000_000_000
    for age, thread in ((DAY_MS, "scaduta"), (DAY_MS - 1000, "quasi")):
        clock(monkeypatch, now - age)
        save(thread_id=thread)
    stale, fresh = f"{now - DAY_MS - 1:013d}-{'a' * 16}", f"{now - 5000:013d}-{'b' * 16}"
    for stem in (stale, fresh):
        for suffix in ("wav.tmp", "json.tmp", "wav"):  # resti di una scrittura interrotta, e un WAV senza il suo JSON
            (on / f"{stem}.{suffix}").write_bytes(b"x")
    other = on / "appunti.txt"
    other.write_text("non è roba nostra")
    for path in on.iterdir():
        os.utime(path, (now / 1000, now / 1000))  # la data del file non conta
    clock(monkeypatch, now)
    call_audio.clean()
    assert threads(on) == ["quasi"]
    assert not list(on.glob(f"{stale}*")) and len(list(on.glob(f"{fresh}*"))) == 3
    assert other.exists()
    assert call_audio.summary()["count"] == 1  # ciò che è scritto a metà non si conta
    assert call_audio.wipe() == 1 and list(on.iterdir()) == [other]


def test_saving_also_cleans(on, monkeypatch):
    clock(monkeypatch, 1_800_000_000_000)
    save(thread_id="vecchia")
    clock(monkeypatch, 1_800_000_000_000 + DAY_MS)
    save(thread_id="nuova")
    assert threads(on) == ["nuova"]


def test_over_the_space_limit_the_oldest_go_first(on, monkeypatch):
    save(thread_id="una")
    size = sum(p.stat().st_size for p in on.iterdir())
    call_audio.wipe()
    monkeypatch.setattr(call_audio, "MAX_BYTES", int(size * 2.5))
    now = int(time.time() * 1000)
    for i, thread in enumerate(("t-a", "t-b", "t-c")):
        clock(monkeypatch, now + i)
        save(thread_id=thread)
    assert threads(on) == ["t-b", "t-c"]
    assert len(list(on.glob("*.wav"))) == 2


def test_the_summary_counts_length_and_first_expiry(on, monkeypatch):
    now = 1_800_000_000_000
    for i in (0, 1):
        clock(monkeypatch, now + i * 60_000)
        save()
    out = call_audio.summary()
    assert (out["enabled"], out["count"], out["seconds"]) == (True, 2, 3.0)
    assert datetime.fromisoformat(out["oldest_at"]).timestamp() == now / 1000
    assert datetime.fromisoformat(out["next_expiry"]).timestamp() == (now + DAY_MS) / 1000


def test_turning_it_off_or_resetting_the_section_deletes_everything(on):
    save()
    runtime_settings.update("voice", {"fields": {"call_pause_ms": 800}})
    assert len(records(on)) == 1
    switch("off")
    assert list(on.iterdir()) == []
    switch("on")
    save()
    runtime_settings.reset("voice")
    assert list(on.iterdir()) == []
    assert runtime_settings.get("voice", "keep_call_audio") == "off"


def test_the_setting_is_on_or_off(folder):
    with pytest.raises(runtime_settings.SettingsError):
        switch(True)


def test_turned_off_while_a_phrase_is_written_the_phrase_does_not_survive(on, monkeypatch):
    """Il momento peggiore: il valore è già salvato e la cancellazione non è ancora partita."""
    write = call_audio._write

    def write_then_switch_off(path, data):
        write(path, data)
        with sqlite3.connect(settings.mcp_db_path) as conn:
            conn.execute("UPDATE runtime_settings SET value_json = '\"off\"' WHERE section = 'voice' AND key = 'keep_call_audio'")

    monkeypatch.setattr(call_audio, "_write", write_then_switch_off)
    save()
    assert list(on.iterdir()) == []


def test_turning_it_off_during_a_save_does_not_deadlock(on, monkeypatch):
    write, others = call_audio._write, []

    def write_while_the_user_switches_off(path, data):
        write(path, data)
        if not others:
            others.append(threading.Thread(target=switch, args=("off",), daemon=True))
            others[0].start()
            time.sleep(0.2)  # ha salvato, e aspetta il lock per cancellare

    monkeypatch.setattr(call_audio, "_write", write_while_the_user_switches_off)
    saving = threading.Thread(target=save, daemon=True)
    saving.start()
    saving.join(5)
    others[0].join(5)
    assert not saving.is_alive() and not others[0].is_alive()
    assert list(on.iterdir()) == []


def test_a_deletion_asked_while_a_phrase_is_still_being_understood_holds_for_it(on):
    before = call_audio.mark()
    call_audio.wipe()
    save(since=before)
    assert not on.exists() or list(on.iterdir()) == []

    before = call_audio.mark()
    call_audio.delete_thread("t-via")
    save(since=before, thread_id="t-via")
    save(since=before, thread_id="t-resta")
    call_audio.bind("c-legata", "t-via")
    save(since=before, thread_id=None, call_id="c-legata")
    assert threads(on) == ["t-resta"]
    save(thread_id="t-via")  # detta dopo: la conversazione è di nuovo in uso
    assert threads(on) == ["t-resta", "t-via"]


def test_the_phrases_of_a_call_get_its_conversation_when_it_is_known(on):
    save(thread_id=None, call_id="c1")
    save(thread_id=None, call_id="c2")
    save(thread_id="t-prima", call_id="c1")
    call_audio.bind("c1", "t-nuova")
    assert threads(on) == ["None", "t-nuova", "t-prima"]
    assert [r["call_id"] for r in records(on) if r["thread_id"] is None] == ["c2"]
    save(thread_id=None, call_id="c1")  # salvata dopo, da chi non la conosceva ancora
    assert threads(on) == ["None", "t-nuova", "t-nuova", "t-prima"]
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in on.iterdir())
    call_audio.forget("c1")
    save(thread_id=None, call_id="c1")
    assert threads(on).count("None") == 2


def test_a_phrase_that_cannot_be_bound_is_not_kept(on, monkeypatch, caplog):
    save(thread_id=None, call_id="c9")

    def full(path, data):
        raise OSError(28, "disco pieno")

    monkeypatch.setattr(call_audio, "_write", full)
    call_audio.bind("c9", "t-nuova")
    assert list(on.iterdir()) == []
    assert "non legate" in caplog.text
    call_audio.forget("c9")


def test_a_conversation_deleted_before_its_phrases_know_it_takes_them_away(on):
    save(thread_id=None, call_id="c1")
    taken = call_audio.mark()  # si sta ancora capendo
    call_audio.delete_thread("t-nuova")
    save(since=taken, thread_id=None, call_id="c1", heard="in ascolto")
    save(thread_id=None, call_id="c1", heard="dopo")
    call_audio.bind("c1", "t-nuova")
    assert [(r["heard"], r["thread_id"]) for r in records(on)] == [("dopo", "t-nuova")]
    assert len(list(on.iterdir())) == 2


def test_deleting_a_conversation_deletes_only_its_phrases(on):
    for thread in ("t-a", "t-b", "t-a"):
        save(thread_id=thread)
    leftover = on / f"{int(time.time() * 1000):013d}-{'c' * 16}.json.tmp"
    leftover.write_text('{"thread_id": "t-a", "heard": "a met')
    call_audio.delete_thread("t-a")
    assert threads(on) == ["t-b"]
    assert len(list(on.iterdir())) == 2


def test_a_failed_save_leaves_nothing_and_says_nothing_of_the_words(on, monkeypatch, caplog):
    write = call_audio._write

    def full_on_the_audio(path, data):
        if path.suffix == ".wav":
            Path(f"{path}.tmp").write_bytes(data[:10])
            raise OSError(28, "No space left on device")
        write(path, data)

    monkeypatch.setattr(call_audio, "_write", full_on_the_audio)
    save(heard="parolasegreta", text="Parolacorretta")
    assert list(on.iterdir()) == []
    assert "non conservata: OSError" in caplog.text
    assert "parolasegreta" not in caplog.text and "Parolacorretta" not in caplog.text


def test_the_cleaner_runs_at_once_and_then_every_hour(on, monkeypatch):
    assert call_audio.CLEAN_EVERY_SECONDS == 3600 and call_audio.KEEP_HOURS == 24 and call_audio.MAX_BYTES == 500 * 1024 * 1024
    monkeypatch.setattr(call_audio, "CLEAN_EVERY_SECONDS", 0.05)
    now = int(time.time() * 1000)

    def expired(letter):
        path = on / f"{now - DAY_MS - 1:013d}-{letter * 16}.wav"
        path.write_bytes(b"x")
        return path

    on.mkdir()
    first = expired("d")
    call_audio.stop_cleaner()
    call_audio.start_cleaner()
    try:
        _wait(lambda: not first.exists())
        second = expired("e")
        _wait(lambda: not second.exists())
    finally:
        call_audio.stop_cleaner()
    _wait(lambda: not any(t.name == "call-audio-cleaner" for t in threading.enumerate()))


def test_the_service_cleans_from_its_start_to_its_stop(on):
    on.mkdir()
    old = on / f"{int(time.time() * 1000) - DAY_MS - 1:013d}-{'f' * 16}.wav"
    old.write_bytes(b"x")

    def cleaning():
        return any(t.name == "call-audio-cleaner" for t in threading.enumerate())

    call_audio.stop_cleaner()
    _wait(lambda: not cleaning())
    with TestClient(api):
        _wait(lambda: not old.exists())
        assert cleaning()
    _wait(lambda: not cleaning())


def _wait(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


# --- Chi può vederlo ---------------------------------------------------------------------------------

def test_the_api_says_how_many_and_deletes_them_never_what_they_are(on, monkeypatch):
    save(heard="parolasegreta")
    client = TestClient(api)
    res = client.get("/v1/voice/recordings")
    assert set(res.json()) == {"enabled", "count", "seconds", "oldest_at", "next_expiry"}
    assert res.json()["count"] == 1 and "parolasegreta" not in res.text
    monkeypatch.setattr(settings, "api_secret_key", "chiave")
    assert client.get("/v1/voice/recordings").status_code == 401
    assert client.delete("/v1/voice/recordings").status_code == 401
    assert len(records(on)) == 1
    assert client.delete("/v1/voice/recordings", headers={"X-API-Key": "chiave"}).json() == {"deleted": 1}
    assert list(on.iterdir()) == []


def test_deleting_conversations_deletes_their_audio(on):
    for thread in ("t-a", "t-b", "t-c"):
        save(thread_id=thread)
    client = TestClient(api)
    assert client.delete("/v1/threads/t-a").status_code == 200
    assert threads(on) == ["t-b", "t-c"]
    save(thread_id=None)
    assert client.delete("/v1/threads").status_code == 200
    assert list(on.iterdir()) == []


def test_only_the_call_the_api_and_the_startup_use_the_store():
    app = BACKEND_DIR / "app"
    users = set()
    for path in app.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                names = [f"{node.module}.{a.name}" for a in node.names] + [str(node.module)]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                continue
            if any("call_audio" in name.split(".") for name in names):
                users.add(path.relative_to(app).as_posix())
    assert users == {"channels/call.py", "channels/voice_config.py", "api/routes/voice.py", "api/routes/threads.py", "startup.py"}


@pytest.mark.parametrize("inside", ["call_audio", "uploads/registrazioni"])
def test_the_image_tool_cannot_read_it_even_in_the_data_directory(tmp_path, monkeypatch, inside):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "call_audio_dir", "" if inside == "call_audio" else str(tmp_path / inside))
    directory = tmp_path / inside
    directory.mkdir(parents=True)
    (tmp_path / "uploads").mkdir(exist_ok=True)
    (directory / "frase.wav").write_bytes(b"x")
    (tmp_path / "uploads" / "scorciatoia.wav").symlink_to(directory / "frase.wav")
    for asked in (str(directory / "frase.wav"), f"../{inside}/frase.wav", "scorciatoia.wav", str(directory)):
        assert vision._local_image_path(asked) is None, asked
    assert "Percorso non ammesso" in vision.VisionRegistry().execute_tool(
        "inspect_image", {"image_path_or_url": str(directory / "frase.wav")})["error"]
    assert vision._local_image_path("foto.png") == (tmp_path / "uploads" / "foto.png").resolve()


# --- In una chiamata ---------------------------------------------------------------------------------

def test_a_call_with_the_option_off_keeps_nothing(folder, phone, line):  # noqa: F811
    assert next(e for e in line.events if e["type"] == "ready") == {"type": "ready", "keeps_audio": False}
    switch("on")  # accesa a chiamata in corso: non vale per questa
    phone.words = ["che ore sono"]
    line.say()
    line.until("turn")
    line.end()
    assert not folder.exists()


def test_each_phrase_of_a_call_is_kept_with_what_was_heard(on, phone, line):  # noqa: F811
    assert next(e for e in line.events if e["type"] == "ready") == {"type": "ready", "keeps_audio": True}
    phone.words, phone.speech_seconds = [None, "racconta", "ochei"], 3
    phone.verdicts["ochei"] = (hearing.ASIDE, "ok")
    line.say()  # un rumore: nessuna parola
    _wait(lambda: len(list(on.glob("*.wav"))) == 1)
    line.say()
    line.until("turn")
    final(phone.turns[0][1], "Una storia lunga.")
    line.until("audio")
    line.say()
    line.until("ignored")
    line.end()
    kept = sorted(records(on), key=lambda r: (r["heard"], r["kind"]))
    assert [(r["heard"], r["kind"], r["text"], r["situation"], r["thread_id"]) for r in kept] == [
        ("", "", "", "idle", "t-voce"),
        ("ochei", "aside", "ok", "saying", "t-voce"),
        ("racconta", "request", "racconta", "idle", "t-voce"),
    ]
    assert len({r["call_id"] for r in kept}) == 1
    with wave.open(str(next(on.glob("*.wav")))) as f:
        assert f.getnframes() / f.getframerate() > 1.0  # la voce e la pausa di fine frase


def test_a_phrase_over_which_the_user_went_on_is_kept_without_a_verdict(on, phone, line):  # noqa: F811
    phone.words = ["accendi la luce", "della cucina"]
    phone.listening.clear()
    line.say()
    assert phone.transcribed.wait(5)
    line.ws.send_bytes(pcm(LOUD, 600))
    line.until("state", state="hearing")
    line.until("state", state="hearing")
    phone.listening.set()
    line.ws.send_bytes(pcm(SILENT, 700))
    line.until("turn")
    line.end()
    assert sorted((r["heard"], r["kind"], r["text"]) for r in records(on)) == [
        ("accendi la luce", "", ""), ("della cucina", "request", "accendi la luce della cucina")]


def test_turning_it_off_during_a_call_deletes_and_keeps_nothing_more(on, phone, line):  # noqa: F811
    phone.words = ["uno", "due"]
    line.say()
    line.until("turn")
    _wait(lambda: len(list(on.glob("*.wav"))) == 1)
    switch("off")
    assert list(on.iterdir()) == []
    line.say()
    line.until("heard")
    line.end()
    assert list(on.iterdir()) == []


def test_saving_does_not_delay_the_answer(on, phone, line, monkeypatch):  # noqa: F811
    release, saved, save_it = threading.Event(), threading.Event(), call_audio.save

    def slow(*args, **kwargs):
        release.wait(10)
        save_it(*args, **kwargs)
        saved.set()

    monkeypatch.setattr(call_audio, "save", slow)
    phone.words = ["che ore sono"]
    try:
        line.say()
        line.until("turn")
        assert not saved.is_set()
    finally:
        release.set()
    line.end()
    assert saved.is_set() and len(records(on)) == 1  # la chiamata finisce a file scritti


@contextmanager
def _new_conversation():
    """Una chiamata senza conversazione. All'uscita è chiusa, con ciò che doveva scrivere."""
    with TestClient(api) as client, client.websocket_connect("/v1/voice/call") as socket:
        socket.send_json({"type": "start"})
        talk = Line(socket)
        talk.until("state", state="listening")
        yield talk
        if "ended" not in talk.kinds():
            talk.end()


def test_phrases_said_before_the_conversation_exists_are_deleted_with_it(on, phone):  # noqa: F811
    phone.words = ["scusa intendevo", "la cucina"]
    phone.verdicts["scusa intendevo"] = (hearing.UNFINISHED, "Scusa, intendevo")
    with _new_conversation() as talk:
        talk.say()
        talk.until("state", state="thinking")
        talk.until("state", state="listening")
        _wait(lambda: threads(on) == ["None"])
        talk.say()
        talk.until("turn", thread_id="nuova")
    assert threads(on) == ["nuova", "nuova"]
    TestClient(api).delete("/v1/threads/nuova")
    assert list(on.iterdir()) == []


def _slow_first_turn(phone, monkeypatch):  # noqa: F811
    """Il primo turno ci mette a nascere; ogni conversazione nuova ha un id suo."""
    release, asked = threading.Event(), []

    def submit(task, thread_id, **options):
        asked.append(thread_id)
        number = len(asked)
        if number == 1:
            release.wait(5)
        return phone.submit(task, thread_id or f"nuova-{number}", **options)

    monkeypatch.setattr(agent_runner, "submit_turn", submit)
    return release, asked


def test_a_turn_interrupted_while_starting_still_names_the_conversation(on, phone, monkeypatch):  # noqa: F811
    release, asked = _slow_first_turn(phone, monkeypatch)
    phone.words = ["prima", "anzi no"]
    with _new_conversation() as talk:
        talk.say()
        _wait(lambda: len(asked) == 1)
        talk.say()
        talk.until("heard", text="anzi no")
        release.set()
        talk.until("turn")
    assert asked == [None, "nuova-1"]  # la chiamata resta nella conversazione del messaggio tolto
    assert threads(on) == ["nuova-1", "nuova-1"]


def test_hanging_up_while_the_first_turn_is_starting_still_names_the_phrases(on, phone, monkeypatch):  # noqa: F811
    release, asked = _slow_first_turn(phone, monkeypatch)
    phone.words = ["prima"]
    with _new_conversation() as talk:
        talk.say()
        _wait(lambda: len(asked) == 1 and len(list(on.glob("*.wav"))) == 1)
        later = threading.Timer(0.3, release.set)
        later.start()
        talk.end()
        assert threads(on) == ["nuova-1"]  # quando la chiamata si dice finita, è già tutto scritto
        later.join()


def test_hanging_up_while_the_first_turn_is_being_interrupted_still_names_the_phrases(on, phone, monkeypatch):  # noqa: F811
    release, asked = _slow_first_turn(phone, monkeypatch)
    phone.words = ["prima", "anzi no"]
    with _new_conversation() as talk:
        talk.say()
        _wait(lambda: len(asked) == 1)
        talk.say()
        talk.until("heard", text="anzi no")  # ora aspetta il primo turno, per fermarlo
        _wait(lambda: len(list(on.glob("*.wav"))) == 2)
        later = threading.Timer(0.3, release.set)
        later.start()
        talk.end()
        assert threads(on) == ["nuova-1", "nuova-1"]
        later.join()


def test_the_words_of_a_kept_call_reach_neither_the_log_nor_the_audit(on, phone, line, caplog):  # noqa: F811
    phone.words = ["ilmiosegreto"]
    phone.verdicts["ilmiosegreto"] = (hearing.REQUEST, "Ilmiocorretto")
    with caplog.at_level(logging.DEBUG):
        line.say()
        line.until("turn")
        line.end()
        switch("off")
    assert "Chiamata" in caplog.text
    with sqlite3.connect(settings.checkpoint_db_path) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE '%audit%'")]
        audit = str([conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables])
    assert tables and "keep_call_audio" in audit
    for word in ("ilmiosegreto", "Ilmiocorretto"):
        assert word not in caplog.text and word not in audit
