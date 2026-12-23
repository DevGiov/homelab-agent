"""Il server di sintesi con una voce finta: Piper non serve per i test."""
import http.client
import json
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import server  # noqa: E402


class FakeVoice:
    def __init__(self, path):
        self.path = path

    def synthesize_wav(self, text, out):
        if text == "rotto":
            raise RuntimeError("no")
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(22050)
        out.writeframes(b"\0\0" * len(text))


@pytest.fixture
def call(tmp_path):
    for name in ("b-voce", "a-voce"):
        (tmp_path / f"{name}.onnx").touch()
    loaded = []

    def load(path):
        loaded.append(Path(path).stem)
        return FakeVoice(path)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.handler_for(server.Voices(tmp_path, load)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def request(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
        conn.request(method, path, body if isinstance(body, (bytes, type(None))) else json.dumps(body))
        res = conn.getresponse()
        return res.status, res.read()

    request.loaded = loaded
    yield request
    httpd.shutdown()
    httpd.server_close()


def test_voices_are_listed(call):
    assert call("GET", "/v1/audio/voices") == (200, b'{"voices": ["a-voce", "b-voce"]}')


def test_text_becomes_wav_and_a_voice_loads_once(call):
    for _ in range(2):
        status, wav = call("POST", "/v1/audio/speech", {"model": "", "input": "ciao", "response_format": "wav"})
        assert status == 200 and wav[:4] == b"RIFF" and len(wav) == 44 + 8
    call("POST", "/v1/audio/speech", {"input": "ciao", "voice": "b-voce"})
    assert call.loaded == ["a-voce", "b-voce"]


@pytest.mark.parametrize("body", [b"non json", b"[]", {}, {"input": " "}, {"input": 3}, {"input": "x" * 5001},
                                  {"input": "ciao", "voice": "../a-voce"}, {"input": "ciao", "voice": ["a-voce"]}])
def test_bad_requests_are_refused(call, body):
    assert call("POST", "/v1/audio/speech", body)[0] == 400
    assert call.loaded == []


def test_a_failed_synthesis_does_not_stop_the_server(call):
    assert call("POST", "/v1/audio/speech", {"input": "rotto"})[0] == 500
    assert call("POST", "/v1/audio/speech", b"x" * (64 * 1024 + 1))[0] == 413
    assert call("GET", "/v1/altro")[0] == 404
    assert call("POST", "/v1/audio/speech", {"input": "ciao"})[0] == 200
