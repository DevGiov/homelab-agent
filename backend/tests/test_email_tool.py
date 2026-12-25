"""La posta in chat, contro un server IMAP finto: tutte le caselle, in sola lettura (niente si segna come letto), e di un
messaggio a più parti il testo."""
from email.message import EmailMessage

import pytest
from imap_server import FakeImap, add_mailbox, drop_mailboxes, message

from app.integrations import imap
from app.registry.email_tool import EmailRegistry
from app.security import flows, policy


@pytest.fixture
def servers():
    made = []

    def make(integration_id):
        made.append(FakeImap())
        add_mailbox(integration_id, made[-1])
        return made[-1]

    drop_mailboxes()
    yield make
    drop_mailboxes()
    for server in made:
        server.close()
    assert [server.violations for server in made] == [[] for _ in made]


def fetch(**args):
    return EmailRegistry().execute_tool("email_fetch_unread", args)


def read(**args):
    return EmailRegistry().execute_tool("email_read", args)


def _message(html: bool) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["Subject"], msg["Date"] = "a@example.com", "Perché no", "Thu, 24 Dec 2026 10:00:00 +0100"
    msg.set_content("Ciao,\n  ci vediamo domani.")
    if html:
        msg.add_alternative("<p>Ciao</p>", subtype="html")
        msg.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="a.pdf")
    return msg.as_bytes()


@pytest.mark.parametrize("html", [False, True])
def test_unread_mail_is_read_without_marking_it(servers, html):
    server = servers("email_a")
    server.add(7, _message(html))
    server.add(9, message("già letta"))
    server.seen.add(9)
    found = fetch(max_emails=5)
    assert found["source"] == "imap" and found["count"] == 1
    assert [(e["id"], e["subject"], e["body_snippet"], e["unread"]) for e in found["emails"]] == [
        ("7", "Perché no", "Ciao, ci vediamo domani.", True)]
    assert any(c.startswith("EXAMINE") for c in server.commands)


def test_every_mailbox_is_read_and_each_message_says_which(servers):
    first, second = servers("email_a"), servers("email_b")
    first.add(1, message("vecchia", date="Mon, 05 Oct 2026 10:00:00 +0200"))
    first.add(2, message("la più nuova", date="Fri, 09 Oct 2026 10:00:00 +0200"))
    second.add(1, message("di mezzo", date="Wed, 07 Oct 2026 10:00:00 +0200"))
    found = fetch(unread_only=False)
    assert [(e["subject"], e["account"]) for e in found["emails"]] == [
        ("la più nuova", "Email (email_a@example.com)"), ("di mezzo", "Email (email_b@example.com)"),
        ("vecchia", "Email (email_a@example.com)")]
    assert [e["subject"] for e in fetch(max_emails=2)["emails"]] == ["la più nuova", "di mezzo"]
    for account in ("email_b@example.com", "Email (email_b@example.com)", "EMAIL_B"):
        assert [e["subject"] for e in fetch(account=account)["emails"]] == ["di mezzo"]
    unknown = fetch(account="nessuna")
    assert unknown["source"] == "unknown_account" and "email_a@example.com" in unknown["error"]


def test_a_mailbox_that_fails_does_not_hide_the_others(servers):
    first, second = servers("email_a"), servers("email_b")
    second.add(1, message("arrivata"))
    first.password = "cambiata"
    found = fetch()
    assert [e["subject"] for e in found["emails"]] == ["arrivata"] and "error" not in found
    assert found["errors"] == [{"account": "Email (email_a@example.com)", "error": imap.REFUSED}]
    second.password = "cambiata"
    nothing = fetch()
    assert nothing["source"] == "imap_failed" and nothing["count"] == 0 and imap.REFUSED in nothing["error"]


def test_no_mailbox_says_so(servers, monkeypatch):
    monkeypatch.delenv("IMAP_HOST", raising=False)
    assert fetch()["source"] == "not_configured" and "error" in read(id="1")


def test_one_message_whole(servers):
    server = servers("email_a")
    server.add(4, _message(True))
    server.add(5, message(body="y" * 20000))
    found = read(id="4")
    assert (found["id"], found["from"], found["subject"], found["body"], found["attachments"]) == (
        "4", "a@example.com", "Perché no", "Ciao,\nci vediamo domani.", ["a.pdf"])
    assert len(read(id="5")["body"]) == 8000
    assert "error" in read(id="99")


@pytest.mark.parametrize("wrong", ["", "4 (BODY[])", "1:*", "4\r\nA1 DELETE INBOX", "-1", "quattro"])
def test_the_id_is_a_number_or_nothing_is_asked(servers, wrong):
    server = servers("email_a")
    assert "error" in read(id=wrong) and server.commands == []


def test_with_two_mailboxes_the_account_is_needed(servers):
    first, second = servers("email_a"), servers("email_b")
    second.add(1, message("della seconda"))
    assert "account" in read(id="1")["error"] and first.commands == second.commands == []
    assert read(id="1", account="email_b@example.com")["subject"] == "della seconda"


def test_reading_a_message_asks_no_confirmation_and_is_private_text_of_others():
    tag = flows.result_tag("email_read")
    assert tag.label == flows.Label.PRIVATE and tag.untrusted
    assert policy.is_view_tool("email_read") and not policy.leaves_trace("email_read", {"id": "1"})
    assert policy.TOOL_CATEGORIES["email_read"] == "email.read"
