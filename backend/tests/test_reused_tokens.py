"""Token del prompt riusati dalla cache, da `timings` o da `usage`: alcune build di llama.cpp non mandano `cache_n`."""
from app.llm.providers import _reused_tokens


def test_cache_n_wins_when_present():
    assert _reused_tokens({"prompt_n": 10, "cache_n": 5000}, {"prompt_tokens": 5010}) == 5000


def test_without_cache_n_the_usage_detail_is_used():
    assert _reused_tokens({"prompt_n": 5}, {"prompt_tokens": 5394, "prompt_tokens_details": {"cached_tokens": 5389}}) == 5389


def test_without_any_detail_the_difference_between_prompt_and_processed():
    assert _reused_tokens({"prompt_n": 1067}, {"prompt_tokens": 4090}) == 3023


def test_nothing_known_means_nothing_reused():
    assert _reused_tokens({"prompt_n": 3023}, None) == 0
    assert _reused_tokens(None, None) == 0
    assert _reused_tokens({"prompt_n": 3023}, {"prompt_tokens": 3023}) == 0
