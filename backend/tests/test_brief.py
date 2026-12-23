"""La riscrittura di una richiesta grezza (app.agent.brief)."""
from unittest.mock import patch

import pytest

from app.agent import brief
from app.agent.brief import Brief
from app.security.flows import tag_of

TAG = tag_of("private", "conversazione")


def improve(result, text="eliminalo", **kwargs):
    with patch("app.agent.llm_calls.call_llm_structured", return_value=result) as call:
        return brief.improve(text, tag=TAG, **kwargs), call


def test_the_call_declares_its_role_and_sensitivity_and_does_not_stream():
    res, call = improve(Brief(prompt=" Elimina il record. "), model="m")
    assert res == Brief(prompt="Elimina il record.")
    sent = call.call_args.kwargs
    assert (sent["tag"], sent["role"], sent["model"], sent["reasoning_phase"], sent["images"]) == (TAG, "brief", "m", None, [])


def test_the_conversation_is_separate_from_the_message_and_bounded():
    _, call = improve(Brief(prompt="x"), conversation="vecchio " * 2000 + "User: crea prova.home.lab")
    prompt = call.call_args.args[0]
    assert prompt.endswith("<message>\neliminalo\n</message>") and "crea prova.home.lab" in prompt
    assert len(prompt) < brief.MAX_CONTEXT_CHARS + 200
    assert "<conversation>" not in improve(Brief(prompt="x"))[1].call_args.args[0]


@pytest.mark.parametrize("question, expected", [("null", None), (" ", None), (None, None), ("Quale container?", "Quale container?")])
def test_an_empty_question_is_no_question(question, expected):
    assert improve(Brief(prompt="x", question=question))[0].question == expected


@pytest.mark.parametrize("result", [None, Brief(prompt="  ")])
def test_without_a_valid_rewrite_the_user_text_stays(result):
    assert improve(result)[0] is None
