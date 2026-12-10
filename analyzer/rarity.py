"""Word-rarity metric based on local wordfreq reference frequencies."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from importlib.metadata import PackageNotFoundError, version

from analyzer.language import normalize_language_code

logger = logging.getLogger(__name__)

# Bump the metric version when token eligibility, unknown handling, the
# threshold, or the mean calculation changes saved values.
WORD_RARITY_METRIC = "wordfreq_rare_share"
WORD_RARITY_VERSION = 1
WORD_RARITY_REFERENCE = "wordfreq"
WORD_RARITY_WORDLIST = "large"
WORD_RARITY_THRESHOLD = 4.0
WORD_RARITY_LANGUAGES = frozenset({"en", "sv", "fi"})

# Every supported language has a large wordfreq list, whose lowest listed
# score is 1.0. wordfreq returns 0.0 for lemmas that are not in the list.
_UNLISTED_ZIPF = 0.0

try:
    WORD_RARITY_REFERENCE_VERSION: str | None = version(WORD_RARITY_REFERENCE)
except PackageNotFoundError:
    WORD_RARITY_REFERENCE_VERSION = None


def _wordfreq_zipf(lemma: str, language_code: str) -> float:
    """Look up one lemma in the pinned local wordfreq reference data."""
    import wordfreq

    return float(
        wordfreq.zipf_frequency(lemma, language_code, wordlist=WORD_RARITY_WORDLIST)
    )


def lemma_zipf_scores(
    lemmas: Iterable[str],
    language: str | None = None,
) -> dict[str, float]:
    """Return Wordfreq Zipf scores for a batch of lemmas.

    Missing scores are omitted from the result, so callers can distinguish an
    annotated lemma from one that predates this reference lookup. The whole
    batch is skipped when the language or the local reference data is
    unavailable.
    """
    language_code = normalize_language_code(language)
    if language_code not in WORD_RARITY_LANGUAGES:
        return {}
    if WORD_RARITY_REFERENCE_VERSION is None:
        return {}

    scores = {}
    try:
        for lemma in dict.fromkeys(str(lemma) for lemma in lemmas if lemma):
            scores[lemma] = _wordfreq_zipf(lemma, language_code)
    except Exception:
        logger.warning(
            "Word rarity reference lookup failed for language %s",
            language_code,
            exc_info=True,
        )
        return {}
    return scores


def release_reference_data() -> None:
    """Drop cached wordfreq language dictionaries to bound web-process memory."""
    try:
        import wordfreq
    except Exception:
        return
    get_frequency_dict = getattr(wordfreq, "get_frequency_dict", None)
    cache_clear = getattr(get_frequency_dict, "cache_clear", None)
    if cache_clear is not None:
        cache_clear()


def calculate_word_rarity(
    lemma_counts: Mapping[str, int],
    language: str | None = None,
    *,
    score_lookup: Callable[[str, str], float] | None = None,
) -> dict:
    """Return the token-weighted rare-word share for one book.

    ``lemma_counts`` maps normalized content-word lemmas to token counts.
    Stopword exclusion belongs to the caller because it needs surface forms.
    Unknown lemmas (no wordfreq score) count as rare and are also reported
    separately. The mean Zipf score covers only lemmas present in the
    reference list.
    """
    language_code = normalize_language_code(language)
    positive_counts = {
        str(lemma): int(count)
        for lemma, count in lemma_counts.items()
        if lemma and int(count) > 0
    }
    eligible_tokens = sum(positive_counts.values())
    result = {
        "metric": WORD_RARITY_METRIC,
        "version": WORD_RARITY_VERSION,
        "reference": WORD_RARITY_REFERENCE,
        "reference_version": WORD_RARITY_REFERENCE_VERSION,
        "wordlist": WORD_RARITY_WORDLIST,
        "threshold": WORD_RARITY_THRESHOLD,
        "language": language_code,
        "tokens": eligible_tokens,
    }

    if language_code not in WORD_RARITY_LANGUAGES:
        return {**result, "available": False, "reason": "unsupported_language"}
    if eligible_tokens == 0:
        return {**result, "available": False, "reason": "no_content_words"}

    lookup = score_lookup or _wordfreq_zipf
    if lookup is _wordfreq_zipf and WORD_RARITY_REFERENCE_VERSION is None:
        return {**result, "available": False, "reason": "reference_unavailable"}

    known_tokens = 0
    unknown_tokens = 0
    rare_tokens = 0
    known_zipf_sum = 0.0
    try:
        for lemma, count in positive_counts.items():
            score = float(lookup(lemma, language_code))
            if score <= _UNLISTED_ZIPF:
                unknown_tokens += count
            else:
                known_tokens += count
                known_zipf_sum += score * count
            if score <= WORD_RARITY_THRESHOLD:
                rare_tokens += count
    except Exception:
        logger.warning(
            "Word rarity reference lookup failed for language %s",
            language_code,
            exc_info=True,
        )
        return {**result, "available": False, "reason": "reference_unavailable"}

    return {
        **result,
        "available": True,
        "known_tokens": known_tokens,
        "unknown_tokens": unknown_tokens,
        "rare_tokens": rare_tokens,
        "rare_share": round(rare_tokens / eligible_tokens * 100, 2),
        "unknown_share": round(unknown_tokens / eligible_tokens * 100, 2),
        "mean_zipf": (
            round(known_zipf_sum / known_tokens, 2) if known_tokens else None
        ),
    }
