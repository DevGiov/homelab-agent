"""Il simulatore (`scripts/device_sim.py`) contro il backend vero su localhost, con trascrizione, sintesi e turni finti."""
import importlib.util
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile
import uvicorn
from test_call import final, phone  # noqa: F401
from test_channels import FakeGraph

from app.api import agent_runner
from app.api.main import api
from app.devices import registry
from app.security import flows

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "device_sim.py"
if not SCRIPT.exists():  # l'immagine di test ha solo il backend
    pytest.skip("scripts/ non c'è", allow_module_level=True)
spec = importlib.util.spec_from_file_location("device_sim", SCRIPT)
sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sim)


@pytest.fixture
def server():
    """L'app su una porta libera di localhost."""
    running = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=0, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not running.started and time.monotonic() < deadline:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{running.servers[0].sockets[0].getsockname()[1]}"
    running.should_exit = True
    thread.join(10)


@pytest.fixture
def key():
    return registry.create("Simulatore", "speaker")[1]


def wav(path, seconds=0.8, rate=44100):
    """Stereo, non a 16 kHz: il silenzio prima e dopo un tono forte, che il rilevatore finto sente come voce."""
    tone = np.full(int(rate * seconds), 0.5, dtype=np.float32)
    soundfile.write(path, np.stack([tone, tone], axis=1), rate, subtype="PCM_16")
    return str(path)


def test_the_microphone_is_mono_16_khz(tmp_path):
    pcm = np.frombuffer(sim.microphone(wav(tmp_path / "a.wav", seconds=1.0)), dtype="<i2")
    assert len(pcm) == 16000 and abs(int(pcm[8000]) - 16383) < 200


def test_a_wav_goes_in_and_the_reply_comes_out(phone, server, key, tmp_path, monkeypatch, capsys):  # noqa: F811
    phone.words, phone.speech_seconds = ["che ore sono"], 0.2

    def answer(task, thread_id, **options):
        submission = phone.submit(task, thread_id, **options)
        submission.session.note_content(flows.PUBLIC_TAG)
        submission.session.put({"type": "content", "delta": "Sono le cinque. "})
        final(submission.session, "Sono le cinque.")
        return submission

    monkeypatch.setattr(agent_runner, "submit_turn", answer)
    monkeypatch.setenv("DEVICE_KEY", key)
    out = tmp_path / "reply.wav"
    assert sim.main([wav(tmp_path / "a.wav"), "--url", server, "--out", str(out), "--timeout", "20"]) == 0
    printed = capsys.readouterr().out
    assert "heard text='che ore sono'" in printed and "primo audio della risposta" in printed and key not in printed
    samples, rate = soundfile.read(out)
    assert rate == 1000 and len(samples) == 200  # la risposta, senza il saluto


def test_a_text_is_sent_and_the_key_comes_from_a_file(server, key, tmp_path, monkeypatch, capsys):
    graph = FakeGraph(answer="Tutto spento.")
    monkeypatch.setattr(agent_runner, "get_app_graph", lambda: graph)
    monkeypatch.delenv("DEVICE_KEY", raising=False)
    (tmp_path / "key").write_text(key + "\n")
    assert sim.main(["--text", "spegni", "--url", server + "/", "--key-file", str(tmp_path / "key")]) == 0
    assert "Tutto spento." in capsys.readouterr().out


def test_a_wrong_or_missing_key_is_said(phone, server, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("DEVICE_KEY", "sbagliata")
    assert sim.main(["--text", "ciao", "--url", server]) == 1
    assert "401" in capsys.readouterr().err
    assert sim.main([wav(tmp_path / "a.wav"), "--url", server]) == 1
    assert "Chiave del dispositivo" in capsys.readouterr().err
    monkeypatch.delenv("DEVICE_KEY")
    assert sim.main(["--text", "ciao", "--url", server]) == 1
    assert "DEVICE_KEY" in capsys.readouterr().err
