"""Tests for the length-robust vocabulary diversity metrics."""

import random

import pytest

from analyzer.diversity import (
    MATTR_WINDOW_TOKENS,
    VOCABULARY_DIVERSITY_METRIC,
    VOCABULARY_DIVERSITY_VERSION,
    calculate_mattr,
)


def naive_mattr(lemmas, window):
    ratios = [
        len(set(lemmas[start:start + window])) / window
        for start in range(len(lemmas) - window + 1)
    ]
    return round(sum(ratios) / len(ratios) * 100, 2)


def test_short_book_is_unavailable_without_a_score():
    result = calculate_mattr(["word"] * (MATTR_WINDOW_TOKENS - 1))

    assert result == {
        "metric": VOCABULARY_DIVERSITY_METRIC,
        "version": VOCABULARY_DIVERSITY_VERSION,
        "window": MATTR_WINDOW_TOKENS,
        "tokens": MATTR_WINDOW_TOKENS - 1,
        "available": False,
        "reason": "book_shorter_than_window",
    }


def test_empty_book_is_unavailable():
    result = calculate_mattr([])

    assert result["available"] is False
    assert result["tokens"] == 0
    assert result["reason"] == "book_shorter_than_window"


def test_exactly_one_window_scores_like_ordinary_ttr():
    repeated = calculate_mattr(["same"] * MATTR_WINDOW_TOKENS)
    unique = calculate_mattr([f"word-{index}" for index in range(MATTR_WINDOW_TOKENS)])

    assert repeated["windows"] == 1
    assert repeated["mattr"] == pytest.approx(0.2)
    assert unique["windows"] == 1
    assert unique["mattr"] == pytest.approx(100.0)


def test_mattr_averages_all_overlapping_windows():
    result = calculate_mattr(["a", "b", "a", "c"], window=3)

    assert result["windows"] == 2
    assert result["mattr"] == round((2 / 3 + 3 / 3) / 2 * 100, 2)


def test_sliding_counter_matches_naive_window_calculation():
    generator = random.Random(20261206)
    vocabulary = [f"lemma-{index}" for index in range(18)]
    lemmas = [generator.choice(vocabulary) for _ in range(173)]

    assert calculate_mattr(lemmas, window=25)["mattr"] == naive_mattr(lemmas, window=25)


def test_window_count_covers_every_start_position():
    result = calculate_mattr(["token"] * 501)

    assert result["tokens"] == 501
    assert result["windows"] == 2


def test_invalid_window_is_rejected():
    with pytest.raises(ValueError, match="at least one token"):
        calculate_mattr(["word"], window=0)
