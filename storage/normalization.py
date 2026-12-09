"""Shared term normalization and hashing without database dependencies."""

import hashlib
import unicodedata


def normalize_term(value: object) -> str:
    return unicodedata.normalize("NFC", str(value)).lower()


def term_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
