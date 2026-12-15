"""I blocchi `chart` e `mermaid` della Web UI nei canali: il grafico diventa testo, mai JSON grezzo (W25a)."""
import json

import pytest

from app.channels import render
from app.channels.base import Capabilities


def chart(spec) -> str:
    return "```chart\n" + (spec if isinstance(spec, str) else json.dumps(spec)) + "\n```"


LINE = {"type": "line", "title": "Spesa mensile", "unit": "€", "x_label": "Mese",
        "labels": ["Gen", "Feb"], "series": [{"name": "Cibo", "values": [310, 290.5]}, {"name": "Casa", "values": [800, 800]}]}


def caps(fmt: str, limit: int = 4000) -> Capabilities:
    return Capabilities(max_message_length=limit, text_format=fmt)


def test_a_chart_becomes_a_title_and_a_markdown_table():
    text = render.rich_blocks_to_text("Ecco:\n\n" + chart(LINE) + "\n\nFine")
    assert "```chart" not in text and '"series"' not in text
    lines = [line for line in text.splitlines() if line]
    assert lines == ["Ecco:", "**Spesa mensile**", "| Mese | Cibo | Casa |", "| --- | --- | --- |",
                     "| Gen | 310 € | 800 € |", "| Feb | 290.5 € | 800 € |", "Fine"]


def test_a_chart_becomes_a_list_for_plain_text_channels():
    text = render.rich_blocks_to_text(chart(LINE), tabular=False)
    assert "|" not in text
    assert "- Gen: Cibo 310 €, Casa 800 €" in text and "- Feb: Cibo 290.5 €, Casa 800 €" in text


def test_pie_and_scatter_have_their_own_columns():
    pie = {"type": "pie", "title": "Quote", "unit": "%", "labels": ["A", "B"], "series": [{"name": "q", "values": [1, 3]}]}
    assert "| A | 1% | 25% |" in render.rich_blocks_to_text(chart(pie))
    scatter = {"type": "scatter", "x_label": "Altezza", "y_label": "Peso", "unit": "kg", "series": [{"name": "M", "values": [[170, 70], [180, 80]]}]}
    text = render.rich_blocks_to_text(chart(scatter))
    assert "| Serie | Altezza | Peso |" in text and "| M | 180 | 80 kg |" in text


def test_a_long_chart_is_cut_and_says_so():
    labels = [str(i) for i in range(50)]
    text = render.rich_blocks_to_text(chart({"type": "bar", "labels": labels, "series": [{"name": "s", "values": list(range(50))}]}))
    assert len([line for line in text.splitlines() if line.startswith("| ")]) == 2 + 30  # intestazione, separatore, 30 righe
    assert "(altre 20 righe nell'app)" in text


@pytest.mark.parametrize("body", [
    "{rotto",
    "[1, 2]",
    '{"type": "line"}',
    '{"type": "radar", "labels": ["a"], "series": [{"values": [1]}]}',
    '{"type": "line", "labels": ["a", "b"], "series": [{"values": [1]}]}',
    '{"type": "line", "labels": ["a"], "series": [{"values": ["x"]}]}',
    '{"type": "line", "labels": ["a"], "series": [{"values": [1e999]}]}',
    '{"type": "scatter", "series": [{"values": [[1]]}]}',
    '{"type": "line", "labels": ["a"], "series": ["x"]}',
    "",
])
def test_an_unreadable_chart_becomes_a_short_note_never_raw_json(body):
    text = render.rich_blocks_to_text("Prima\n\n" + chart(body) + "\n\nDopo")
    assert render.CHART_NOTE in text
    assert "```" not in text and "{" not in text
    assert text.startswith("Prima") and text.endswith("Dopo")


def test_an_unclosed_chart_block_is_handled():
    text = render.rich_blocks_to_text('Testo\n\n```chart\n{"type": "line",')
    assert render.CHART_NOTE in text and "type" not in text


def test_a_mermaid_block_stays_code_with_a_note_on_where_to_see_it():
    block = "```mermaid\nflowchart TD\n  A --> B\n```"
    text = render.rich_blocks_to_text("Piano:\n\n" + block)
    assert text == f"Piano:\n\n{render.MERMAID_NOTE}\n{block}"


def test_other_code_blocks_and_texts_are_untouched():
    text = "Testo\n\n```python\nprint('chart')\n```\n\n```json\n{\"type\": \"line\"}\n```\n\n```charts\nx\n```"
    assert render.rich_blocks_to_text(text) == text


def test_a_chart_inside_another_fence_is_not_converted():
    text = "````markdown\n```chart\n{}\n```\n````"
    assert render.rich_blocks_to_text(text) == text


@pytest.mark.parametrize("fmt", ["html", "markdown", "plain"])
def test_render_chunks_never_delivers_the_chart_json(fmt):
    chunks = render.render_chunks("Ecco:\n\n" + chart(LINE) + "\n\n```mermaid\nflowchart TD\n  A --> B\n```", caps(fmt))
    joined = "\n".join(chunks)
    assert '"series"' not in joined and "language-chart" not in joined and "```chart" not in joined
    assert "Spesa mensile" in joined and "310" in joined
    assert "flowchart TD" in joined and "si vede nell" in joined


def test_render_chunks_html_puts_the_table_in_a_pre_block():
    html_text = render.render_chunks(chart(LINE), caps("html"))[0]
    assert html_text.startswith("<b>Spesa mensile</b>") and "<pre>" in html_text and "Gen  | 310 €" in html_text


def test_render_chunks_plain_has_no_markdown_signs():
    text = render.render_chunks(chart(LINE), caps("plain"))[0]
    assert "**" not in text and "|" not in text and text.startswith("Spesa mensile")
