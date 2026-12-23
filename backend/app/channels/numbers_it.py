"""Numeri scritti in lettere, in italiano: i modelli vocali piccoli leggono «384 MB» in modo incomprensibile e
«trecentottantaquattro megabyte» bene. Copre ciò che compare in una risposta: interi, decimali, date, orari, indirizzi
IP, versioni, percentuali e unità di misura."""
import re

_UNITS = ("zero uno due tre quattro cinque sei sette otto nove dieci undici dodici tredici quattordici quindici sedici "
          "diciassette diciotto diciannove").split()
_TENS = "_ _ venti trenta quaranta cinquanta sessanta settanta ottanta novanta".split()
_MONTHS = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()
# Unità dopo un numero: singolare e plurale
_MEASURES = {
    "%": ("per cento",) * 2, "KB": ("kilobyte",) * 2, "MB": ("megabyte",) * 2, "GB": ("gigabyte",) * 2, "TB": ("terabyte",) * 2,
    "KiB": ("kibibyte",) * 2, "MiB": ("mebibyte",) * 2, "GiB": ("gibibyte",) * 2, "TiB": ("tebibyte",) * 2,
    "ms": ("millisecondo", "millisecondi"), "s": ("secondo", "secondi"), "sec": ("secondo", "secondi"),
    "min": ("minuto", "minuti"), "h": ("ora", "ore"), "°C": ("grado", "gradi"), "°": ("grado", "gradi"),
    "€": ("euro",) * 2, "$": ("dollaro", "dollari"), "W": ("watt",) * 2, "kW": ("kilowatt",) * 2, "kWh": ("kilowattora",) * 2,
    "V": ("volt",) * 2, "MHz": ("megahertz",) * 2, "GHz": ("gigahertz",) * 2, "Hz": ("hertz",) * 2, "fps": ("fotogrammi al secondo",) * 2,
    "Mbps": ("megabit al secondo",) * 2, "Gbps": ("gigabit al secondo",) * 2, "Mbit/s": ("megabit al secondo",) * 2,
    "Gbit/s": ("gigabit al secondo",) * 2, "MB/s": ("megabyte al secondo",) * 2, "GB/s": ("gigabyte al secondo",) * 2,
    "tok/s": ("token al secondo",) * 2, "t/s": ("token al secondo",) * 2,
    "mm": ("millimetro", "millimetri"), "cm": ("centimetro", "centimetri"), "m": ("metro", "metri"), "km": ("chilometro", "chilometri"),
    "g": ("grammo", "grammi"), "kg": ("chilo", "chili"),
}
_MEASURE = "|".join(re.escape(u) for u in sorted(_MEASURES, key=len, reverse=True))

_DATE = re.compile(r"(?<![\d/.-])(\d{1,2})/(\d{1,2})/(\d{4})(?![\d/])")
_ISO_DATE = re.compile(r"(?<![\d/.-])(\d{4})-(\d{2})-(\d{2})(?!\d)T?")
_TIME = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d(?:\.\d+)?)?(?![\d:])")
_DOTTED = re.compile(r"(?<![\d.])\d+(?:\.\d+){2,}(?![\d.]*\d)")
_THOUSANDS = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:\.\d{3})+(?![\d.]*\d)")
_RANGE = re.compile(r"(?<=\d)\s?[–-]\s?(?=\d)")
_NUMBER = re.compile(rf"(?P<minus>(?<![\w)])[-−])?(?P<whole>\d+)(?:(?P<mark>[.,])(?P<part>\d+))?(?:\s?(?P<unit>{_MEASURE})(?![\w/]))?")


def integer(n: int) -> str:
    """Un intero non negativo in lettere («ventotto», «milleduecento», «due milioni»)."""
    if n < 20:
        return _UNITS[n]
    if n < 100:
        tens, unit = _TENS[n // 10], n % 10
        if unit in (1, 8):
            tens = tens[:-1]
        return tens + ("tré" if unit == 3 else _UNITS[unit] if unit else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        head = ("" if hundreds == 1 else _UNITS[hundreds]) + "cento"
        if 80 <= rest < 90:  # duecentottanta
            head = head[:-1]
        return head + (integer(rest) if rest else "")
    if n < 1_000_000:
        thousands, rest = divmod(n, 1000)
        head = "mille" if thousands == 1 else re.sub("tré$", "tre", integer(thousands)) + "mila"
        return head + (integer(rest) if rest else "")
    for size, one, many in ((10 ** 9, "un miliardo", "miliardi"), (10 ** 6, "un milione", "milioni")):
        if n >= size:
            count, rest = divmod(n, size)
            head = one if count == 1 else f"{integer(count)} {many}"
            return head + (f" {integer(rest)}" if rest else "")
    raise AssertionError("intero non gestito")


def _digits(text: str) -> str:
    """Un codice (zeri davanti, o troppo lungo per essere una quantità) si legge cifra per cifra."""
    if len(text) > 12 or (len(text) > 1 and text[0] == "0"):
        return " ".join(_UNITS[int(d)] for d in text)
    return integer(int(text))


def _date(day: str, month: str, year: str, whole: str) -> str:
    if not (1 <= int(day) <= 31 and 1 <= int(month) <= 12):
        return whole
    return f"{'primo' if int(day) == 1 else integer(int(day))} {_MONTHS[int(month) - 1]} {integer(int(year))}"


def _time(m: "re.Match[str]") -> str:
    hour, minute = int(m.group(1)), int(m.group(2))
    return integer(hour) + (f" e {integer(minute)}" if minute else "")


def _number(m: "re.Match[str]") -> str:
    text, unit = m.string, m.group("unit")
    words = _digits(m.group("whole"))
    if m.group("part"):
        part = m.group("part")
        zeros = len(part) - len(part.lstrip("0")) if part.strip("0") else 0
        words += (" virgola " if m.group("mark") == "," else " punto ") + "zero " * zeros + _digits(part[zeros:] if part.strip("0") else "0")
    single = m.group("whole") == "1" and not m.group("part")
    if unit:
        name = _MEASURES[unit][0 if single else 1]
        if single and unit != "%":
            words = "un'ora" if name == "ora" else f"un {name}"
        else:
            words += f" {name}"
    elif single and (after := re.match(r" ([a-zàèéìòù]{3,})", text[m.end():])):
        words = "una" if after.group(1).endswith("a") else "un"
    # Un numero attaccato a una parola («Qwen3», «x86») diventa una parola a sé
    before = " " if m.start() and text[m.start() - 1].isalpha() else ""
    behind = " " if m.end() < len(text) and text[m.end()].isalpha() else ""
    return f"{before}{'meno ' if m.group('minus') else ''}{words}{behind}"


def spell_numbers(text: str) -> str:
    """Il testo con ogni numero in lettere."""
    text = _DATE.sub(lambda m: _date(m.group(1), m.group(2), m.group(3), m.group(0)), text)
    text = _ISO_DATE.sub(lambda m: _date(m.group(3), m.group(2), m.group(1), m.group(0)) + " ", text)
    text = _TIME.sub(_time, text)
    text = _THOUSANDS.sub(lambda m: m.group(0).replace(".", ""), text)
    text = _DOTTED.sub(lambda m: " punto ".join(_digits(p) for p in m.group(0).split(".")), text)
    text = _RANGE.sub(" a ", text)
    return re.sub(r" +(?=[.,;:!?)]|$| )", "", _NUMBER.sub(_number, text)).strip()
