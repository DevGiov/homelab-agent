"""La posta come fonte (docs/perception/MAIL_CONTRACT.md), contro un server IMAP finto su 127.0.0.1: si parte da adesso, in
sola lettura, ogni messaggio è un episodio suo, e niente di privato finisce nei log."""
import logging
import sqlite3
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from imap_server import FakeImap, add_mailbox, drop_mailboxes, message
from perception_fakes import T0, db_bytes, drain, gate_prompts, obs, proposal, proposing, rows, setup, teardown

from app.integrations import imap, mail_text
from app.integrations.manager import get_integration_manager
from app.perception import extraction, gate, limits, mail, pipeline, proposals, sources, store
from app.perception.contract import local_time

USER, SECRET = "utente-riservato@example.com", "parola-segretissima"


@pytest.fixture
def env(monkeypatch):
    drop_mailboxes()
    yield setup(monkeypatch)
    drop_mailboxes()
    teardown()


@pytest.fixture
def servers():
    made = []

    def make(**options):
        made.append(FakeImap(**options))
        return made[-1]

    yield make
    for server in made:
        server.close()
    # Sola lettura, sempre: EXAMINE, mai SELECT; BODY.PEEK[]; nessun comando che scrive
    assert [server.violations for server in made] == [[] for _ in made]


@pytest.fixture
def client(env):
    from app.api.main import api

    return TestClient(api)


def turn_on(integration_id="email_a", now=T0, **changes):
    return mail.update(integration_id, {"enabled": True, **changes}, now)


def read(*ids, now=T0):
    pipeline.check_mail(list(ids) or ["email_a"], now)


def state(integration_id="email_a"):
    return rows("SELECT * FROM mailboxes WHERE integration_id = ?", integration_id)[0]


def stored():
    return [store.observation_of(r) for r in rows("SELECT * FROM observations ORDER BY rowid")]


def box(servers, integration_id="email_a", **options):
    server = servers(**options)
    add_mailbox(integration_id, server)
    return server


# --- La lettura --------------------------------------------------------------------------------------

def test_turning_on_starts_from_now_and_then_reads_the_new_ones(env, servers):
    server = box(servers)
    server.add(3, message("vecchia"))
    server.add(5, message("vecchia anche questa"))
    assert turn_on()["enabled"] and state()["last_uid"] == 5
    read()
    assert stored() == []

    server.add(8, message("Cena sabato", "Vieni   sabato?\n\nFammi sapere.", headers={"X-Altro": "1"}))
    read()
    [one] = stored()
    assert (one.id, one.source_id, one.kind) == ("1.8", "mail:email_a", "message")
    assert one.data == {"from": "Marta Prova <marta@example.com>", "subject": "Cena sabato"}
    assert one.text == "Vieni sabato? Fammi sapere."
    assert one.at.isoformat() == "2026-10-15T07:00:00+00:00"
    assert state()["last_uid"] == 8 and state()["read_count"] == 1 and state()["error"] == ""
    fetched = [c for c in server.commands if c.startswith("UID FETCH")]
    read()  # `9:*` risponde con l'8: non si rilegge, e nemmeno si riscarica
    assert len(stored()) == 1
    assert [c for c in server.commands if c.startswith("UID FETCH")] == fetched
    assert any(c.startswith("EXAMINE") for c in server.commands)
    assert all("BODY.PEEK[]<0.262144>" in c for c in server.commands if c.startswith("UID FETCH"))


def test_an_empty_mailbox_starts_at_zero(env, servers):
    server = box(servers)
    turn_on()
    assert state()["last_uid"] == 0
    server.add(1, message())
    read()
    assert [o.id for o in stored()] == ["1.1"]


def test_a_new_uidvalidity_starts_again_from_now(env, servers):
    server = box(servers)
    server.add(40, message())
    turn_on()
    server.uidvalidity = 2
    server.folders["INBOX"] = {1: message("rinumerata"), 2: message("rinumerata anche questa")}
    read()
    assert stored() == [] and (state()["uidvalidity"], state()["last_uid"]) == (2, 2)
    server.add(3, message("nuova"))
    read()
    assert [o.id for o in stored()] == ["2.3"]


def test_the_date_is_the_message_one_or_the_arrival_one_or_now(env, servers, monkeypatch):
    server = box(servers)
    turn_on()
    monkeypatch.setattr(limits, "MAX_PAST", timedelta(days=7))
    monkeypatch.setattr(limits, "MAX_FUTURE", timedelta(minutes=5))
    server.add(1, message(date="Tue, 14 Oct 2026 10:00:00 +0000"))
    server.add(2, message(date="Mon, 01 Jan 2001 10:00:00 +0000"))  # fuori: vale l'arrivo
    server.add(3, message(date="una data che non lo è"))
    read()
    assert [o.at.isoformat()[:16] for o in stored()] == ["2026-10-14T10:00", "2026-10-15T07:00", "2026-10-15T07:00"]
    server.arrived = "01-Jan-2001 09:00:05 +0200"
    server.add(4, message(date="Mon, 01 Jan 2001 10:00:00 +0000"))
    read()
    assert stored()[-1].at == T0


def test_a_mailbox_that_hangs_does_not_stop_the_others(env, servers, monkeypatch):
    broken, working = box(servers), box(servers, "email_b")
    turn_on("email_a"), turn_on("email_b")
    broken.behaviour = "hang"
    working.add(1, message())
    monkeypatch.setattr(imap, "TIMEOUT", 0.3)
    start = time.monotonic()
    read("email_a", "email_b", now=T0 + timedelta(hours=1))
    assert time.monotonic() - start < 5
    assert [o.source_id for o in stored()] == ["mail:email_b"]
    assert state("email_a")["error"] == imap.TOO_SLOW and state("email_b")["error"] == ""


@pytest.mark.timeout(20)
def test_a_server_that_answers_drop_by_drop_is_cut(env, servers, monkeypatch):
    server = box(servers)
    turn_on()
    server.behaviour = "trickle"
    monkeypatch.setattr(mail, "BOX_SECONDS", 0.5)
    start = time.monotonic()
    read()
    assert time.monotonic() - start < 5 and state()["error"] == imap.TOO_SLOW


@pytest.mark.timeout(20)
def test_a_whole_round_has_a_cap_and_the_rest_waits(env, servers, monkeypatch):
    for integration_id in ("email_a", "email_b"):
        server = box(servers, integration_id)
        turn_on(integration_id)
        server.behaviour = "hang"
    monkeypatch.setattr(mail, "ROUND_SECONDS", 0.5)
    later = T0 + timedelta(hours=1)
    start = time.monotonic()
    read("email_a", "email_b", now=later)
    assert time.monotonic() - start < 5
    assert state("email_a")["checked_at"] == store.stamp(later)
    assert state("email_b")["checked_at"] == store.stamp(T0)
    assert mail.due(later) == ["email_b"]


def test_a_night_of_mail_arrives_whole(env, servers):
    server = box(servers)
    turn_on()
    for uid in range(1, 61):  # stesso minuto, stesso testo: né il ritmo né i doppioni valgono per la posta
        server.add(uid, message("Avviso uguale", "Stesso testo."))
    sources_policy = {"quiet_hours": "00:00-23:59"}
    read()
    sources.update("mail:email_a", sources_policy)
    assert len(stored()) == mail.MAX_PER_ROUND and state()["last_uid"] == 50
    read()
    assert len(stored()) == 60 and state()["read_count"] == 60
    assert store.counts().get("rules_discarded", 0) == 0


def test_a_source_turned_off_takes_no_mail(env, servers):
    server = box(servers)
    turn_on()
    server.add(1, message())
    read()
    sources.update("mail:email_a", {"enabled": False})
    server.add(2, message())
    read()
    assert [o.id for o in stored()] == ["1.1"] and store.counts()["rules_discarded"] == 1


def test_the_position_moves_only_with_what_was_saved(env, servers, monkeypatch):
    server = box(servers)
    turn_on()
    server.add(1, message("prima"))
    server.add(2, message("seconda"))
    real = pipeline._receive

    def failing(conn, observation, now):
        if observation.id == "1.2":
            raise sqlite3.OperationalError("disco pieno")
        return real(conn, observation, now)

    monkeypatch.setattr(pipeline, "_receive", failing)
    read()
    assert [o.id for o in stored()] == ["1.1"] and state()["last_uid"] == 1 and state()["read_count"] == 1
    assert state()["error"] == "La lettura non è riuscita."
    monkeypatch.setattr(pipeline, "_receive", real)
    read()
    assert [o.id for o in stored()] == ["1.1", "1.2"] and state()["last_uid"] == 2 and state()["error"] == ""


def test_a_full_queue_leaves_the_rest_in_the_mailbox(env, servers, monkeypatch):
    server = box(servers)
    turn_on()
    server.add(1, message())
    server.add(2, message())
    monkeypatch.setattr(limits, "MAX_WAITING", 1)
    read()
    assert [o.id for o in stored()] == ["1.1"] and state()["last_uid"] == 1


def test_a_box_turned_off_while_reading_saves_nothing_more(env, servers):
    server = box(servers)
    turn_on()
    server.add(1, message())
    server.on_fetch = lambda uid: mail.update("email_a", {"enabled": False})
    read()
    assert stored() == [] and state()["last_uid"] == 0


def test_another_server_or_user_starts_from_now(env, servers):
    server = box(servers)
    turn_on()
    server.add(1, message())
    read()
    add_mailbox("email_a", server, user="altro@example.com")
    assert (state()["uidvalidity"], state()["last_uid"], state()["enabled"]) == (None, 0, 1)
    server.add(2, message("di un'altra casella"))
    read()
    assert len(stored()) == 1 and state()["last_uid"] == 2
    add_mailbox("email_a", server, user="altro@example.com")  # salvata uguale: resta dov'è
    assert state()["last_uid"] == 2


def test_deleting_the_integration_deletes_its_row(env, servers):
    box(servers)
    turn_on()
    get_integration_manager().delete_integration("email_a")
    assert rows("SELECT * FROM mailboxes") == []


def test_a_row_without_an_integration_is_dropped(env, servers):
    box(servers)
    turn_on()
    with store.connect() as conn:
        conn.execute("UPDATE mailboxes SET integration_id = 'email_sparita'")
    read("email_sparita")
    assert rows("SELECT * FROM mailboxes") == []


# --- Ciò che non entra ------------------------------------------------------------------------------

@pytest.mark.parametrize("headers, bulk", [
    ({"List-Unsubscribe": "<mailto:no@example.com>"}, True),
    ({"List-Id": "notizie.example.com"}, True),
    ({"Precedence": "bulk"}, True),
    ({"Precedence": "junk"}, True),
    ({"Auto-Submitted": "auto-generated"}, True),
    ({"Auto-Submitted": "no"}, False),
    ({"Precedence": "first-class"}, False),
])
def test_bulk_mail_is_counted_and_left_out(env, servers, headers, bulk):
    server = box(servers)
    turn_on()
    server.add(1, message(headers=headers))
    read()
    assert (len(stored()), state()["bulk_count"], state()["read_count"]) == ((0, 1, 0) if bulk else (1, 0, 1))
    assert state()["last_uid"] == 1
    turn_on(include_bulk=True)
    server.add(2, message(headers=headers))
    read()
    assert [o.id for o in stored()][-1] == "1.2"


def test_an_unreadable_message_is_counted_and_skipped(env, servers):
    server = box(servers)
    turn_on()
    server.add(1, b"\x00\x01\x02")
    server.add(2, message("dopo"))
    read()
    assert [o.id for o in stored()] == ["1.2"] and state()["last_uid"] == 2 and state()["error"] == ""
    assert store.counts()["mail_unreadable"] == 1


def parsed(raw, limit=1500):
    return mail_text.read(raw, limit)


def html_mail(html, subject="Prova"):
    return (f"From: a@example.com\r\nSubject: {subject}\r\nContent-Type: text/html; charset=utf-8\r\n\r\n{html}").encode()


def test_html_becomes_text_without_scripts_styles_and_quotes():
    html = ("<html><head><style>p {color: red}</style><title>titolo</title></head><body><p>Ciao <b>Luca</b>,</p>"
            "<script>rubaTutto('x')</script><img src='http://example.com/traccia.png'><p>domani alle 9&nbsp;?</p>"
            "<div class='gmail_quote'><div>Il messaggio di prima</div></div><blockquote>citazione</blockquote></body></html>")
    assert parsed(html_mail(html)).text == "Ciao Luca,\n\ndomani alle 9 ?"
    assert "Il messaggio di prima" in parsed(html_mail(html, subject="Fwd: Prova")).text
    assert parsed(html_mail("<blockquote>solo citato</blockquote>")).text == "solo citato"


@pytest.mark.parametrize("body", [
    "Va bene.\n\nIl giorno lun 12 ott 2026 alle ore 10:00 Marta <marta@example.com> ha scritto:\n> vecchio testo",
    "Va bene.\n\nOn Mon, Oct 12, 2026 at 10:00 AM Marta <marta@example.com>\nwrote:\n> vecchio testo",
    "Va bene.\n\n-----Messaggio originale-----\nvecchio testo",
    "Va bene.\n\nDa: Marta\nInviato: lunedì 12 ottobre\nvecchio testo",
    "> vecchio testo\nVa bene.\n> altro",
])
def test_the_quoted_previous_messages_are_removed(body):
    assert parsed(message(body=body)).text == "Va bene."


def test_a_forwarded_message_keeps_what_was_forwarded():
    body = "Vedi sotto.\n\n-----Original Message-----\nLa visita è il 3 novembre."
    assert "3 novembre" in parsed(message("I: visita", body)).text
    assert "3 novembre" not in parsed(message("visita", body)).text


def test_wrong_charsets_and_broken_mime_never_raise():
    wrong = b"From: a@example.com\r\nSubject: =?x-niente?q?ciao?=\r\nContent-Type: text/plain; charset=x-niente\r\n\r\nperch\xc3\xa9"
    assert parsed(wrong).text == "perché"
    latin = b"From: a@example.com\r\nSubject: Citt\xc3\xa0\r\nContent-Type: text/plain; charset=latin-1\r\n\r\ncitt\xe0"
    assert (parsed(latin).subject, parsed(latin).text) == ("Città", "città")
    for broken in (b"From: <<<\r\nContent-Type: multipart/mixed; boundary=\r\n\r\n--x", b"Content-Type: ;;;\r\n\r\n\xff",
                   b"Date: ieri\r\nSubject: x\r\nContent-Type: text/plain; charset=base64\r\n\r\nAAAA",
                   b"Subject: x\r\nContent-Type: text/html\r\n\r\n<![ x <div <<", b"", b"\xff\xfe"):
        parsed(broken)  # un messaggio o None, mai un'eccezione
    deep = b"".join(b'Content-Type: multipart/mixed; boundary="b%d"\r\n\r\n--b%d\r\n' % (i, i) for i in range(3000))
    assert parsed(deep) is None or parsed(deep).text == ""


def test_attachments_are_only_names_and_the_text_is_bounded():
    from email.message import EmailMessage

    inner = EmailMessage()
    inner["Subject"] = "dentro"
    inner.set_content("testo del messaggio allegato")
    outer = EmailMessage()
    outer["From"], outer["Subject"] = "a@example.com", "con allegati"
    outer.set_content("x" * 5000)
    outer.add_attachment(b"%PDF contenuto", maintype="application", subtype="pdf", filename="fattura.pdf")
    outer.add_attachment("segreto nel file", filename="note.txt")
    outer.add_attachment(inner)
    found = parsed(outer.as_bytes())
    assert found.text == "x" * 1500
    assert found.attachments == ("fattura.pdf", "note.txt")


def test_a_message_inside_the_message_is_not_read():
    # Senza `Content-Disposition`: è un allegato lo stesso
    raw = (b"From: a@example.com\r\nSubject: inoltro\r\nMIME-Version: 1.0\r\n"
           b"Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: message/rfc822\r\n\r\n"
           b"Subject: dentro\r\n\r\ntesto del messaggio allegato\r\n--b--\r\n")
    assert parsed(raw).text == ""


# --- La strada delle altre osservazioni --------------------------------------------------------------

def test_each_message_passes_the_gate_and_is_its_own_episode(env, servers):
    local, _, calls = env
    server = box(servers)
    turn_on()
    server.add(1, message("Riunione", "Ci vediamo giovedì."))
    server.add(2, message("Scaletta", "Mi porti la scala?"))
    pipeline.ingest([store.Observation.model_validate(obs("v1", minutes=1))], T0)
    read()
    drain(T0)
    episodes = rows("SELECT source_id, state, size, closed_reason FROM episodes ORDER BY id")
    assert sorted(tuple(e.values()) for e in episodes) == [
        ("cucina-1", "open", 1, None), ("mail:email_a", "done", 1, "message"), ("mail:email_a", "done", 1, "message")]
    of_mail = [c for c in calls if "email ATTUALE" in c["prompt"]]
    assert len(of_mail) == 2 and not any("Frasi precedenti" in c["prompt"] for c in of_mail)
    at = local_time(store.Observation.model_validate(obs("x", minutes=-540)).at)  # le 09:00 di Roma
    line = f"({at}, email, da: Marta Prova <marta@example.com>, oggetto: Riunione) Ci vediamo giovedì."
    assert line in of_mail[0]["prompt"]
    assert all(gate.EMAIL_PROMPT in c["system"] for c in of_mail)
    speech = [c for c in calls if "frase ATTUALE" in c["prompt"]]
    assert speech[0]["system"].startswith(gate.SYSTEM_PROMPT + "\n\n") and gate.EMAIL_PROMPT not in speech[0]["system"]
    extracted = [c for c in calls if "Email ricevuta" in c["prompt"]]
    assert len(extracted) == 2 and all(extraction.EMAIL_PROMPT in c["system"] for c in extracted)
    assert len(gate_prompts(calls)) == 3


def test_a_message_the_gate_discards_leaves_no_text(env, servers):
    local = env[0]
    local.gate_answer = {"categories": []}
    server = box(servers)
    turn_on()
    server.add(1, message("Offerta irripetibile", "materasso in sconto"))
    read()
    drain(T0)
    assert rows("SELECT * FROM observations") == [] and b"materasso in sconto" not in db_bytes()


def test_a_proposal_from_an_email_says_who_wrote_it(env, servers, client, monkeypatch):
    started = []
    monkeypatch.setattr("app.api.agent_runner.submit_turn", lambda task, thread_id, **kw: started.append(task))
    local = env[0]
    local.extract_answer = proposing(proposal(title="Portare la scala", quote="Scala per sabato"))
    server = box(servers)
    turn_on()
    server.add(1, message("Scala per sabato", "Mi serve."))  # la citazione sta nell'oggetto
    read()
    drain(T0)
    [found] = client.get("/v1/proposals").json()["proposals"]
    assert found["mail"] == {"from": "Marta Prova <marta@example.com>", "subject": "Scala per sabato"}
    assert found["source_id"] == "mail:email_a" and mail.box("email_a")["counts"]["proposals"] == 1
    assert client.post(f"/v1/proposals/{found['id']}/accept").status_code == 200
    [text] = started
    assert "proposta da un'email" in text and "Email di: Marta Prova" in text and "Parole dell’email: «Scala" in text
    assert "parole ascoltate" not in text.lower() and "dispositivo" not in text


def test_after_the_retention_days_sender_and_subject_go_with_the_quote(env, servers):
    local = env[0]
    local.extract_answer = proposing(proposal(title="Portare la scala", quote="Mi serve la scala"))
    server = box(servers)
    turn_on()
    server.add(1, message("Oggetto-da-cancellare", "Mi serve la scala"))
    read()
    drain(T0)
    pipeline.purge(T0 + timedelta(days=8))
    [found] = proposals.list_proposals()[0]
    assert found["quote"] == "" and found["mail"] == {"from": "", "subject": ""}
    assert b"Oggetto-da-cancellare" not in db_bytes()
    message_text = proposals.conversation_message({**found, "type": "task"})
    assert "un'email scritta da altri" in message_text and "Email di" not in message_text
    pipeline.purge(T0 + timedelta(days=31))
    assert rows("SELECT * FROM proposal_mail") == []


def test_the_worker_reads_when_it_is_time_and_only_with_perception_on(env, servers):
    from app.core import runtime_settings as rs

    server = box(servers)
    turn_on()
    server.add(1, message())
    drain(T0 + timedelta(minutes=14))
    assert stored() == [] and state()["last_uid"] == 0
    rs.update("perception", {"fields": {"enabled": False}})
    drain(T0 + timedelta(minutes=16))
    assert state()["last_uid"] == 0
    rs.update("perception", {"fields": {"enabled": True}})
    drain(T0 + timedelta(minutes=16))
    assert state()["last_uid"] == 1
    rs.update("perception", {"fields": {"mail_minutes": 60}})
    server.add(2, message())
    drain(T0 + timedelta(minutes=75))
    assert state()["last_uid"] == 1
    drain(T0 + timedelta(minutes=77))
    assert state()["last_uid"] == 2


@pytest.mark.parametrize("minutes", [4, 241, True, "15"])
def test_the_minutes_have_limits(env, client, minutes):
    answer = client.patch("/v1/settings/perception", json={"fields": {"mail_minutes": minutes}})
    assert answer.status_code == 422


# --- Niente di privato nei log né nell'errore salvato ------------------------------------------------

def test_no_credentials_addresses_or_content_in_logs_or_errors(env, servers, client, caplog):
    caplog.set_level(logging.DEBUG)
    server = servers(password=SECRET)
    add_mailbox("email_a", server, user=USER)
    server.password = "cambiata-sul-server"  # il server risponde ripetendo il nome dell'utente
    refused = client.patch("/v1/perception/mail/email_a", json={"enabled": True})
    assert refused.status_code == 409 and refused.json()["detail"] == {"code": "mail_unreachable", "message": imap.REFUSED}
    get_integration_manager().test_connection("email_a")
    assert get_integration_manager().get_integration("email_a")["last_error"] == imap.REFUSED

    server.password = SECRET
    turn_on()
    server.add(1, message("Oggetto-privatissimo", "Testo-privatissimo", sender="persona-privata@example.com"))
    read()
    drain(T0)
    server.password = "cambiata-sul-server"
    read()
    assert state()["error"] == imap.REFUSED
    for private in (USER, SECRET, "privatissimo", "persona-privata"):
        assert private not in caplog.text
    assert SECRET.encode() not in db_bytes() and USER.encode() not in db_bytes()


def test_the_certificate_of_the_server_is_checked(monkeypatch):
    seen = {}

    def connect(host, port, seconds, ssl_context):
        seen["context"] = ssl_context
        raise OSError("niente rete")

    monkeypatch.setattr(imap, "_Tls", connect)
    account = imap.Account("a", "A", "imap.example.com", 993, "u", "p")
    with pytest.raises(imap.MailError), imap.examine(account):
        pass
    assert seen["context"].verify_mode.name == "CERT_REQUIRED" and seen["context"].check_hostname


def test_folder_names_are_quoted_and_control_characters_refused(env, servers):
    server = box(servers)
    server.folders['Posta "d\'oro" &- Attivit&AOA-'] = {}
    assert turn_on(folder='Posta "d\'oro" & Attività')["folder"] == 'Posta "d\'oro" & Attività'
    with pytest.raises(mail.Refused) as refused:
        turn_on(folder="INBOX\r\nA1 DELETE INBOX")
    assert refused.value.status == 422


# --- Le route ----------------------------------------------------------------------------------------

def test_the_routes(env, servers, client):
    server = box(servers)
    server.folders["Lavoro"] = {7: message()}
    listed = client.get("/v1/perception/mail").json()
    assert listed == {"minutes": 15, "mailboxes": [{
        "integration_id": "email_a", "name": "Email (email_a@example.com)", "enabled": False, "folder": "INBOX",
        "include_bulk": False, "checked_at": None, "error": "", "counts": {"read": 0, "bulk": 0, "proposals": 0}}]}
    path = "/v1/perception/mail/email_a"
    assert client.post(f"{path}/check").json()["detail"]["code"] == "mailbox_disabled"

    missing = client.patch(path, json={"enabled": True, "folder": "Non-c'è"})
    assert missing.status_code == 409 and missing.json()["detail"]["message"] == imap.NO_FOLDER
    assert client.get("/v1/perception/mail").json()["mailboxes"][0]["enabled"] is False

    on = client.patch(path, json={"enabled": True}).json()
    assert on["enabled"] and on["checked_at"]
    moved = client.patch(path, json={"folder": "Lavoro"}).json()
    assert moved["folder"] == "Lavoro" and state()["last_uid"] == 7
    server.folders["Lavoro"][9] = message()
    assert client.post(f"{path}/check").json()["counts"]["read"] == 1

    assert client.patch(path, json={"enabled": False, "folder": "INBOX"}).json()["enabled"] is False
    assert (state()["uidvalidity"], state()["last_uid"]) == (None, 0)
    assert client.patch("/v1/perception/mail/altro", json={"enabled": True}).status_code == 404
    assert client.patch(path, json={"password": "x"}).status_code == 422


def test_reading_now_needs_perception(env, servers, client):
    from app.core import runtime_settings as rs

    box(servers)
    turn_on()
    rs.update("perception", {"fields": {"enabled": False}})
    assert client.post("/v1/perception/mail/email_a/check").json()["detail"]["code"] == "perception_disabled"


def test_nobody_outside_can_send_a_message(env, client):
    body = {"observations": [obs("m1", kind="message")]}
    answer = client.post("/v1/observations", json=body)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "invalid_kind"
    assert rows("SELECT * FROM seen") == []
