"""Tests for the word-rarity metric."""

import pytest

from analyzer.rarity import (
    WORD_RARITY_LANGUAGES,
    WORD_RARITY_METRIC,
    WORD_RARITY_THRESHOLD,
    calculate_word_rarity,
    lemma_zipf_scores,
    release_reference_data,
)


def test_rare_share_counts_threshold_boundary_and_unknown_lemmas():
    result = calculate_word_rarity(
        {"common": 10, "edge": 5, "rare": 5, "unlisted": 5},
        "en",
        score_lookup=lambda lemma, language: {
            "common": 5.0,
            "edge": WORD_RARITY_THRESHOLD,
            "rare": 2.0,
            "unlisted": 0.0,
        }[lemma],
    )

    assert result["metric"] == WORD_RARITY_METRIC
    assert result["available"] is True
    assert result["tokens"] == 25
    assert result["known_tokens"] == 20
    assert result["unknown_tokens"] == 5
    assert result["rare_tokens"] == 15
    assert result["rare_share"] == 60.0
    assert result["unknown_share"] == 20.0
    assert result["mean_zipf"] == 4.0


def test_all_unknown_lemmas_are_rare_but_have_no_mean_zipf():
    result = calculate_word_rarity(
        {"invented": 3, "zzzz": 2},
        "sv",
        score_lookup=lambda lemma, language: 0.0,
    )

    assert result["available"] is True
    assert result["tokens"] == 5
    assert result["known_tokens"] == 0
    assert result["unknown_tokens"] == 5
    assert result["rare_share"] == 100.0
    assert result["unknown_share"] == 100.0
    assert result["mean_zipf"] is None


def test_unsupported_language_is_not_scored():
    result = calculate_word_rarity({"buch": 4}, "de")

    assert result["available"] is False
    assert result["reason"] == "unsupported_language"
    assert result["language"] == "de"
    assert result["tokens"] == 4
    assert "rare_share" not in result


def test_no_content_words_is_unavailable():
    result = calculate_word_rarity({}, "en")

    assert result["available"] is False
    assert result["reason"] == "no_content_words"
    assert result["tokens"] == 0


def test_reference_lookup_failure_is_reported_without_failing_analysis():
    def failing_lookup(lemma, language):
        raise LookupError("missing reference data")

    result = calculate_word_rarity({"word": 1}, "en", score_lookup=failing_lookup)

    assert result["available"] is False
    assert result["reason"] == "reference_unavailable"


def test_real_reference_data_scores_known_and_unknown_english_lemmas():
    result = calculate_word_rarity({"the": 1, "zipf": 1, "xyzzyqq": 1}, "en")

    assert result["available"] is True
    assert result["reference"] == "wordfreq"
    assert result["reference_version"]
    assert result["wordlist"] == "large"
    assert result["tokens"] == 3
    assert result["known_tokens"] == 2
    assert result["unknown_tokens"] == 1
    assert result["rare_tokens"] == 2
    assert result["rare_share"] == pytest.approx(66.67)
    assert result["unknown_share"] == pytest.approx(33.33)
    assert result["mean_zipf"] == pytest.approx(4.61)


def test_reference_data_has_large_lists_for_every_supported_language():
    import wordfreq

    assert WORD_RARITY_LANGUAGES <= set(wordfreq.available_languages("large"))


def test_lemma_zipf_scores_include_known_and_unlisted_lemmas():
    scores = lemma_zipf_scores(["the", "zipf", "xyzzyqq"], "en")

    assert scores == {"the": 7.73, "zipf": 1.49, "xyzzyqq": 0.0}


def test_lemma_zipf_scores_skip_unsupported_languages():
    assert lemma_zipf_scores(["buch"], "de") == {}


def test_release_reference_data_drops_cached_language_dictionaries():
    import wordfreq

    release_reference_data()
    lemma_zipf_scores(["wordfreq-cache-probe"], "en")
    assert wordfreq.get_frequency_dict.cache_info().currsize >= 1

    release_reference_data()
    assert wordfreq.get_frequency_dict.cache_info().currsize == 0
