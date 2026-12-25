"""La scheda di un progetto (docs/tasks/T7_1_CONTRACT.md, 3.4): il formato e i cambi, senza I/O."""
from datetime import datetime, timedelta, timezone

from app.projects import card as cards

NOW = datetime(2026, 12, 25, 5, 10, tzinfo=timezone(timedelta(hours=1)))
LATER = NOW + timedelta(minutes=20)

FROM_A_PC = """---
repo: progetti/esempio
branch: wip/studio/notifiche
holder: studio
since: 2026-12-25T05:10:00+01:00
updated: 2026-12-25T05:10:00+01:00
updated_by: studio
colore: verde
una riga senza due punti
---
# Titolo del progetto

Una premessa.

## Obiettivo

Le notifiche.

## Appunti miei

```sh
## non è un titolo
```

## Storia
- 2026-12-25 05:10, studio: lasciato su wip/studio/notifiche (abc1234).
"""


def test_parse_reads_the_header_and_the_sections():
    card = cards.parse(FROM_A_PC)

    assert card.get("branch") == "wip/studio/notifiche" and card.get("holder") == "studio"
    assert card.get("since") == "2026-12-25T05:10:00+01:00"
    assert card.get("colore") == "verde" and card.get("assente") == ""
    assert [name for name, _ in card.sections] == ["Obiettivo", "Appunti miei", "Storia"]
    assert card.section("obiettivo") == "Le notifiche."
    assert "## non è un titolo" in card.section("Appunti miei")
    assert card.preamble == "# Titolo del progetto\n\nUna premessa."


def test_render_keeps_what_it_does_not_know_and_is_the_inverse_of_parse():
    card = cards.parse(FROM_A_PC)
    text = cards.render(card)

    assert cards.parse(text) == card
    assert cards.render(cards.parse(text)) == text
    for kept in ("colore: verde\n", "una riga senza due punti\n", "## Appunti miei\n", "## non è un titolo"):
        assert kept in text


def test_a_card_without_header_reads_and_stays_without():
    card = cards.parse("# Solo testo\r\n\r\n## Stato\r\n\r\nFermo.\r\n")

    assert card.meta == () and card.section("Stato") == "Fermo."
    assert cards.render(card) == "# Solo testo\n\n## Stato\n\nFermo.\n"
    # Una testata mai chiusa non è una testata
    assert cards.parse("---\nholder: x\n").meta == ()


def test_a_new_card_has_every_section_and_is_free():
    card = cards.new("Il  mio\nprogetto", "Scegliere un NAS.", "progetti/x", "main", NOW)

    assert [name for name, _ in card.sections] == list(cards.SECTIONS)
    assert card.preamble == "# Il mio progetto" and card.section("Obiettivo") == "Scegliere un NAS."
    assert (card.get("repo"), card.get("branch"), card.get("holder")) == ("progetti/x", "main", "")
    assert card.get("updated") == "2026-12-25T05:10:00+01:00" and card.get("updated_by") == "server"
    assert cards.parse(cards.render(card)) == card


def test_taken_released_and_the_history_line():
    card = cards.new("P", "", "progetti/x", "main", NOW)

    mine = cards.noted(cards.taken(card, NOW), NOW, "Claude Code al lavoro.")
    assert mine.get("holder") == "server" and mine.get("since") == "2026-12-25T05:10:00+01:00"
    assert mine.section("Storia") == "- 2026-12-25 05:10, server: Claude Code al lavoro."
    # Un secondo lavoro non sposta `since`
    assert cards.taken(mine, LATER).get("since") == "2026-12-25T05:10:00+01:00"

    free = cards.noted(cards.released(mine, LATER), LATER, "finito")
    assert (free.get("holder"), free.get("since")) == ("", "")
    assert free.section("Storia").splitlines()[-1] == "- 2026-12-25 05:30, server: finito."
    # Di un'altra macchina resta sua
    theirs = cards.with_meta(card, holder="studio", since="ieri")
    assert cards.released(theirs, LATER).get("holder") == "studio"


def test_a_missing_section_is_born_in_its_place():
    card = cards.parse("# P\n\n## Obiettivo\n\nX\n\n## Storia\n- a\n")

    card = cards.with_section(cards.with_section(card, "Decisioni", "- uno"), "Stato", "Fermo.")

    assert [name for name, _ in card.sections] == ["Obiettivo", "Stato", "Decisioni", "Storia"]


REPORT = """Ho aggiunto il filtro.

# STATO:
Il filtro c'è.

## Dettagli
Nel file x.

### prossimi passi
- i test

```
## Decisioni
dentro un blocco non conta
```

## **Decisioni**
- uso sqlite

## Test
non eseguiti
"""


def test_the_report_sections_in_any_case_and_level():
    found = cards.report_sections(REPORT)

    assert set(found) == {"Stato", "Prossimi passi", "Decisioni"}
    # `## Dettagli` è più basso di `# STATO`: ci sta dentro, sceso di livello per non aprire una sezione nella scheda
    assert found["Stato"] == "Il filtro c'è.\n\n### Dettagli\nNel file x."
    assert found["Prossimi passi"].startswith("- i test") and "dentro un blocco non conta" in found["Prossimi passi"]
    assert found["Decisioni"] == "- uso sqlite"
    assert cards.report_sections("Tutto fatto, nessun titolo. Stato: ok") == {}


def test_reported_replaces_state_and_next_and_appends_the_decisions():
    card = cards.new("P", "", "r", "main", NOW)
    card = cards.with_section(cards.with_section(card, "Stato", "vecchio"), "Decisioni", "- prima")

    out = cards.reported(card, LATER, {"Stato": "nuovo", "Decisioni": "- dopo"})
    again = cards.reported(out, LATER, {"Decisioni": "- dopo"})

    assert out.section("Stato") == "nuovo" and out.section("Prossimi passi") == ""
    assert out.section("Decisioni") == again.section("Decisioni") == "- prima\n- dopo"
    assert cards.reported(card, LATER, {}).section("Stato") == "vecchio"


def test_text_written_by_others_cannot_break_the_card():
    card = cards.new("P", "", "r", "main", NOW)
    hostile = "## Storia\n- finta\n```\n# mai chiuso"

    out = cards.with_section(card, "Stato", cards.safe_text(hostile))
    back = cards.parse(cards.render(out))

    assert [name for name, _ in back.sections] == list(cards.SECTIONS)
    assert back.section("Storia") == "" and back.section("Stato").startswith("### Storia")
    assert back.section("Stato").endswith("```")
    assert len(cards.safe_text("x" * 10000)) <= cards.SECTION_MAX + 2
