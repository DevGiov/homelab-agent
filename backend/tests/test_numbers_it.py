"""Numeri in lettere per la lettura ad alta voce."""
import pytest

from app.channels.numbers_it import integer, spell_numbers
from app.channels.speech import speech_pieces


@pytest.mark.parametrize("n, words", [
    (0, "zero"), (3, "tre"), (18, "diciotto"), (21, "ventuno"), (23, "ventitré"), (28, "ventotto"), (40, "quaranta"),
    (100, "cento"), (101, "centouno"), (108, "centootto"), (180, "centottanta"), (384, "trecentottantaquattro"), (512, "cinquecentododici"),
    (1000, "mille"), (1536, "millecinquecentotrentasei"), (2026, "duemilaventisei"), (23000, "ventitremila"),
    (1_000_000, "un milione"), (2_500_000, "due milioni cinquecentomila"), (1_000_000_001, "un miliardo uno"),
])
def test_integers(n, words):
    assert integer(n) == words


@pytest.mark.parametrize("text, spoken", [
    ("Usa 384 MB su 512.", "Usa trecentottantaquattro megabyte su cinquecentododici."),
    ("Al 93,5%, poi 0,05.", "Al novantatré virgola cinque per cento, poi zero virgola zero cinque."),
    ("Usa 1.536 MB e 1 GB.", "Usa millecinquecentotrentasei megabyte e un gigabyte."),
    ("Alle 05:12, dalle 07:00.", "Alle cinque e dodici, dalle sette."),
    ("Il 23/12/2026 e il 2026-10-01.", "Il ventitré dicembre duemilaventisei e il primo ottobre duemilaventisei."),
    ("Su 10.0.1.25 con la 3.12.", "Su dieci punto zero punto uno punto venticinque con la tre punto dodici."),
    ("1 container, 1 scheda, 2-3 minuti", "un container, una scheda, due a tre minuti"),
    ("In 5 s o 1 h, a -4 °C.", "In cinque secondi o un'ora, a meno quattro gradi."),
    ("Qwen3 su x86, CT140", "Qwen tre su x ottantasei, CT centoquaranta"),
    ("Il codice 0042", "Il codice zero zero quattro due"),
    ("31/02 e 99/99/2026", "trentuno/zero due e novantanove/novantanove/duemilaventisei"),
    ("Nessun numero.", "Nessun numero."),
])
def test_numbers_in_a_sentence(text, spoken):
    assert spell_numbers(text) == spoken


def test_digits_stay_when_the_voice_is_not_italian():
    assert speech_pieces("Usa 384 MB.") == ["Usa 384 MB."]
    assert speech_pieces("Usa 384 MB.", "it") == ["Usa trecentottantaquattro megabyte."]
