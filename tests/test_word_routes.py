"""Route checks for saved lemma search and word profiles."""

import asyncio

import pytest
from fastapi import HTTPException

from web import server


def test_word_search_normalizes_language_and_returns_results(monkeypatch):
    class FakeRepository:
        def search_words(self, query, *, language, limit):
            assert query == "henne"
            assert language == "sv"
            assert limit == 10
            return [{
                "lemma": "hon",
                "language": "sv",
                "parts_of_speech": ["UNKNOWN"],
                "occurrences": 2989,
                "book_count": 4,
                "match": "form",
                "matched_form": "henne",
            }]

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(server.search_saved_words("henne", language="Swedish", limit=10))

    assert result["results"][0]["lemma"] == "hon"
    assert result["results"][0]["matched_form"] == "henne"


def test_word_search_allows_all_languages(monkeypatch):
    class FakeRepository:
        def search_words(self, query, *, language, limit):
            assert language is None
            return []

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())

    assert asyncio.run(
        server.search_saved_words("ab", language=None)
    )["results"] == []


def test_word_profile_returns_saved_statistics(monkeypatch):
    class FakeRepository:
        def get_word_profile(self, language, lemma):
            assert language == "en"
            assert lemma == "Lemon"
            return {"lemma": "lemon", "language": "en", "books": []}

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    monkeypatch.setattr(
        server,
        "_wordfreq_zipf_for_profile",
        lambda language, lemma: {
            "wordfreq_zipf": 3.6,
            "wordfreq_zipf_version": "3.1.1",
        },
    )
    result = asyncio.run(server.get_saved_word_profile(language="English", lemma="Lemon"))

    assert result["lemma"] == "lemon"
    assert result["wordfreq_zipf"] == 3.6
    assert result["wordfreq_zipf_version"] == "3.1.1"


def test_word_profile_marks_unavailable_wordfreq_zipf(monkeypatch):
    class FakeRepository:
        def get_word_profile(self, _language, _lemma):
            return {"lemma": "lemon", "language": "en", "books": []}

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    monkeypatch.setattr(
        server,
        "_wordfreq_zipf_for_profile",
        lambda language, lemma: {
            "wordfreq_zipf": None,
            "wordfreq_zipf_version": None,
        },
    )
    result = asyncio.run(server.get_saved_word_profile(language="en", lemma="lemon"))

    assert result["wordfreq_zipf"] is None
    assert result["wordfreq_zipf_version"] is None


def test_wordfreq_profile_lookup_retains_only_one_language(monkeypatch):
    calls = []

    def fake_scores(lemmas, language):
        calls.append(("lookup", language, lemmas[0]))
        return {lemmas[0]: 4.0}

    def fake_release():
        calls.append(("release",))

    monkeypatch.setattr("analyzer.rarity.lemma_zipf_scores", fake_scores)
    monkeypatch.setattr("analyzer.rarity.release_reference_data", fake_release)
    monkeypatch.setattr(server, "_wordfreq_profile_language", None)

    server._wordfreq_zipf_for_profile("en", "alpha")
    server._wordfreq_zipf_for_profile("en", "beta")
    server._wordfreq_zipf_for_profile("sv", "gamma")

    assert calls == [
        ("release",),
        ("lookup", "en", "alpha"),
        ("lookup", "en", "beta"),
        ("release",),
        ("lookup", "sv", "gamma"),
    ]


def test_dictionary_languages_returns_imported_sources(monkeypatch):
    class FakeRepository:
        def dictionary_languages(self):
            return [{"language": "en", "name": "wordnet", "entry_count": 206918}]

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(server.get_dictionary_languages())

    assert result["languages"] == [
        {"language": "en", "name": "wordnet", "entry_count": 206918}
    ]


def test_word_profile_returns_definitions(monkeypatch):
    class FakeRepository:
        def get_word_profile(self, language, lemma):
            assert language == "sv"
            assert lemma == "hund"
            return {
                "lemma": "hund",
                "language": "sv",
                "definitions": {
                    "available": True,
                    "source": {"label": "Swedish Wiktionary"},
                    "senses": [
                        {"pos": "NOUN", "definition": "ett djur"},
                    ],
                    "truncated": False,
                },
            }

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    result = asyncio.run(
        server.get_saved_word_profile(language="Swedish", lemma="hund")
    )

    assert result["definitions"]["source"]["label"] == "Swedish Wiktionary"
    assert result["definitions"]["senses"][0]["definition"] == "ett djur"


def test_word_profile_returns_404_for_missing_lemma(monkeypatch):
    class FakeRepository:
        def get_word_profile(self, _language, _lemma):
            return None

    monkeypatch.setattr(server, "get_analysis_repository", lambda: FakeRepository())
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(server.get_saved_word_profile(language="en", lemma="absent"))

    assert exc_info.value.status_code == 404
    assert "No saved analysis or dictionary definition" in exc_info.value.detail


@pytest.mark.parametrize("route", ["search", "profile", "dictionary"])
def test_word_routes_hide_storage_errors(monkeypatch, route):
    class BrokenRepository:
        def search_words(self, _query, **_kwargs):
            raise RuntimeError("sensitive database details")

        def get_word_profile(self, _language, _lemma):
            raise RuntimeError("sensitive database details")

        def dictionary_languages(self):
            raise RuntimeError("sensitive database details")

    monkeypatch.setattr(server, "get_analysis_repository", lambda: BrokenRepository())
    with pytest.raises(HTTPException) as exc_info:
        if route == "search":
            asyncio.run(server.search_saved_words("lemon"))
        elif route == "profile":
            asyncio.run(server.get_saved_word_profile(language="en", lemma="lemon"))
        else:
            asyncio.run(server.get_dictionary_languages())

    assert exc_info.value.status_code == 503
    assert "sensitive" not in exc_info.value.detail
