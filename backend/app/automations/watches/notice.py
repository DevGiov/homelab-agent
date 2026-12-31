"""I messaggi degli avvisi: li scrive il codice. Ciò che viene dalla fonte è testo di altri, e si vede che lo è."""
import re
import unicodedata
from typing import Any, List, Mapping, Sequence
from urllib.parse import quote, urlsplit

from app.automations.watches.items import is_price

MAX_SHOWN = 5
TITLE_CHARS = 120
WITHHELD = "Un tuo avviso ha trovato qualcosa di nuovo."
WITHHELD_TROUBLE = "Un tuo avviso ha un problema."
FOOTER = "I testi e i link vengono dalle fonti, non da me."

FIELD_NAMES = {"price": "prezzo", "price_total": "prezzo totale", "price_night": "prezzo a notte", "magnitude": "magnitudo",
               "level": "livello", "rating": "voto", "temperature": "temperatura", "state": "valore"}

_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
_MARKS = str.maketrans({**dict.fromkeys("*~`\\", None), **dict.fromkeys("_|[]<>«»", " ")})
# Un canale trasforma da sé in link «sito.it», «@nome», «/comando», «#tag»: uno spazio invisibile lo impedisce
_AUTOLINK = re.compile(r"(?<=\w)\.(?=[^\W\d])|(?<!\w)[@/#](?=\w)")


def clean(text: Any, limit: int = TITLE_CHARS) -> str:
    """Testo di altri su una riga: senza caratteri di controllo o invisibili, indirizzi, formattazione."""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(text or "")
                   if unicodedata.category(c) not in ("Cf", "Co", "Cs"))
    text = " ".join(_URL.sub("(link)", text).translate(_MARKS).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def plain(text: Any, limit: int = TITLE_CHARS) -> str:
    """`clean`, e un canale non ne ricava da sé link, menzioni o comandi."""
    return _AUTOLINK.sub(lambda m: m.group() + "\u200b", clean(text, limit))


def name(watch: Mapping[str, Any]) -> str:
    return f"«{plain(watch['what'], 160)}»"


def host(url: str) -> str:
    """Il sito di un indirizzo com'è davvero (in punycode se ha lettere di altri alfabeti); vuoto se non si può usare."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.username is not None or len(url) > 600:
            return ""
        name = (parts.hostname or "").encode("idna").decode("ascii")
        return name if re.fullmatch(r"[a-z0-9._-]+", name) else ""
    except (ValueError, UnicodeError):
        return ""


def link(url: str) -> str:
    """Il link di una voce, che ha per nome il suo sito."""
    site = host(url)
    return f"[{site}]({quote(url, safe=':/?#@!$&*+,;=%~')})" if site else ""


def field_name(field: str) -> str:
    """Il campo di un numero, in italiano se è uno di quelli soliti."""
    return FIELD_NAMES.get(field.lower()) or clean(field, 60)


def number(value: Any) -> str:
    return f"{value:g}".replace(".", ",") if isinstance(value, (int, float)) else ""


def money(currency: str) -> str:
    return {"EUR": "€", "USD": "$", "GBP": "£"}.get(currency, currency)


def foreign(watch: Mapping[str, Any], currency: str) -> bool:
    """Il prezzo è in un'altra valuta: il limite non si può confrontare, e lo si dice."""
    return bool(watch.get("op") and currency and is_price(watch["field"]) and currency != watch["currency"])


def line(watch: Mapping[str, Any], item: Mapping[str, Any]) -> str:
    amount, currency = "", item.get("currency") or ""
    if item.get("value") is not None:
        amount = f"{plain(field_name(watch['field']), 30)} {number(item['value'])}{' ' + money(currency) if currency else ''}"
        amount += " (in altra valuta: il limite non è verificato)" if foreign(watch, currency) else ""
    # Senza un indirizzo né una fonte, almeno il servizio che ha risposto
    where = link(item["url"]) or plain(item["source"] or str(watch.get("tool") or "").partition("__")[0], 60)
    return " · ".join(filter(None, (f"«{plain(item['title'])}»", amount, where)))


def found(watch: Mapping[str, Any], items: Sequence[Mapping[str, Any]]) -> str:
    head = f"Avviso {name(watch)}: " + ("una novità." if len(items) == 1 else f"{len(items)} novità.")
    lines: List[str] = [f"- {line(watch, i)}" for i in items[:MAX_SHOWN]]
    more = len(items) - MAX_SHOWN
    if more > 0:
        lines.append(f"- e {'un’altra' if more == 1 else f'altre {more}'} nell'app")
    return "\n".join([head, "", *lines, "", FOOTER])


def halted(watch: Mapping[str, Any], reason: str) -> str:
    return f"Ho fermato l'avviso {name(watch)}: {reason}."


def failing(watch: Mapping[str, Any], times: int) -> str:
    return (f"L'avviso {name(watch)} non riesce a controllare: {times} tentativi di fila senza una risposta valida. Continuo a "
            "provare, e non te lo ripeto finché non riparte.")


def no_model(watch: Mapping[str, Any], hours: int) -> str:
    return (f"L'avviso {name(watch)} ha risultati nuovi che da {hours} ore non riesco a valutare: il modello locale non è "
            "disponibile. Continuo a provare.")


def silent_source(watch: Mapping[str, Any], source: str, days: int) -> str:
    return (f"Nell'avviso {name(watch)} la fonte «{plain(source, 40)}» non risponde da {days} giorni; le altre sì, e continuo con "
            "quelle.")


def expired(watch: Mapping[str, Any]) -> str:
    return f"L'avviso {name(watch)} è scaduto e non controlla più. Puoi rinnovarlo dalla pagina Automazioni, scheda Avvisi."
