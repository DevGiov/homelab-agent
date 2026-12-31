import re

import pytest

from app.automations.watches.notice import FOOTER, MAX_SHOWN, clean, found, host, link, plain
from app.channels.render import to_telegram_html


@pytest.mark.parametrize("raw,expected", [
    ("a\x00b\x07c", "a b c"),
    ("abc\u202edef", "abcdef"),
    ("ab\u200bcd", "abcd"),
    ("riga1\nriga2\u2028riga3", "riga1 riga2 riga3"),
    ("*grassetto* _corsivo_ ~barrato~ `cod` [a] <b|> \\x", "grassetto corsivo barrato cod a b x"),
    ("vedi https://evil.example/a ora", "vedi (link) ora"),
    ("vai su www.evil.example oggi", "vai su (link) oggi"),
])
def test_clean(raw, expected):
    assert clean(raw) == expected


def test_clean_truncation():
    out = clean("a b c d e f g h i j", limit=10)
    assert len(out) <= 10
    assert out.endswith("…")


@pytest.mark.parametrize("raw,expected", [
    ("sito.it", "sito.\u200bit"),
    ("@nome", "@\u200bnome"),
    ("/comando", "/\u200bcomando"),
    ("#tag", "#\u200btag"),
    ("3.5", "3.5"),
])
def test_plain_breaks_autolinks(raw, expected):
    assert plain(raw) == expected


@pytest.mark.parametrize("url,expected_host", [
    ("https://example.org/a", "example.org"),
    ("http://example.org/a", "example.org"),
    ("https://user:pass@example.org/a", ""),
    ("https://user@example.org/a", ""),
    ("javascript:alert(1)", ""),
    ("ftp://example.org/a", ""),
    ("https://example.org*evil/a", ""),
    ("https://evil.example\\.example.org/", ""),
    ("https://пример.рф/test", "xn--e1afmkfd.xn--p1ai"),
])
def test_host(url, expected_host):
    assert host(url) == expected_host


def test_link_encodes_spaces_and_parens():
    assert link("javascript:alert(1)") == ""
    out = link("https://example.org/a (b)")
    assert out == "[example.org](https://example.org/a%20%28b%29)"
    assert out.count("](") == 1


def _item(n=1, title="Oggetto", url="https://example.org/1", value=None, source="fonte"):
    return {"title": title, "url": url, "value": value, "source": source}


def test_found_counts_value_and_footer():
    watch = {"what": "ThinkPad", "field": "price", "op": "below", "currency": "EUR", "tool": "scout__shop_search"}
    one = found(watch, [_item(value=199.5)])
    assert "una novità." in one
    assert "prezzo 199,5" in one
    assert FOOTER in one

    six = found(watch, [_item(i, url=f"https://example.org/{i}") for i in range(MAX_SHOWN + 1)])
    assert "un’altra nell'app" in six
    assert FOOTER in six

    seven = found(watch, [_item(i, url=f"https://example.org/{i}") for i in range(MAX_SHOWN + 2)])
    assert "altre 2 nell'app" in seven
    assert FOOTER in seven


def test_found_hostile_title_and_watch_name_to_telegram_html():
    watch = {"what": "Controllo sito.it @io", "field": "", "op": "", "currency": "EUR", "tool": "scout__shop_search"}
    item = _item(title="[clicca](https://evil.example) @tutti", url="https://good.example/item")
    msg = found(watch, [item])
    assert "sito.\u200bit" in msg
    assert "@\u200bio" in msg
    assert "@\u200btutti" in msg
    assert "evil.example" not in msg
    assert "](https://evil.example)" not in msg

    rendered = to_telegram_html(msg)
    hrefs = re.findall(r'<a href="([^"]+)">', rendered)
    assert hrefs == ["https://good.example/item"]
