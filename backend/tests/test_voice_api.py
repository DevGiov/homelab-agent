"""La voce della Web UI: rotte `/v1/voice` e testo da leggere ad alta voce. Il provider locale è sostituito; nessuna rete."""
import io
import json

import httpx
import numpy as np
import pytest
import soundfile
from fastapi.testclient import TestClient

from app.api.main import api
from app.channels import hearing, speech, voice
from app.core import runtime_settings as rs
from app.core.config import settings
from app.llm import providers
from app.llm.providers import LLMUnavailableError, OpenAICompatProvider
from app.security.flows import PUBLIC_TAG, FlowDenied, Label, tag_of


def wav(seconds=0.1, rate=24000):
    out = io.BytesIO()
    soundfile.write(out, 0.1 * np.ones(int(seconds * rate), dtype="float32"), rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


class Local:
    name = "llamacpp"

    def __init__(self):
        self.heard, self.said, self.fail_at = [], [], None

    def transcribe(self, data, *, model, tag, language=None):
        self.heard.append(tag)
        return "accendi la luce"

    def speak(self, text, *, model, tag, voice=None):
        if self.fail_at == len(self.said):
            raise LLMUnavailableError("spento")
        if tag.label == Label.SECRET:
            raise FlowDenied(type("D", (), {"reason": "Contiene un segreto", "tag": tag, "destination": None})())
        self.said.append((text, model, voice, tag))
        return wav()


@pytest.fixture
def local(monkeypatch):
    provider = Local()
    monkeypatch.setattr(settings, "voice_model", "modello-voce")
    monkeypatch.setattr(settings, "voice_name", "female")
    monkeypatch.setattr(voice, "_local_provider", lambda: provider)
    return provider


@pytest.fixture
def client():
    return TestClient(api)


def test_recorded_audio_becomes_text_as_private_data(client, local):
    res = client.post("/v1/voice/transcribe", files={"file": ("a.wav", wav(), "audio/wav")})
    assert res.json() == {"text": "accendi la luce"}
    assert local.heard[0].label == Label.PRIVATE


def test_unreadable_and_too_long_audio_are_explained(client, local, monkeypatch):
    res = client.post("/v1/voice/transcribe", files={"file": ("a.wav", b"non audio", "audio/wav")})
    assert (res.status_code, res.json()["detail"]["code"]) == (422, "voice_unreadable")
    monkeypatch.setattr("app.api.routes.voice.MAX_AUDIO_BYTES", 10)
    assert client.post("/v1/voice/transcribe", files={"file": ("a.wav", wav(), "audio/wav")}).status_code == 413


def test_without_a_voice_model_the_routes_are_off(client, monkeypatch):
    monkeypatch.setattr(settings, "voice_model", "")
    status = client.get("/v1/voice").json()
    assert (status["listen"], status["speak"]) == (False, False)
    assert client.post("/v1/voice/speak", json={"text": "ciao"}).status_code == 409
    assert client.post("/v1/voice/warm").status_code == 409


def test_an_answer_is_read_piece_by_piece(client, local):
    res = client.post("/v1/voice/speak", json={"text": "Il backup di stanotte è finito alle cinque e dodici. " * 8})
    assert res.status_code == 200 and res.headers["x-sample-rate"] == "24000"
    assert len(local.said) > 2
    assert len(res.content) == len(local.said) * 2400 * 2  # PCM a 16 bit, senza intestazioni in mezzo
    assert local.said[0][1:3] == ("modello-voce", "female") and local.said[0][3].label == Label.PRIVATE


def test_the_first_piece_decides_the_status(client, local):
    local.fail_at = 0
    assert client.post("/v1/voice/speak", json={"text": "ciao"}).status_code == 502
    assert client.post("/v1/voice/speak", json={"text": "---"}).status_code == 422


def test_the_label_of_the_message_reaches_the_provider(client, local):
    assert client.post("/v1/voice/speak", json={"text": "ciao", "sensitivity": "secret"}).status_code == 403
    client.post("/v1/voice/speak", json={"text": "ciao", "sensitivity": "public"})
    assert local.said[-1][3].label == Label.PRIVATE


def test_warm_loads_the_voice_model_only(client, local, monkeypatch):
    loaded = []
    provider = OpenAICompatProvider.__new__(OpenAICompatProvider)
    monkeypatch.setattr(OpenAICompatProvider, "load_model", lambda self, model: loaded.append(model))
    monkeypatch.setattr(voice, "_local_provider", lambda: provider)
    assert client.post("/v1/voice/warm").status_code == 202
    assert loaded == ["modello-voce"]


def test_the_provider_asks_for_wav_and_never_sends_what_it_cannot_receive(monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, content=b"RIFF") if len(seen) == 1 else httpx.Response(500, text="rotto")

    plain = httpx.Client
    monkeypatch.setattr(providers.httpx, "Client", lambda **kw: plain(transport=httpx.MockTransport(handler), **kw))
    provider = OpenAICompatProvider("http://server.test/v1", "m", name="locale")
    assert provider.speak("Ciao.", model="m", tag=PUBLIC_TAG, voice="female") == b"RIFF"
    assert seen == [("/v1/audio/speech", {"model": "m", "input": "Ciao.", "response_format": "wav", "voice": "female"})]
    with pytest.raises(LLMUnavailableError, match="500"):
        provider.speak("Ciao.", model="m", tag=PUBLIC_TAG)
    with pytest.raises(FlowDenied):
        provider.speak("Ciao.", model="m", tag=tag_of(Label.SECRET, "prova"))
    assert len(seen) == 2


# --- le impostazioni ---


@pytest.fixture
def saved():
    rs.init_db()
    yield lambda **fields: rs.update("voice", {"fields": fields})
    rs.reset("voice")


@pytest.fixture
def speech_server(monkeypatch):
    """Il server di sintesi: i testi che ha ricevuto da leggere."""
    monkeypatch.setattr(settings, "listen_url", "")  # il `.env` di chi esegue i test può averlo
    seen = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"voices": ["paola"]})
        seen.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, content=wav())

    plain = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: plain(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(httpx, "get", lambda url, timeout: httpx.Client().get(url))
    monkeypatch.setattr(settings, "speech_url", "http://tts.test/v1/")
    return seen


def test_listening_and_reading_can_use_different_models(client, local, saved):
    saved(speech_model="altro", voice_name="male")
    client.post("/v1/voice/speak", json={"text": "ciao"})
    assert local.said[0][1:3] == ("altro", "male")


def test_reading_alone_works_with_the_speech_server(client, local, saved, speech_server, monkeypatch):
    monkeypatch.setattr(settings, "voice_model", "")
    saved(speech_engine="server", server_voice="paola", language="it")
    status = client.get("/v1/voice").json()
    assert (status["listen"], status["speak"]) == (False, True)
    assert client.post("/v1/voice/speak", json={"text": "Ho 3 dischi"}).status_code == 200
    assert speech_server == [("http://tts.test/v1/audio/speech",
                              {"model": "", "input": "Ho tre dischi.", "response_format": "wav", "voice": "paola"})]
    assert local.said == []


def test_a_secret_does_not_reach_the_speech_server(client, saved, speech_server):
    saved(speech_engine="server")
    assert client.post("/v1/voice/speak", json={"text": "ciao", "sensitivity": "secret"}).status_code == 403
    assert speech_server == []


def test_the_section_shows_the_voices_of_the_server(client, saved, speech_server, monkeypatch):
    assert client.get("/v1/settings/voice").json()["status"] == {
        "provider": "llamacpp", "server_configured": True, "server_reachable": True, "server_voices": ["paola"],
        "listen_server_configured": False, "listen_server_reachable": False}
    monkeypatch.setattr(settings, "speech_url", "")
    assert client.get("/v1/settings/voice").json()["status"] == {
        "provider": "llamacpp", "server_configured": False, "server_reachable": False, "server_voices": [],
        "listen_server_configured": False, "listen_server_reachable": False}


def test_the_listening_server_replaces_the_model(client, local, saved, monkeypatch):
    seen = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        seen.append((str(request.url), b'name="language"\r\n\r\nit' in request.content))
        return httpx.Response(200, json={"text": "Accendi la luce."})

    plain = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: plain(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(httpx, "get", lambda url, timeout: httpx.Client().get(url))
    monkeypatch.setattr(settings, "listen_url", "http://stt.test/v1/")
    monkeypatch.setattr(hearing, "corrected", lambda text, **k: text)
    monkeypatch.setattr(settings, "voice_model", "")
    assert client.get("/v1/voice").json()["listen"] is False
    saved(listen_engine="server", language="it")
    assert client.get("/v1/voice").json()["listen"] is True
    assert client.get("/v1/settings/voice").json()["status"]["listen_server_reachable"] is True
    res = client.post("/v1/voice/transcribe", files={"file": ("a.wav", wav(), "audio/wav")})
    assert res.json() == {"text": "Accendi la luce."}
    assert seen == [("http://stt.test/v1/audio/transcriptions", True)]
    assert client.post("/v1/voice/warm").status_code == 202 and local.heard == []


def test_dictated_words_are_corrected_from_the_conversation(client, local, monkeypatch):
    asked = []
    monkeypatch.setattr(hearing, "corrected", lambda text, **k: asked.append((text, k)) or "Accendi la luce.")
    res = client.post("/v1/voice/transcribe", files={"file": ("a.wav", wav(), "audio/wav")}, data={"thread_id": "t1", "provider": "nuvola", "model": "m"})
    assert res.json() == {"text": "Accendi la luce."}
    # `private` anche in una conversazione pubblica: l'utente non l'ha ancora inviato
    assert asked == [("accendi la luce", {"thread_id": "t1", "provider": "nuvola", "model": "m", "sensitivity": "private"})]


@pytest.mark.parametrize("fields", [{"listen_engine": "server"}, {"check_heard": "forse"}, {"vocabulary": "x" * 2001}, {"vocabulary": 3},
                                    {"speech_engine": "server"}, {"speech_engine": "altro"}, {"language": "italiano"},
                                    {"listen_model": "x" * 201}, {"voice_name": 3}, {"speech_url": "http://altrove.test"}])
def test_values_that_cannot_work_are_refused(client, saved, fields, monkeypatch):
    monkeypatch.setattr(settings, "speech_url", "")
    monkeypatch.setattr(settings, "listen_url", "")
    assert client.patch("/v1/settings/voice", json={"fields": fields}).status_code == 422


# --- cosa si legge ---


def test_markup_links_and_emoji_are_not_read():
    text = "## Esito ✅\n- **Nextcloud** usa `384 MB` di swap\n- vedi [la guida](https://x.test/a) o https://x.test/b\n\n---"
    assert speech.spoken_text(text) == "Esito.\nNextcloud usa 384 MB di swap.\nvedi la guida o."


def test_words_in_another_alphabet_are_read_only_by_their_own_voice():
    text = "Decide quale特征是 desiderabile. 第二个。\n\nКонец. La particella α resta."
    assert " ".join(speech.speech_pieces(text, "it")) == "Decide quale desiderabile. La particella α resta."
    assert speech.speech_pieces("你好", "zh") == ["你好."] and speech.speech_pieces("你好", "it") == []


def test_blocks_are_announced_instead_of_read():
    text = "Ecco:\n```bash\nrm -rf x\n```\n| a | b |\n|---|---|\n| 1 | 2 |\nFine.\n```chart\n{}\n```"
    assert speech.spoken_text(text).splitlines() == ["Ecco:", speech.CODE_NOTE, speech.TABLE_NOTE, "Fine.", speech.CHART_NOTE]


def test_pieces_keep_every_word_and_start_short():
    text = "Sì. " + "Il primo container è quasi pieno, il secondo no, " * 12 + "e basta. Fine."
    pieces = speech.speech_pieces(text)
    assert " ".join(pieces).split() == text.split()
    assert len(pieces[0]) <= speech.FIRST_PIECE_CHARS and all(len(p) <= speech.PIECE_CHARS for p in pieces)


def test_a_very_long_answer_says_where_the_rest_is():
    pieces = speech.speech_pieces("parola " * 3000)
    assert sum(map(len, pieces)) < speech.MAX_CHARS + 200 and pieces[-1].endswith(speech.REST_NOTE)


def test_a_word_without_spaces_does_not_loop():
    assert "".join(speech.speech_pieces("x" * 1000)).replace(" ", "").startswith("x" * 1000)
