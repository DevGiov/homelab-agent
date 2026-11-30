"""T2, punti 2-3: i task da Telegram e le approvazioni dai canali (C2).

Telegram è il canale vero con la Bot API finta di test_telegram (`BotApi`); il grafo e i nodi finti sono quelli di
test_tasks (`world`). Dove serve un'approvazione vera, il sottografo act è l'agent loop vero con la scelta dei tool finta
e un registry finto."""
import json
import random
from unittest.mock import MagicMock

import httpx
import pytest
from test_channels import LINK_BASE, FakeChannel
from test_tasks import _finished, _status, _until, client, thread, world  # noqa: F401
from test_telegram import TOKEN, BotApi, callback, message

from app.agent import llm_calls
from app.agent.agent_loop import run_agent_loop
from app.agent.nodes.delegate import FIXED_REPLY
from app.agent.stream_session import remove_session
from app.agent.tool_schemas import ToolSelection
from app.agent.turn_resume import turn_meta
from app.channels import hub as hub_module
from app.channels import messages, threads
from app.channels.hub import (
    APPROVAL_EXPIRED,
    APPROVAL_WITHHELD,
    CANCEL_QUESTION,
    CANCELING,
    GONE,
    KEEP_GOING,
    NO_TASKS,
    NOTE_ADDED,
    NOTE_LATE,
    REQUEST_HIDDEN,
    TASK_FINISHED,
    ChannelHub,
)
from app.channels.telegram import TelegramChannel
from app.core.config import settings
from app.memory import thread_store
from app.security import approvals, audit_log, permissions
from app.tasks import store

PRIVATE = {"label": "private", "untrusted": False, "reasons": ["test"]}
INTERNAL = {"label": "internal", "untrusted": False, "reasons": ["test"]}
PUBLIC_TOOL = "save_briefing_artifact"  # risultato `public` (flows._TOOL_FLOWS): la risposta arriva in chat


@pytest.fixture
def bot(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "web_ui_url", LINK_BASE)
    monkeypatch.setattr(settings, "channel_reply_timeout_seconds", 10)

    class Bot:
        api = BotApi()
        hub = ChannelHub()
        alice = random.randint(10 ** 8, 10 ** 9)
        bob = alice + 1
        eve = alice + 2  # non ammessa

        def take(self, update):
            worker = self.channel._take(update)
            if worker is not None:
                worker.join(10)
                assert not worker.is_alive()

        def sent(self):
            """I sendMessage con l'id che la Bot API finta ha dato (la posizione della chiamata, da 1)."""
            with self.api.lock:
                return [(i + 1, p) for i, (m, p) in enumerate(self.api.calls) if m == "sendMessage"]

        def to(self, user):
            return [p for _, p in self.sent() if p["chat_id"] == user]

        def answers(self):
            return [p.get("text") for p in self.api.of("answerCallbackQuery")]

        def thread(self, user=None):
            return threads.current_thread("telegram", str(user or self.alice))

        def task_of(self, user=None):
            return next(t for t in store.list_tasks("all") if t["origin_chat"] == str(user or self.alice))

    b = Bot()
    b.channel = TelegramChannel(TOKEN, frozenset({b.alice, b.bob}), b.hub, transport=httpx.MockTransport(b.api.handler),
                                poll_timeout=1)
    b.hub.register(b.channel)
    b.channel._client = b.channel._make_client()
    monkeypatch.setattr(hub_module, "_hub", b.hub)
    yield b
    b.channel._client.close()
    for user in (b.alice, b.bob):
        remove_session(b.thread(user))


def buttons(params):
    return [(btn["text"], btn.get("callback_data") or btn.get("url"))
            for row in (params.get("reply_markup") or {}).get("inline_keyboard", []) for btn in row]


class ApprovalLoop:
    """L'agent loop vero come sottografo: il primo passo chiama `PUBLIC_TOOL`, che chiede conferma; approvato, il loop
    risponde "Fatto: il report è salvato."."""

    def __init__(self, monkeypatch, world, text):  # noqa: F811
        self.registry = MagicMock()
        self.registry.get_tools_for_mode.return_value = [{"name": PUBLIC_TOOL, "description": "",
                                                          "parameters": {"type": "object", "properties": {}}}]
        self.requests = []

        def execute_tool(tool, args, *a, **kw):
            if "approved_request" not in kw:
                req = approvals.create_approval_request(tool, args, thread_id=kw["thread_id"], mode="act",
                                                        risk_reason="scrive un file")
                self.requests.append(req)
                return approvals.approval_response(req, "Confermi?")
            return {"saved": True}

        self.registry.execute_tool.side_effect = execute_tool
        self.select = MagicMock(side_effect=[
            ToolSelection(tool_needed=True, tool_name=PUBLIC_TOOL, arguments={"title": "report-17"}, reasoning="serve"),
            ToolSelection(tool_needed=False, final_answer="Fatto.")])
        fns = {"call_llm_fn": MagicMock(return_value={"content": "Fatto: il report è salvato."}),
               "call_llm_structured_fn": self.select, "interleaved": False}
        monkeypatch.setattr("app.agent.agent_loop.get_registry_manager", lambda: self.registry)
        monkeypatch.setattr(llm_calls, "agent_loop_llm_fns", lambda *a: fns)
        world.routes[text] = "act"
        world.behaviours[text] = lambda state: run_agent_loop(text, "act", thread_id=state["thread_id"],
                                                              meta=turn_meta(state), tag=state.get("tag"), **fns)

    @property
    def request_id(self):
        return self.requests[-1].request_id

    def approved_calls(self):
        return [c for c in self.registry.execute_tool.call_args_list if "approved_request" in c.kwargs]


# --- Telegram e i task (punto 2) -------------------------------------------------------------------------

def test_the_task_reply_has_the_buttons_and_they_command_the_task(world, bot):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    gate = world.gate("sposta la cena")
    bot.take(message(1, bot.alice, "sposta la cena"))
    task_id = bot.task_of()["task_id"]
    reply = bot.to(bot.alice)[-1]
    assert reply["text"] == FIXED_REPLY
    assert buttons(reply) == [("Pausa", f"task:pause:{task_id}"), ("Annulla", f"task:cancel:{task_id}")]
    assert all(len(data.encode()) <= 64 for _, data in buttons(reply))
    assert world.entered["sposta la cena"].wait(5)

    bot.take(callback(2, bot.alice, f"task:pause:{task_id}"))
    assert store.get(task_id)["status"] == "paused"
    paused = bot.to(bot.alice)[-1]
    assert paused["text"] == "Task in pausa."
    assert buttons(paused) == [("Riprendi", f"task:resume:{task_id}"), ("Annulla", f"task:cancel:{task_id}")]

    bot.take(callback(3, bot.alice, f"task:resume:{task_id}"))
    assert store.get(task_id)["status"] == "working" and bot.to(bot.alice)[-1]["text"] == "Task ripreso."
    assert buttons(bot.to(bot.alice)[-1])[0] == ("Pausa", f"task:pause:{task_id}")

    # Annulla chiede conferma; "No" non tocca il task
    bot.take(callback(4, bot.alice, f"task:cancel:{task_id}"))
    question = bot.to(bot.alice)[-1]
    assert question["text"] == CANCEL_QUESTION == "Annullo il task? Ciò che ha già fatto resta."
    assert buttons(question) == [("Sì, annulla", f"task:cancel_yes:{task_id}"), ("No", f"task:cancel_no:{task_id}")]
    assert not store.get(task_id)["cancel_requested"]
    bot.take(callback(5, bot.alice, f"task:cancel_no:{task_id}"))
    assert bot.answers()[-1] == KEEP_GOING and not store.get(task_id)["cancel_requested"]

    bot.take(callback(6, bot.alice, f"task:cancel_yes:{task_id}"))
    assert bot.answers()[-1] == CANCELING and store.get(task_id)["cancel_requested"]
    gate.set()
    _finished(task_id, store.CANCELED)
    assert _until(lambda: bot.to(bot.alice)[-1]["text"].startswith("Task annullato. Ciò che aveva già fatto resta:"))

    bot.take(callback(7, bot.alice, f"task:pause:{task_id}"))
    assert bot.answers()[-1] == TASK_FINISHED == "Il task è già finito."


def test_a_task_of_another_chat_cannot_be_commanded(world, bot):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    gate = world.gate("sposta la cena")
    bot.take(message(1, bot.alice, "sposta la cena"))
    task_id = bot.task_of()["task_id"]
    assert world.entered["sposta la cena"].wait(5)

    for n, action in enumerate(("pause", "cancel", "cancel_yes"), start=2):
        bot.take(callback(n, bot.bob, f"task:{action}:{task_id}"))  # ammesso, ma il task è della chat di Alice
    assert bot.answers() == [GONE] * 3
    bot.take(callback(9, bot.eve, f"task:cancel_yes:{task_id}"))  # non ammessa: nessuna risposta
    assert bot.answers() == [GONE] * 3 and bot.channel.ignored["callback"] == 1
    task = store.get(task_id)
    assert task["status"] == "working" and not task["cancel_requested"] and bot.to(bot.bob) == []
    # /task di Bob non vede il task di Alice
    bot.take(message(10, bot.bob, "/task"))
    assert [p["text"] for p in bot.to(bot.bob)] == [NO_TASKS]
    gate.set()
    _finished(task_id)


def test_a_reply_to_a_task_message_is_a_note_for_the_task(world, bot):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    gate = world.gate("sposta la cena")
    bot.take(message(1, bot.alice, "sposta la cena"))
    task_id = bot.task_of()["task_id"]
    reply_id = bot.sent()[-1][0]
    assert world.entered["sposta la cena"].wait(5)

    bot.take(message(2, bot.alice, "anche il dolce", reply_to_message={"message_id": reply_id}))
    assert bot.to(bot.alice)[-1]["text"] == NOTE_ADDED == "Nota aggiunta al task."
    notes = [e["data"] for e in store.events(task_id) if e["type"] == "note"]
    assert [(n["text"], n["source"]) for n in notes] == [("anche il dolce", "telegram")]
    assert thread_store.get_thread_messages(bot.thread())[-1]["content"] == "Nota per il task: anche il dolce"
    # Lo stesso id di messaggio dalla chat di Bob non è un messaggio del task: è un turno normale
    bot.take(message(3, bot.bob, "ciao", reply_to_message={"message_id": reply_id}))
    assert [p["text"] for p in bot.to(bot.bob)] == ["chat: ciao"]
    assert len([e for e in store.events(task_id) if e["type"] == "note"]) == 1
    # Un messaggio inoltrato in risposta non è una nota
    bot.take(message(4, bot.alice, "testo di altri", reply_to_message={"message_id": reply_id},
                     forward_origin={"type": "hidden_user", "sender_user_name": "X", "date": 1}))
    assert len([e for e in store.events(task_id) if e["type"] == "note"]) == 1
    gate.set()
    _finished(task_id)


def test_a_reply_to_a_finished_task_becomes_a_turn(world, bot):  # noqa: F811
    world.routes["sposta la cena"] = "act"
    bot.take(message(1, bot.alice, "sposta la cena"))
    task_id = bot.task_of()["task_id"]
    _finished(task_id)
    # Il risultato è `private`: la notifica è l'avviso, ed è un messaggio del task
    assert _until(lambda: bot.to(bot.alice)[-1]["text"] == "Il task è finito: il risultato è nell'app.")
    notice_id = bot.sent()[-1][0]
    assert _until(lambda: messages.task_for("telegram", str(bot.alice), str(notice_id)) == task_id)

    bot.take(message(2, bot.alice, "e domani?", reply_to_message={"message_id": notice_id}))
    assert [p["text"] for p in bot.to(bot.alice)[-2:]] == [NOTE_LATE, "chat: e domani?"]
    assert NOTE_LATE == "Il task era già finito: lo tratto come un messaggio nuovo."
    assert not [e for e in store.events(task_id) if e["type"] == "note"]


def test_the_task_command_lists_the_active_tasks_of_the_chat_with_their_buttons(world, bot):  # noqa: F811
    bot.take(message(1, bot.alice, "/task"))
    assert [p["text"] for p in bot.to(bot.alice)] == [NO_TASKS] and NO_TASKS == "Nessun task attivo in questa chat."
    world.routes["uno"] = world.routes["due"] = "act"
    gate = world.gate("uno")
    bot.take(message(2, bot.alice, "uno"))
    bot.take(message(3, bot.alice, "due"))
    assert world.entered["uno"].wait(5)
    # Un task con un'etichetta che Telegram non riceve: la richiesta non si mostra
    hidden = store.create(bot.thread(), "il codice è 4321", "act", {}, None, PRIVATE, "telegram", str(bot.alice))
    ids = [t["task_id"] for t in sorted(store.list_tasks("active"), key=lambda t: t["created_at"])
           if t["origin_chat"] == str(bot.alice)]

    before = len(bot.to(bot.alice))
    bot.take(message(4, bot.alice, "/task"))
    listed = bot.to(bot.alice)[before:]
    assert [p["text"] for p in listed] == ["uno — al lavoro", "due — in coda", f"{REQUEST_HIDDEN} — in coda"]
    assert [buttons(p) for p in listed] == [[("Pausa", f"task:pause:{i}"), ("Annulla", f"task:cancel:{i}")] for i in ids]
    assert "4321" not in json.dumps(bot.api.calls)
    # Rispondere a una voce dell'elenco è una nota per quel task
    assert messages.task_for("telegram", str(bot.alice), str(bot.sent()[-1][0])) == hidden["task_id"]
    store.set_status(hidden["task_id"], store.CANCELED)
    gate.set()
    for task_id in ids[:2]:
        _finished(task_id)


# --- Approvazioni dai canali (punto 3) -------------------------------------------------------------------

@pytest.mark.parametrize("scope, action, resolution", [("once", "approve", "Approvata."),
                                                       ("chat", "approve_thread", "Approvata per questa chat."),
                                                       ("deny", "deny", "Rifiutata.")])
def test_an_approval_of_a_channel_turn_resolves_by_button_and_the_resumed_turn_answers(world, bot, monkeypatch,  # noqa: F811
                                                                                      scope, action, resolution):
    monkeypatch.setattr(settings, "tasks_enabled", False)  # il turno act resta un turno della conversazione
    loop = ApprovalLoop(monkeypatch, world, "salva il report")
    bot.take(message(1, bot.alice, "salva il report"))
    request_id = loop.request_id
    card = bot.to(bot.alice)[-1]
    assert card["text"] == 'Serve una conferma per save_briefing_artifact.\nArgomenti: {"title": "report-17"}\nMotivo: scrive un file'
    assert buttons(card) == [("Approva", f"approval:once:{request_id}"), ("Per questa chat", f"approval:chat:{request_id}"),
                             ("Rifiuta", f"approval:deny:{request_id}")]
    assert all(len(data.encode()) <= 64 for _, data in buttons(card))
    # La richiesta nata dal canale scade dopo 30 minuti
    assert approvals.get_approval_request(request_id).ttl_seconds == 30 * 60

    bot.take(callback(2, bot.alice, f"approval:{scope}:{request_id}"))
    assert bot.answers() == [resolution]
    req = approvals.get_approval_request(request_id)
    assert req.status == ("denied" if scope == "deny" else "approved") and req.resolved_by == f"telegram:{bot.alice}"
    # Il canale segue il turno ripreso e consegna la risposta come un turno normale
    assert _until(lambda: bot.to(bot.alice)[-1]["text"] == "Fatto: il report è salvato.")
    assert len(loop.approved_calls()) == (0 if scope == "deny" else 1)
    granted = permissions.list_granted_permissions(thread_id=bot.thread())
    assert any(p.get("tool_name") == PUBLIC_TOOL for p in granted.get("thread", [])) is (scope == "chat")
    # Un secondo tocco: la richiesta è già decisa
    bot.take(callback(3, bot.alice, f"approval:once:{request_id}"))
    assert bot.answers()[-1] == "Richiesta già decisa."


def test_the_preview_is_withheld_when_the_level_does_not_allow_it(world, bot, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "tasks_enabled", False)
    loop = ApprovalLoop(monkeypatch, world, "salva il report")
    thread_store.set_thread_sensitivity(bot.thread(), "private")
    bot.take(message(1, bot.alice, "salva il report"))
    card = bot.to(bot.alice)[-1]
    assert card["text"] == APPROVAL_WITHHELD == "Serve una conferma: apri l'app."
    assert buttons(card) == [("Apri nell'app", f"{LINK_BASE}/c/{bot.thread()}")]
    assert "report-17" not in json.dumps(bot.api.calls)
    exits = [(r["label"], r["flow"]) for r in audit_log.get_recent(limit=20, thread_id=bot.thread())
             if r["tool_name"] == "channel_delivery"]
    assert exits[0] == ("private", "deny")
    # Senza pulsanti mandati a questa chat, un tocco costruito a mano non decide nulla
    bot.take(callback(2, bot.alice, f"approval:once:{loop.request_id}"))
    assert bot.answers() == [GONE] and approvals.get_approval_request(loop.request_id).status == "pending"


def test_an_approval_button_from_another_chat_or_expired_decides_nothing(world, bot, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "tasks_enabled", False)
    loop = ApprovalLoop(monkeypatch, world, "salva il report")
    bot.take(message(1, bot.alice, "salva il report"))
    request_id = loop.request_id
    bot.take(callback(2, bot.bob, f"approval:once:{request_id}"))
    assert bot.answers() == [GONE] and approvals.get_approval_request(request_id).status == "pending"

    approvals.get_approval_request(request_id).created_at -= 30 * 60 + 1
    bot.take(callback(3, bot.alice, f"approval:once:{request_id}"))
    assert bot.answers()[-1] == APPROVAL_EXPIRED == "Richiesta scaduta."
    assert approvals.get_approval_request(request_id).status == "expired" and loop.approved_calls() == []


def test_an_approval_inside_a_channel_task_resolves_by_button_and_the_result_is_notified(world, bot, monkeypatch):  # noqa: F811
    loop = ApprovalLoop(monkeypatch, world, "salva il report")
    bot.take(message(1, bot.alice, "salva il report"))
    task_id = bot.task_of()["task_id"]
    _status(task_id, store.INPUT_REQUIRED)
    assert _until(lambda: bot.to(bot.alice)[-1]["text"].startswith("Serve una conferma per save_briefing_artifact."))
    card_id, card = bot.sent()[-1]
    request_id = loop.request_id
    assert buttons(card)[0] == ("Approva", f"approval:once:{request_id}")
    # La richiesta è un messaggio del task: rispondere a lei è una nota
    assert _until(lambda: messages.task_for("telegram", str(bot.alice), str(card_id)) == task_id)

    bot.take(callback(2, bot.alice, f"approval:once:{request_id}"))
    assert bot.answers() == ["Approvata."]
    _finished(task_id)
    assert _until(lambda: bot.to(bot.alice)[-1]["text"] == "Fatto: il report è salvato.")
    assert approvals.get_approval_request(request_id).resolved_by == f"telegram:{bot.alice}"
    assert len(loop.approved_calls()) == 1


def test_an_approval_preview_through_the_hub(monkeypatch):
    """Il hub da solo, con un canale finto: anteprima accorciata, motivo, segreti tolti; con un'etichetta oltre il livello
    del canale solo l'avviso; un canale senza pulsanti non riceve mai i pulsanti di risposta."""
    monkeypatch.setattr(settings, "web_ui_url", LINK_BASE)
    hub = ChannelHub()
    channel = FakeChannel()
    hub.register(channel)
    req = approvals.create_approval_request("run_command", {"command": "echo " + "x" * 400 + " ghp_" + "a" * 36},
                                            thread_id="t-hub", mode="act", risk_reason="comando")
    assert hub.ask_approval("fake", "c1", req.request_id, INTERNAL, thread_id="t-hub")
    sent = channel.sent[-1][1]
    text = sent.chunks[0]
    assert text.startswith("Serve una conferma per run_command.\nArgomenti: echo xxx") and text.endswith("\nMotivo: comando")
    assert len(text.split("\n")[1]) <= len("Argomenti: ") + 300 and "ghp_" not in text
    assert [a.token for a in sent.actions] == [f"approval:{s}:{req.request_id}" for s in ("once", "chat", "deny")]
    assert messages.approval_sent("fake", "c1", req.request_id)

    hub.ask_approval("fake", "c2", req.request_id, PRIVATE, thread_id="t-hub")
    withheld = channel.sent[-1][1]
    assert withheld.chunks == [APPROVAL_WITHHELD] and [a.kind for a in withheld.actions] == ["open"]
    assert not messages.approval_sent("fake", "c2", req.request_id)
    assert hub.ask_approval("assente", "c1", req.request_id, INTERNAL) is False
