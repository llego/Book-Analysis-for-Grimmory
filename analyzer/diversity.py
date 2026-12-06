"""Length-robust vocabulary diversity metrics."""

from collections import Counter
from collections.abc import Sequence

# Moving-average type-token ratio (MATTR) settings. Bump the version when a
# change to token selection, window handling, or scoring changes saved values.
MATTR_WINDOW_TOKENS = 500
VOCABULARY_DIVERSITY_VERSION = 1
VOCABULARY_DIVERSITY_METRIC = "lemma_mattr"
_SHORT_BOOK_REASON = "book_shorter_than_window"


def calculate_mattr(
    lemmas: Sequence[str],
    window: int = MATTR_WINDOW_TOKENS,
) -> dict:
    """Calculate lemma MATTR as a percentage over a sliding token window.

    Every fully contained window of ``window`` lemma tokens contributes one
    type-token ratio, and adjacent windows overlap by all but one token. Books
    shorter than the window are marked unavailable instead of being scored with
    a different method, so saved values remain comparable.
    """
    if window < 1:
        raise ValueError("MATTR window must be at least one token.")

    token_count = len(lemmas)
    result = {
        "metric": VOCABULARY_DIVERSITY_METRIC,
        "version": VOCABULARY_DIVERSITY_VERSION,
        "window": window,
        "tokens": token_count,
    }
    if token_count < window:
        return {
            **result,
            "available": False,
            "reason": _SHORT_BOOK_REASON,
        }

    counts = Counter(lemmas[:window])
    unique = len(counts)
    unique_sum = unique
    for start in range(1, token_count - window + 1):
        outgoing = lemmas[start - 1]
        counts[outgoing] -= 1
        if counts[outgoing] == 0:
            del counts[outgoing]
            unique -= 1

        incoming = lemmas[start + window - 1]
        if incoming not in counts:
            unique += 1
        counts[incoming] += 1
        unique_sum += unique

    window_count = token_count - window + 1
    return {
        **result,
        "available": True,
        "mattr": round(unique_sum / window_count / window * 100, 2),
        "windows": window_count,
    }
