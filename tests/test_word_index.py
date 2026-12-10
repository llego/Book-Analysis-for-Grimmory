"""Read-only lemma search and per-word profile checks."""

import pytest
from sqlalchemy import select

from storage.models import (
    DictionaryEntry,
    DictionarySource,
    DistinctiveBaseline,
    DistinctiveBaselineWord,
    Word,
)
from storage.normalization import normalize_term, term_hash
from storage.word_index import _library_zipf_score
from tests.test_storage import make_repository


def save_book(
    repository,
    book_id,
    entries,
    *,
    total_words=None,
    language="en",
    lemmatizer_name="wordnet",
    lemmatizer_version="3.0",
):
    lexical_index = []
    for lemma, pos, forms in entries:
        count = sum(forms.values())
        lexical_index.append({
            "lemma": lemma,
            "pos": pos,
            "count": count,
            "document_frequency": 1,
            "forms": [{"form": form, "count": value} for form, value in forms.items()],
        })
    if total_words is None:
        total_words = sum(item["count"] for item in lexical_index)
    remainder = total_words - sum(item["count"] for item in lexical_index)
    if remainder < 0:
        raise ValueError("Fixture counts exceed total words")
    if remainder:
        filler = f"filler-{book_id}"
        lexical_index.append({
            "lemma": filler,
            "pos": "NOUN",
            "count": remainder,
            "document_frequency": 1,
            "forms": [{"form": filler, "count": remainder}],
        })
    return repository.persist_analysis(
        book={
            "id": book_id,
            "title": f"Fixture {book_id}",
            "author": "Fixture Author",
            "language": language,
        },
        source_sha256=f"{int(book_id):064x}",
        analysis_payload={
            "statistics": {"total_words": total_words},
            "lemmatizer": {"name": lemmatizer_name, "version": lemmatizer_version},
            "lemma_frequencies": [
                {"lemma": lemma} for lemma, _pos, _forms in entries
            ],
        },
        lexical_index=lexical_index,
    )


def add_dictionary_entry(
    sessions,
    language,
    lemma,
    *,
    pos="NOUN",
    name="wordnet",
    version="3.0",
):
    normalized = normalize_term(lemma)
    with sessions.begin() as session:
        source = session.scalar(
            select(DictionarySource).where(
                DictionarySource.language_code == language
            )
        )
        if source is None:
            source = DictionarySource(
                language_code=language,
                name=name,
                version=version,
                license="test",
                entry_count=1,
            )
            session.add(source)
            session.flush()
        session.add(DictionaryEntry(
            source_id=source.id,
            language_code=language,
            lemma=normalized,
            lemma_hash=term_hash(normalized),
            pos=pos,
            sense_rank=0,
            definition=f"definition of {normalized}",
            examples=[],
            synonyms=[],
        ))


def seed_peer_books(repository, lemma="lemon"):
    save_book(repository, 1, [(lemma, "NOUN", {lemma: 50})], total_words=1000)
    for book_id in (2, 3, 4):
        save_book(repository, book_id, [(lemma, "NOUN", {lemma: 5})], total_words=1000)


def test_search_matches_lemmas_and_forms_with_language_and_counts(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_book(repository, 1, [
        ("café", "NOUN", {"café": 4, "cafés": 3}),
        ("café", "VERB", {"café": 2}),
        ("cafeteria", "NOUN", {"cafeteria": 1}),
    ])
    save_book(repository, 2, [("café", "NOUN", {"café": 10})])
    save_book(repository, 3, [("cafe", "NOUN", {"cafe": 7})])
    save_book(repository, 4, [("lemon", "NOUN", {"lemon": 8})])
    save_book(repository, 5, [("lemon", "NOUN", {"lemon": 8})], language="fi")

    exact = repository.search_words("café")
    assert exact[0]["lemma"] == "café"
    assert exact[0]["language"] == "en"
    assert exact[0]["occurrences"] == 19
    assert exact[0]["book_count"] == 2
    assert exact[0]["parts_of_speech"] == ["NOUN", "VERB"]
    assert exact[0]["match"] == "lemma"

    form = repository.search_words("cafés")
    assert form[0]["lemma"] == "café"
    assert form[0]["match"] == "form"
    assert form[0]["matched_form"] == "cafés"
    assert form[0]["occurrences"] == 19

    prefix = repository.search_words("cafe")
    assert {item["lemma"] for item in prefix} == {"cafe", "cafeteria"}
    assert all(item["language"] == "en" for item in prefix)

    filtered = repository.search_words("lemon", language="en")
    assert filtered == [{
        "lemma": "lemon", "language": "en", "lemma_hash": term_hash("lemon"),
        "parts_of_speech": ["NOUN"], "occurrences": 8, "book_count": 1,
        "match": "lemma", "matched_form": None, "in_library": True,
        "definition_only": False,
    }]
    assert repository.search_words("lemon", language="fi")[0]["language"] == "fi"
    assert {item["language"] for item in repository.search_words("lemon")} == {"en", "fi"}


def test_search_prioritizes_exact_forms_over_substring_lemmas(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_book(repository, 1, [
        ("lyhennetty", "UNKNOWN", {"lyhennetty": 1}),
        ("hon", "UNKNOWN", {"hon": 5, "henne": 4}),
    ], language="sv")

    results = repository.search_words("henne", language="sv")

    assert results[0]["lemma"] == "hon"
    assert results[0]["match"] == "form"
    assert results[0]["matched_form"] == "henne"
    assert results[1]["lemma"] == "lyhennetty"
    assert results[1]["match"] == "lemma"


def test_search_aggregates_rows_that_share_a_lemma_hash(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [
        ("lemon", "NOUN", {"lemon": 5}),
        ("lemon", "VERB", {"lemon": 7}),
    ])
    with sessions.begin() as session:
        verb = session.scalar(select(Word).where(Word.pos == "VERB"))
        verb.lemma = "Lemon"

    results = repository.search_words("lemon")

    assert len(results) == 1
    assert results[0]["occurrences"] == 12
    assert results[0]["book_count"] == 1


def test_search_parts_of_speech_come_from_latest_runs(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [("lemon", "NOUN", {"lemon": 5})])
    with sessions.begin() as session:
        noun = session.scalar(select(Word).where(Word.pos == "NOUN"))
        session.add(Word(
            language_code="en",
            lemma="lemon",
            lemma_hash=noun.lemma_hash,
            pos="ADJ",
        ))

    results = repository.search_words("lemon")

    assert results[0]["parts_of_speech"] == ["NOUN"]


def test_search_escapes_wildcards_and_requires_two_characters(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_book(repository, 1, [("100%", "NOUN", {"100%": 5})])

    assert repository.search_words("0%")[0]["lemma"] == "100%"
    assert repository.search_words("1%0") == []
    assert repository.search_words("1_0") == []
    assert repository.search_words("%%") == []
    assert repository.search_words("zz%") == []
    assert repository.search_words("a") == []
    with pytest.raises(ValueError):
        repository.search_words("ab", limit=0)


def test_library_zipf_score_uses_the_per_billion_scale():
    assert _library_zipf_score(10) == 4.0
    assert _library_zipf_score(15_000) == 7.18
    assert _library_zipf_score(0) is None


def test_word_profile_aggregates_pos_forms_and_zipf_rank(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_book(repository, 1, [
        ("café", "NOUN", {"café": 4, "cafés": 3}),
        ("café", "VERB", {"café": 2}),
        ("storm", "NOUN", {"storm": 6}),
    ], total_words=100)
    save_book(repository, 2, [("café", "NOUN", {"café": 10})], total_words=200)
    save_book(repository, 3, [("café", "NOUN", {"cafés": 10})], total_words=1000)
    save_book(repository, 4, [("other", "NOUN", {"other": 10})], language="fi")

    profile = repository.get_word_profile("en", "Café")

    assert profile["lemma"] == "café"
    assert profile["language"] == "en"
    assert profile["summary"]["book_count"] == 3
    assert profile["summary"]["language_books"] == 3
    assert profile["summary"]["coverage_percentage"] == 100.0
    assert profile["summary"]["total_occurrences"] == 29
    assert profile["summary"]["content_occurrences"] == 29
    assert profile["summary"]["library_total_tokens"] == 1300
    assert profile["summary"]["library_rank"] == 4
    assert profile["summary"]["unique_lemmas"] == 5
    assert profile["summary"]["frequency_per_million"] == pytest.approx(22307.6923)
    assert profile["summary"]["library_zipf_score"] == 7.35
    assert profile["summary"]["content_frequency_per_million"] == pytest.approx(22307.6923)
    assert profile["summary"]["median_book_frequency_per_million"] == pytest.approx(50000.0)
    assert profile["parts_of_speech"] == [
        {"pos": "NOUN", "occurrences": 27},
        {"pos": "VERB", "occurrences": 2},
    ]
    assert profile["forms"][0] == {
        "form": "café", "count": 16, "book_count": 2, "eligible": True,
    }
    assert {form["form"] for form in profile["forms"]} == {"café", "cafés"}
    first_book = next(item for item in profile["books"] if item["book_id"] == "1")
    assert first_book["occurrences"] == 9
    assert first_book["frequency_per_million"] == pytest.approx(90000.0)
    assert first_book["forms"][0] == {"form": "café", "count": 6, "eligible": True}


def test_word_profile_distinctiveness_matches_book_view(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    seed_peer_books(repository)

    profile = repository.get_word_profile("en", "lemon")
    comparison = repository.get_distinctive_lemma_stats(1)

    assert profile["distinctiveness"]["status"] == "available"
    assert profile["distinctiveness"]["comparable_books"] == 4
    assert profile["distinctiveness"]["distinctive_books"] == 1
    assert profile["distinctiveness"]["max_lift"] == 9.82
    assert profile["distinctiveness"]["max_lift_book"] == "Fixture 1"

    book = next(item for item in profile["books"] if item["book_id"] == "1")
    assert book["comparison_status"] == "available"
    assert book["peer_books"] == 3
    assert book["distinctive"] == comparison["lemmas"]["lemon"]["distinctive"]
    assert (
        book["peer_books_containing"]
        == comparison["lemmas"]["lemon"]["peer_books_containing"]
    )
    assert book["lift"] == comparison["lemmas"]["lemon"]["lift"]
    assert book["frequency_per_million"] == pytest.approx(50000.0)
    assert book["peer_frequency_per_million"] == pytest.approx(
        comparison["lemmas"]["lemon"]["peer_rate_per_10000"] * 100
    )

    other = next(item for item in profile["books"] if item["book_id"] == "2")
    assert other["distinctive"] is False
    assert other["lift"] == 0.25


def test_word_profile_reports_filtered_and_unprepared_distinctiveness(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    for book_id in (1, 2, 3, 4):
        save_book(repository, book_id, [("the", "NOUN", {"the": 10})], total_words=100)

    filtered = repository.get_word_profile("en", "the")
    assert filtered["summary"]["total_occurrences"] == 40
    assert filtered["summary"]["content_occurrences"] == 0
    assert filtered["distinctiveness"]["status"] == "filtered"
    assert filtered["books"][0]["comparison_status"] == "filtered"

    save_book(
        repository, 5, [("wide", "NOUN", {"wide": 10})], total_words=100,
        lemmatizer_version="different",
    )
    save_book(
        repository, 6, [("wide", "NOUN", {"wide": 10})], total_words=100,
        lemmatizer_version="different",
    )
    unprepared = repository.get_word_profile("en", "wide")
    assert unprepared["summary"]["book_count"] == 2
    assert unprepared["distinctiveness"]["status"] == "insufficient_peers"
    assert unprepared["books"][0]["comparison_status"] == "insufficient_peers"


def test_word_profile_uses_latest_run_and_returns_missing(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    seed_peer_books(repository)
    save_book(repository, 1, [("lemon", "NOUN", {"lemon": 10})], total_words=1000)

    profile = repository.get_word_profile("en", "lemon")
    assert next(item for item in profile["books"] if item["book_id"] == "1")["occurrences"] == 10
    assert profile["summary"]["total_occurrences"] == 25

    assert repository.get_word_profile("en", "absent") is None
    assert repository.get_word_profile("fi", "lemon") is None


def test_word_profile_rank_cache_invalidates_after_new_analysis(tmp_path):
    repository, _sessions = make_repository(tmp_path)
    save_book(
        repository,
        1,
        [("alpha", "NOUN", {"alpha": 10}), ("beta", "NOUN", {"beta": 5})],
    )
    assert repository.get_word_profile("en", "alpha")["summary"]["library_rank"] == 1

    save_book(
        repository,
        1,
        [("alpha", "NOUN", {"alpha": 1}), ("beta", "NOUN", {"beta": 5})],
    )
    alpha = repository.get_word_profile("en", "alpha")
    assert alpha["summary"]["library_rank"] == 2
    assert alpha["summary"]["frequency_per_million"] == pytest.approx(166666.6667)
    assert repository.get_word_profile("en", "beta")["summary"]["library_rank"] == 1


def test_word_profile_handles_no_distinctive_baseline(tmp_path):
    repository, sessions = make_repository(tmp_path)
    seed_peer_books(repository)
    with sessions.begin() as session:
        session.query(DistinctiveBaselineWord).delete()
        session.query(DistinctiveBaseline).delete()

    profile = repository.get_word_profile("en", "lemon")
    assert profile["distinctiveness"]["status"] == "no_baseline"
    assert profile["books"][0]["comparison_status"] == "no_baseline"


def test_dictionary_coverage_uses_saved_labels_and_analysis_language(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [
        ("alpha", "NOUN", {"alpha": 5}),
        ("beta", "NOUN", {"beta": 3}),
        ("gamma", "NOUN", {"gamma": 2}),
    ], total_words=10)
    add_dictionary_entry(sessions, "en", "alpha", name="wordnet", version="3.0")
    add_dictionary_entry(sessions, "en", "beta", name="wordnet", version="3.0")
    add_dictionary_entry(sessions, "sv", "gamma", name="sv.wiktionary")

    coverage = repository.get_dictionary_coverage(1)

    assert coverage["available"] is True
    assert coverage["source"]["label"] == "WordNet"
    assert coverage["checked"] == 3
    assert coverage["matched"] == 2
    assert coverage["lemmas"] == ["alpha", "beta"]


def test_dictionary_coverage_reports_missing_analysis_and_dictionary(tmp_path):
    repository, sessions = make_repository(tmp_path)
    missing_analysis = repository.get_dictionary_coverage(1)
    assert missing_analysis["available"] is False
    assert missing_analysis["reason"] == "No saved analysis is available for this book."

    save_book(repository, 1, [("talo", "NOUN", {"talo": 5})], language="fi")
    add_dictionary_entry(sessions, "sv", "talo", name="sv.wiktionary")

    missing_dictionary = repository.get_dictionary_coverage(1)
    assert missing_dictionary["available"] is False
    assert missing_dictionary["reason"] == (
        "No definition data is imported for this language."
    )


def test_distinctive_rows_report_dictionary_membership(tmp_path):
    repository, sessions = make_repository(tmp_path)
    seed_peer_books(repository)
    save_book(repository, 1, [
        ("lemon", "NOUN", {"lemon": 50}),
        ("kumquat", "NOUN", {"kumquat": 50}),
    ], total_words=1000)
    add_dictionary_entry(sessions, "en", "lemon", name="wordnet", version="3.0")

    comparison = repository.get_distinctive_lemma_stats(1)
    rows = {row["lemma"]: row for row in comparison["distinctive_lemmas"]}

    assert rows["lemon"]["in_dictionary"] is True
    assert rows["kumquat"]["in_dictionary"] is False
