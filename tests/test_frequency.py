"""Tests for analyzer/frequency.py"""
import pytest
from analyzer.frequency import calculate_word_frequencies


class TestCalculateWordFrequencies:
    def test_returns_required_keys(self, fixture_book):
        result = calculate_word_frequencies(fixture_book)
        assert "total_corpus_words" in result
        assert "frequencies" in result
        assert "pos_distribution" in result
        assert "lexical_index" in result
        assert "word_rarity" in result

    def test_frequencies_sorted_by_count(self, fixture_book):
        result = calculate_word_frequencies(fixture_book)
        freqs = result["frequencies"]
        counts = [f["count"] for f in freqs]
        assert counts == sorted(counts, reverse=True), "Frequencies must be sorted descending"

    def test_stopwords_filtered(self, fixture_book):
        from analyzer.nltk_helper import STOPWORDS
        result = calculate_word_frequencies(fixture_book, filter_stopwords=True)
        words_returned = {f["word"] for f in result["frequencies"]}
        # Common stopwords should not appear when filter is on
        for sw in ["the", "is", "a", "and", "of"]:
            assert sw not in words_returned, f"Stopword '{sw}' should be filtered out"

    def test_stopwords_not_filtered(self, fixture_book):
        result = calculate_word_frequencies(fixture_book, filter_stopwords=False)
        words_returned = {f["word"] for f in result["frequencies"]}
        # At least some common stopwords should appear
        common = {"the", "is", "a", "and"}
        assert common & words_returned, "Stopwords should appear when filter is off"

    def test_rank_sequential(self, fixture_book):
        result = calculate_word_frequencies(fixture_book)
        for i, f in enumerate(result["frequencies"]):
            assert f["rank"] == i + 1

    def test_frequency_data_types(self, fixture_book):
        result = calculate_word_frequencies(fixture_book)
        for f in result["frequencies"][:5]:
            assert isinstance(f["word"], str)
            assert isinstance(f["count"], int)
            assert isinstance(f["tfidf"], float)
            assert f["count"] > 0

    def test_pos_filter(self, fixture_book):
        # When filtering to NOUN, no VERB should appear (approximately)
        result = calculate_word_frequencies(fixture_book, filter_stopwords=True, pos_filter="NOUN")
        for f in result["frequencies"]:
            assert f["pos"] == "NOUN", f"Expected NOUN but got {f['pos']} for word '{f['word']}'"

    def test_search_query(self, fixture_book):
        result = calculate_word_frequencies(fixture_book, search_query="man")
        for f in result["frequencies"]:
            assert "man" in f["word"], f"'{f['word']}' does not contain 'man'"

    def test_empty_text(self):
        empty_book = {"clean_text": "", "chapters": [], "verses": []}
        result = calculate_word_frequencies(empty_book)
        assert result["total_corpus_words"] == 0
        assert result["frequencies"] == []
        assert result["lexical_index"] == []
        assert result["vocabulary_diversity"]["available"] is False
        assert result["vocabulary_diversity"]["tokens"] == 0
        assert result["word_rarity"]["available"] is False
        assert result["word_rarity"]["reason"] == "no_content_words"
        assert result["word_rarity"]["tokens"] == 0

    def test_short_book_has_unavailable_vocabulary_diversity(self, fixture_book):
        result = calculate_word_frequencies(fixture_book)

        diversity = result["vocabulary_diversity"]
        assert diversity["available"] is False
        assert diversity["tokens"] == result["total_corpus_words"]
        assert diversity["reason"] == "book_shorter_than_window"

    def test_vocabulary_diversity_counts_lemmas_not_surface_forms(self):
        # All three Swedish surface forms lemmatize to "bok". A surface-form
        # score would see three types per window; a lemma score sees one.
        text = " ".join((["bok", "boken", "böcker"] * 167)[:500])
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": "sv",
            "chapters": [{"text": text}],
        })

        diversity = result["vocabulary_diversity"]
        assert result["total_corpus_words"] == 500
        assert diversity["available"] is True
        assert diversity["tokens"] == 500
        assert diversity["windows"] == 1
        assert diversity["mattr"] == 0.2

    def test_lexical_index_keeps_full_vocabulary_independent_of_ui_filters(self):
        text = "The a cats cats running"
        result = calculate_word_frequencies(
            {"clean_text": text, "language": "en", "chapters": [{"text": text}]},
            filter_stopwords=True,
            min_length=3,
            limit=1,
        )

        form_counts = {
            form["form"]: form["count"]
            for item in result["lexical_index"]
            for form in item["forms"]
        }
        assert form_counts == {"the": 1, "a": 1, "cats": 2, "running": 1}
        assert sum(item["count"] for item in result["lexical_index"]) == 5
        assert all(item["pos"] for item in result["lexical_index"])

    def test_word_rarity_excludes_stopwords_and_uses_lemmas(self):
        text = "the the zipf zipf"
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": "en",
            "chapters": [{"text": text}],
        })

        rarity = result["word_rarity"]
        assert rarity["available"] is True
        assert rarity["tokens"] == 2
        assert rarity["unknown_tokens"] == 0
        assert rarity["rare_share"] == 100.0
        assert rarity["unknown_share"] == 0.0

    def test_word_rarity_is_unavailable_for_unsupported_language(self):
        text = "Buch Buch"
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": "de",
            "chapters": [{"text": text}],
        })

        rarity = result["word_rarity"]
        assert rarity["available"] is False
        assert rarity["reason"] == "unsupported_language"
        assert rarity["language"] == "de"

    def test_top_lemma_frequencies_include_reference_zipf(self):
        text = "zipf zipf"
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": "en",
            "chapters": [{"text": text}],
        })

        item = result["lemma_frequencies"][0]
        assert item["lemma"] == "zipf"
        assert item["zipf"] == 1.49

    def test_top_lemma_frequencies_have_no_zipf_for_unsupported_language(self):
        text = "Buch Buch"
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": "de",
            "chapters": [{"text": text}],
        })

        assert result["lemma_frequencies"][0]["zipf"] is None

    def test_tfidf_positive(self, fixture_book):
        result = calculate_word_frequencies(fixture_book)
        for f in result["frequencies"][:10]:
            assert f["tfidf"] >= 0, f"TF-IDF should be non-negative for '{f['word']}'"

    @pytest.mark.parametrize(
        ("language", "text", "expected_words"),
        [
            ("sv", "Och det är en bok. En bok i skogen.", {"bok", "skogen"}),
            ("fi", "Ja tämä on kirja. Kirja on talossa.", {"kirja", "talossa"}),
        ],
    )
    def test_language_specific_stopwords_are_filtered(self, language, text, expected_words):
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": language,
            "chapters": [{"text": text}],
        })

        assert {item["word"] for item in result["frequencies"]} == expected_words

    @pytest.mark.parametrize(
        ("language", "text", "lemma", "expected_count", "expected_forms"),
        [
            ("sv", "Böcker boken bok", "bok", 3, {"böcker", "boken", "bok"}),
            ("fi", "Talossa talosta taloon talo", "talo", 4, {"talossa", "talosta", "taloon", "talo"}),
        ],
    )
    def test_lemma_frequencies_group_inflected_surface_forms(
        self, language, text, lemma, expected_count, expected_forms
    ):
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": language,
            "chapters": [{"text": text}],
        })

        grouped = next(item for item in result["lemma_frequencies"] if item["lemma"] == lemma)
        assert grouped["count"] == expected_count
        assert {form["word"] for form in grouped["forms"]} == expected_forms
        assert result["lemmatizer"] == {
            "language": language,
            "name": "simplemma",
            "version": "2.0.0",
        }

    def test_english_lemma_frequencies_group_inflected_surface_forms(self):
        text = "horse horses horse"
        result = calculate_word_frequencies({
            "clean_text": text,
            "language": "en",
            "chapters": [{"text": text}],
        })

        grouped = next(item for item in result["lemma_frequencies"] if item["lemma"] == "horse")
        assert grouped["count"] == 3
        assert {form["word"]: form["count"] for form in grouped["forms"]} == {
            "horse": 2,
            "horses": 1,
        }
        assert {item["word"]: item["count"] for item in result["frequencies"]} == {
            "horse": 2,
            "horses": 1,
        }
        assert result["lemmatizer"]["language"] == "en"
