"""I risultati che arrivano alla risposta finale: uno enorme non fa sparire quelli che vengono dopo."""
import pytest

from app.agent.agent_loop import _fit
from app.registry.search_security import GUARD_CLOSE


def test_a_huge_first_result_leaves_the_others_whole():
    page, image, note = "h" * 155_000, "Il logo è una V arancione", "n" * 1_000
    fitted = _fit([page, image, note], 40_000)
    assert fitted[1:] == [image, note]
    assert fitted[0].startswith("h" * 38_000) and "of 155000 characters" in fitted[0]
    assert sum(map(len, fitted)) < 40_100


def test_long_results_share_what_the_short_ones_leave():
    a, b, c = _fit(["a" * 9_000, "b" * 9_000, "c" * 100], 6_100)
    assert a.count("a" * 3_000) == 1 and b.startswith("b" * 3_000) and c == "c" * 100
    assert len(a) < 3_100 and len(b) < 3_100


@pytest.mark.parametrize("texts", [[], ["x"], ["x" * 50, "y" * 50]])
def test_what_fits_is_not_touched(texts):
    assert _fit(texts, 100) == texts


def test_an_untrusted_block_stays_closed():
    cut, _ = _fit([f"<<<\n{'w' * 9_000}\n{GUARD_CLOSE}", "fine"], 1_000)
    assert GUARD_CLOSE in cut and cut.index(GUARD_CLOSE) < cut.index("result truncated")
