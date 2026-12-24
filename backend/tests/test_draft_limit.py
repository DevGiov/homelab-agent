"""La bozza che il loop butterà si interrompe presto (call_llm, `draft_limit`), senza perdere le chiamate a tool."""
import json
import queue
from unittest.mock import MagicMock, patch

import pytest

from app.agent import llm_calls
from app.llm.providers import OpenAICompatProvider
from app.security.flows import PUBLIC_TAG

TIMINGS = {"predicted_per_second": 100.0, "predicted_n": 7, "prompt_n": 10, "cache_n": 90, "prompt_ms": 5, "predicted_ms": 70}


def text(delta):
    return "data: " + json.dumps({"choices": [{"delta": {"content": delta}}], "timings": TIMINGS})


def tool_call(name):
    delta = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": name, "arguments": "{}"}}]}
    return "data: " + json.dumps({"choices": [{"delta": delta}]})


def ask(lines, limit=20, **provider_args):
    """Una call_llm vera sulle righe date. Ritorna (risultato, righe lette, eventi per l'utente)."""
    read = []

    def stream():
        for line in lines:
            read.append(line)
            yield line
        yield "data: [DONE]"  # la fine che il motore locale scrive sempre; non è tra le righe contate

    response = MagicMock(status_code=200)
    response.iter_lines.return_value = stream()
    ctx = MagicMock()
    ctx.__enter__.return_value = response
    provider = OpenAICompatProvider("http://localhost:8080/v1", default_model="m", **provider_args)
    events = queue.Queue()
    token = llm_calls.stream_queue.set(events)
    try:
        with patch.object(llm_calls, "choose_provider", return_value=MagicMock(provider=provider, model="m", fallback=None)), \
                patch.object(provider, "_prepare", return_value=None), patch("httpx.Client.stream", return_value=ctx):
            res = llm_calls.call_llm("x", stream_mode="reasoning_only", draft_limit=limit, tag=PUBLIC_TAG, role="answer")
    finally:
        llm_calls.stream_queue.reset(token)
    return res, len(read), [events.get_nowait() for _ in range(events.qsize())]


def test_a_long_draft_stops_and_keeps_its_metrics():
    res, read, events = ask([text("dodici car. ")] * 50)
    assert read == 2 and res["cut"] is True
    # I conteggi arrivano a ogni pezzo: la chiamata interrotta li ha
    assert (res["metrics"]["prompt_tokens"], res["metrics"]["cached_tokens"], res["metrics"]["completion_tokens"]) == (100, 90, 7)
    assert not [e for e in events if e["type"] == "content"]


def test_a_note_before_a_tool_call_is_not_cut():
    res, _, _ = ask([text("Controllo i log."), tool_call("get_logs")])
    assert "cut" not in res and res["tool_calls"][0]["name"] == "get_logs"


def test_a_started_tool_call_is_read_to_the_end():
    lines = [tool_call("get_logs"), text("testo dopo la chiamata, piu' lungo del limite"), text("ancora")]
    res, read, _ = ask(lines)
    assert read == 3 and "cut" not in res and res["tool_calls"]


@pytest.mark.parametrize("start", ["```json\n", '{"tool": ', '[{"tool": ', "<tool_call>"])
def test_a_call_written_as_text_is_read_whole(start):
    res, read, _ = ask([text(start), *[text("dodici car. ")] * 5])
    assert read == 6 and "cut" not in res


def test_without_a_limit_or_on_another_engine_nothing_stops():
    lines = [text("dodici car. ")] * 5
    assert ask(lines, limit=None)[1] == 5
    # Un altro motore o un cloud dice i token usati solo alla fine: interromperlo falserebbe la spesa
    assert ask(lines, llama_cpp=False)[1] == 5
