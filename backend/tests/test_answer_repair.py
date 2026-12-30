"""Caratteri di un'altra scrittura in una risposta: si riscrivono solo le frasi che li hanno, e senza un esito valido il
testo resta com'era."""
import time
from unittest.mock import patch

import pytest

from app.agent import answer_repair, llm_calls
from app.agent.answer_repair import Repair, Repairs
from app.agent.nodes.respond import respond_node
from app.agent.stream_session import StreamSession, current_session_var
from app.llm import roles
from app.security import flows

GOOD = "La prima frase va bene."
BAD = "Il resto è secondo quanto描述 dalle fonti."
FIXED = "Il resto è secondo quanto descritto dalle fonti."
ANSWER = f"{GOOD} {BAD}\n\n- Il nodo è in ascolto passivo硬件."


def _flagged(text, **kwargs):
    return [text[start:end] for start, end in answer_repair.flagged(text, **kwargs)]


def _repair(text, reply, request="Com'è messo il nodo?", sources="", **kwargs):
    with patch.object(llm_calls, "call_llm_structured", return_value=reply) as call:
        out = answer_repair.repair(text, request=request, sources=sources, tag=flows.PUBLIC_TAG, model="m", **kwargs)
    return out, call


def test_only_the_sentences_with_foreign_characters_are_found_without_the_list_marker():
    assert _flagged(ANSWER) == [BAD, "Il nodo è in ascolto passivo硬件."]
    for text in ("Il valore è 5 µs, con α e β.", "Tutto bene.", "这是一个中文句子。"):
        assert _flagged(text) == []
    for sentence in ("La porta è открыт oggi.", "Il file 파일 manca.", "Usa la コマンド giusta."):
        assert _flagged(sentence) == [sentence]


@pytest.mark.parametrize("text", [
    "```\nprint('描述')  # 描述 nel codice\n```",
    "Il comando `echo 描述` stampa il testo.",
    "> Il manuale dice 描述 in questo punto.",
    "La scritta «硬件» è sul pulsante.",
    'La scritta "硬件" è sul pulsante.',
    "La pagina è [questa](https://example.org/硬件) del sito.",
])
def test_code_quotes_and_links_are_left_alone(text):
    assert _flagged(text) == []


def test_a_script_of_the_request_or_of_the_sources_is_not_an_error():
    assert _flagged(BAD, request="Come si scrive 谢谢?") == []
    assert _flagged(BAD, request="Как дела?") == [BAD]  # un'altra scrittura non scusa questa
    assert _flagged(BAD, sources="硬件" * 10) == []
    # Il menu delle lingue di un sito non basta
    assert _flagged(BAD, sources="English 中文 日本語") == [BAD]


def test_the_flagged_sentences_are_replaced_and_the_rest_is_untouched():
    out, call = _repair(ANSWER, Repairs(repairs=[Repair(index=1, text="Il nodo è in ascolto passivo dell'hardware."),
                                                 Repair(index=0, text=FIXED), Repair(index=7, text="x")]))
    assert out == f"{GOOD} {FIXED}\n\n- Il nodo è in ascolto passivo dell'hardware."
    assert call.call_count == 1
    prompt = call.call_args.args[0]
    assert BAD in prompt and GOOD not in prompt and "Com'è messo il nodo?" in prompt
    sent = call.call_args.kwargs
    assert (sent["role"], sent["thinking"], sent["model"]) == (roles.REPAIR, "low", "m")
    assert sent["tag"] == flows.PUBLIC_TAG and sent["log_output"] is False


def test_no_foreign_characters_means_no_call():
    out, call = _repair(f"{GOOD} Fine.", None)
    assert out == f"{GOOD} Fine." and call.call_count == 0
    out, call = _repair("\n".join([BAD] * 9), Repairs(repairs=[Repair(index=0, text=FIXED)]))
    assert out == "\n".join([BAD] * 9) and call.call_count == 0  # tante frasi: è voluto


SOURCE = "La `porta 22` di 3 nodi描述 è qui: https://example.org/a oggi."
KEPT = "La `porta 22` di 3 nodi descritti è qui: https://example.org/a oggi."


@pytest.mark.parametrize("fix", [
    "",
    KEPT.replace("descritti", "描述"),
    KEPT + " e ancora" * 10,
    "Sì.",
    KEPT.replace("\u00e8 qui", "\u00e8\nqui"),
    KEPT.replace("`porta 22`", "`porta 23`"),
    KEPT.replace("di 3 nodi", "di tre nodi"),
    KEPT.replace("example.org/a", "example.org/b"),
])
def test_an_answer_that_is_not_acceptable_keeps_the_original(fix):
    assert _repair(SOURCE, Repairs(repairs=[Repair(index=0, text=fix)]))[0] == SOURCE


def test_a_good_fix_of_the_same_sentence_is_taken():
    assert _repair(SOURCE, Repairs(repairs=[Repair(index=0, text=KEPT)]))[0] == KEPT


@pytest.mark.parametrize("failure", [None, ValueError("x"), llm_calls.LLMCallFailed("spento", None)])
def test_a_failed_call_keeps_the_original(failure):
    with patch.object(llm_calls, "call_llm_structured", side_effect=[failure]):
        assert answer_repair.repair(BAD, request="r", sources="", tag=flows.PUBLIC_TAG) == BAD


def test_a_slow_call_is_not_waited_for_and_does_not_stream():
    seen = []

    def slow(*args, **kwargs):
        seen.append((llm_calls.stream_queue.get(), current_session_var.get()))
        time.sleep(0.6)
        return Repairs(repairs=[Repair(index=0, text=FIXED)])

    session = StreamSession("t-repair")
    tokens = llm_calls.stream_queue.set(session), current_session_var.set(session)
    started = time.monotonic()
    try:
        with patch.object(llm_calls, "call_llm_structured", side_effect=slow):
            assert answer_repair.repair(BAD, request="r", sources="", tag=flows.PUBLIC_TAG, timeout=0.1) == BAD
        assert llm_calls.stream_queue.get() is session  # solo nel contesto della chiamata
    finally:
        llm_calls.stream_queue.reset(tokens[0])
        current_session_var.reset(tokens[1])
    assert time.monotonic() - started < 0.5 and seen == [(None, None)]


def _turn(**state):
    base = {"thread_id": "t-repair", "task": "Com'è messo il nodo?", "final_response": BAD, "mode": "chat", "incognito": True,
            "tag": flows.PUBLIC_TAG.to_dict()}
    with patch.object(llm_calls, "call_llm_structured", return_value=Repairs(repairs=[Repair(index=0, text=FIXED)])) as call:
        return respond_node({**base, **state})["final_response"], call.call_count


def test_the_answer_of_a_text_turn_comes_out_repaired():
    assert _turn() == (FIXED, 1)
    assert _turn(channel="telegram") == (FIXED, 1)


@pytest.mark.parametrize("state", [
    {"channel": "voice"},
    {"error": "il server non risponde"},
    {"approval_required": True},
    {"execution_trace": [{"tool_name": "http_get", "result": {"content": "硬件" * 10}}]},
    {"web_prefetch_data": {"summary_text": "硬件" * 10}},
])
def test_no_repair_in_a_call_for_what_is_not_an_answer_or_when_the_sources_are_in_that_script(state):
    assert _turn(**state) == (BAD, 0)


def test_the_result_of_a_job_asked_in_a_call_is_read_in_the_chat_and_comes_out_repaired():
    assert _turn(channel="voice", task_id="tsk_1") == (FIXED, 1)


def test_in_a_short_title_the_right_words_may_be_longer_than_the_sentence():
    title = "Data\u7406\u89e3\u7684 giorno"
    fixed = "Data di riferimento del giorno"
    assert _repair(f"## {title}\n\nTesto.", Repairs(repairs=[Repair(index=0, text=fixed)]))[0] == f"## {fixed}\n\nTesto."
    far = fixed + " e molte altre cose che nella frase non c'erano affatto"
    assert _repair(f"## {title}", Repairs(repairs=[Repair(index=0, text=far)]))[0] == f"## {title}"


def test_the_saved_episode_has_the_repaired_answer():
    with patch("app.agent.nodes.respond._remember_after_delivery") as remember:
        _turn(mode="act", incognito=False, execution_trace=[{"tool_name": "things_list", "result": {}}])
    assert remember.call_args.args[0]["final_response"] == FIXED


def test_a_much_shorter_sentence_is_not_a_repair():
    assert _repair(BAD, Repairs(repairs=[Repair(index=0, text="Ok.")]))[0] == BAD


def test_a_stopped_turn_is_not_repaired():
    session = StreamSession("t-repair")
    session.stop_event.set()
    token = current_session_var.set(session)
    try:
        assert _turn() == (BAD, 0)
    finally:
        current_session_var.reset(token)
