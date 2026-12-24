"""La lettura della casella: non segna niente come letto, e di un messaggio a più parti prende il testo."""
from email.message import EmailMessage
from unittest.mock import MagicMock, patch

import pytest

from app.registry.email_tool import EmailRegistry


def _message(html: bool) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["Subject"], msg["Date"] = "a@example.com", "Perché no", "Thu, 24 Dec 2026 10:00:00 +0100"
    msg.set_content("Ciao,\n  ci vediamo domani.")
    if html:
        msg.add_alternative("<p>Ciao</p>", subtype="html")
        msg.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="a.pdf")
    return msg.as_bytes()


@pytest.mark.parametrize("html", [False, True])
def test_unread_mail_is_read_without_marking_it(monkeypatch, html):
    for name, value in (("IMAP_HOST", "imap.example.com"), ("IMAP_USER", "io"), ("IMAP_PASSWORD", "x")):
        monkeypatch.setenv(name, value)
    mail = MagicMock()
    mail.search.return_value = ("OK", [b"7"])
    mail.fetch.return_value = ("OK", [(b"7", _message(html))])
    with patch("app.registry.email_tool.imaplib.IMAP4_SSL", return_value=mail):
        found = EmailRegistry().execute_tool("email_fetch_unread", {"max_emails": 5})
    mail.select.assert_called_once_with("INBOX", readonly=True)
    assert [(e["subject"], e["body_snippet"]) for e in found["emails"]] == [("Perché no", "Ciao, ci vediamo domani.")]
