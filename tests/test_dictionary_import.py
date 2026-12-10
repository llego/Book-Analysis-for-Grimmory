"""Dictionary import, lookup, and word-profile integration checks."""

from __future__ import annotations

import json
import lzma
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from storage.dictionary import (
    get_definitions,
    get_dictionary_lemma_coverage,
    list_dictionary_languages,
    search_dictionary_entries,
)
from storage.dictionary_import import import_dictionaries
from storage import dictionary_import as dictionary_import_module
from storage.models import Base, DictionaryEntry, DictionarySource
from storage.normalization import normalize_term, term_hash
from tests.test_storage import make_repository
from tests.test_word_index import save_book


def make_sessions(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'dictionary-test.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def source_spec(language: str, name: str, count: int = 1) -> dict:
    return {
        "language": language,
        "name": name,
        "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "source_url": f"https://{language}.wiktionary.org/",
        "entry_count": count,
    }


def record(
    language: str,
    lemma: str,
    definition: str,
    *,
    pos: str = "NOUN",
    rank: int = 0,
) -> dict:
    normalized = normalize_term(lemma)
    return {
        "language": language,
        "lemma": normalized,
        "lemma_hash": term_hash(normalized),
        "pos": pos,
        "rank": rank,
        "definition": definition,
        "source": f"{language}.wiktionary",
        "source_url": f"https://{language}.wiktionary.org/wiki/{lemma}",
    }


def write_seed(
    tmp_path: Path,
    *,
    version: str,
    records: list[dict],
    languages: tuple[str, ...] = ("sv", "fi"),
) -> tuple[Path, Path]:
    data_path = tmp_path / "dictionary.jsonl.xz"
    with lzma.open(data_path, "wt", encoding="utf-8") as handle:
        for item in records:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    counts = {
        language: sum(1 for item in records if item["language"] == language)
        for language in languages
    }
    meta_path = tmp_path / "dictionary-meta.json"
    meta_path.write_text(json.dumps({
        "version": version,
        "sources": [
            source_spec(language, f"{language}.wiktionary", counts[language])
            for language in languages
        ],
    }), encoding="utf-8")
    return data_path, meta_path


def add_definition(
    session: Session,
    language: str,
    lemma: str,
    definition: str,
    *,
    pos: str = "NOUN",
    rank: int = 0,
    name: str | None = None,
) -> None:
    source = session.execute(
        select(DictionarySource).where(DictionarySource.language_code == language)
    ).scalar_one_or_none()
    if source is None:
        source = DictionarySource(
            language_code=language,
            name=name or f"{language}.wiktionary",
            version="test",
            license="CC BY-SA 4.0",
            license_url="https://creativecommons.org/licenses/by-sa/4.0/",
            source_url=f"https://{language}.wiktionary.org/",
            entry_count=1,
        )
        session.add(source)
        session.flush()
    session.add(DictionaryEntry(
        source_id=source.id,
        language_code=language,
        lemma=normalize_term(lemma),
        lemma_hash=term_hash(normalize_term(lemma)),
        pos=pos,
        sense_rank=rank,
        definition=definition,
        examples=[],
        synonyms=[],
        source_url=f"https://{language}.wiktionary.org/wiki/{lemma}",
    ))
    session.commit()


def test_import_is_version_gated_and_replaces_changed_languages(tmp_path):
    sessions = make_sessions(tmp_path)
    data_path, meta_path = write_seed(
        tmp_path,
        version="v1",
        records=[
            record("sv", "hund", "ett djur"),
            record("sv", "kissa", "låta urin rinna", pos="VERB"),
            record("fi", "talo", "rakennus"),
        ],
    )

    first = import_dictionaries(
        sessions=sessions, data_path=data_path, meta_path=meta_path
    )
    assert first["imported"] == {"sv": 2, "fi": 1}
    assert first["skipped"] == []

    with sessions() as session:
        sources = session.execute(select(DictionarySource)).scalars().all()
        assert {source.language_code for source in sources} == {"sv", "fi"}
        assert all(source.version == "v1" for source in sources)
        assert session.execute(
            select(func.count(DictionaryEntry.id))
        ).scalar_one() == 3

    second = import_dictionaries(
        sessions=sessions, data_path=data_path, meta_path=meta_path
    )
    assert second["imported"] == {}
    assert set(second["skipped"]) == {"sv", "fi"}

    data_path, meta_path = write_seed(
        tmp_path,
        version="v2",
        records=[
            record("sv", "hund", "en hund"),
            record("fi", "talo", "asuinrakennus"),
        ],
    )
    third = import_dictionaries(
        sessions=sessions, data_path=data_path, meta_path=meta_path
    )
    assert third["imported"] == {"sv": 1, "fi": 1}
    with sessions() as session:
        source = session.execute(
            select(DictionarySource).where(DictionarySource.language_code == "sv")
        ).scalar_one()
        assert source.version == "v2"
        assert session.execute(
            select(DictionaryEntry.definition).where(
                DictionaryEntry.language_code == "sv",
                DictionaryEntry.lemma_hash == term_hash("hund"),
            )
        ).scalar_one() == "en hund"

    forced = import_dictionaries(
        sessions=sessions, data_path=data_path, meta_path=meta_path, force=True
    )
    assert forced["imported"] == {"sv": 1, "fi": 1}


def test_import_rolls_back_a_language_when_the_seed_is_invalid(tmp_path):
    sessions = make_sessions(tmp_path)
    data_path, meta_path = write_seed(
        tmp_path,
        version="v1",
        records=[record("sv", "hund", "ett djur")],
        languages=("sv",),
    )
    import_dictionaries(sessions=sessions, data_path=data_path, meta_path=meta_path)

    with lzma.open(data_path, "wt", encoding="utf-8") as handle:
        handle.write("not json\n")
    meta_path.write_text(json.dumps({
        "version": "v2",
        "sources": [
            {
                "language": "sv",
                "name": "sv.wiktionary",
                "license": "CC BY-SA 4.0",
            },
        ],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid JSON"):
        import_dictionaries(
            sessions=sessions, data_path=data_path, meta_path=meta_path
        )

    with sessions() as session:
        source = session.execute(select(DictionarySource)).scalar_one()
        assert source.version == "v1"
        assert session.execute(
            select(DictionaryEntry.definition)
        ).scalar_one() == "ett djur"


def test_import_rolls_back_mid_stream_database_writes(tmp_path, monkeypatch):
    sessions = make_sessions(tmp_path)
    data_path, meta_path = write_seed(
        tmp_path,
        version="v1",
        records=[record("sv", "hund", "ett djur")],
        languages=("sv",),
    )
    import_dictionaries(sessions=sessions, data_path=data_path, meta_path=meta_path)

    data_path, meta_path = write_seed(
        tmp_path,
        version="v2",
        records=[
            record("sv", "hund", "en hund"),
            record("sv", "kissa", "ett djur till"),
        ],
        languages=("sv",),
    )
    original = dictionary_import_module._entry_row
    calls = 0

    def fail_on_second(record, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("seed read failed")
        return original(record, **kwargs)

    monkeypatch.setattr(dictionary_import_module, "BATCH_SIZE", 1)
    monkeypatch.setattr(dictionary_import_module, "_entry_row", fail_on_second)

    with pytest.raises(OSError, match="seed read failed"):
        import_dictionaries(
            sessions=sessions, data_path=data_path, meta_path=meta_path
        )

    with sessions() as session:
        source = session.execute(select(DictionarySource)).scalar_one()
        assert source.version == "v1"
        assert session.execute(
            select(DictionaryEntry.definition)
        ).scalar_one() == "ett djur"


def test_import_recomputes_lemma_hash_from_normalized_lemma(tmp_path):
    sessions = make_sessions(tmp_path)
    bad_hash = "0" * 64
    data_path, meta_path = write_seed(
        tmp_path,
        version="v1",
        records=[
            {
                **record("en", "lemur", "a small primate"),
                "lemma_hash": bad_hash,
            }
        ],
        languages=("en",),
    )

    import_dictionaries(
        sessions=sessions, data_path=data_path, meta_path=meta_path
    )

    expected_hash = term_hash(normalize_term("lemur"))
    with sessions() as session:
        entry = session.execute(select(DictionaryEntry)).scalar_one()
        assert entry.lemma_hash == expected_hash
        assert entry.lemma_hash != bad_hash
        definitions = get_definitions(session, "en", expected_hash)
    assert definitions["senses"][0]["definition"] == "a small primate"


def test_import_requires_the_seed_files(tmp_path):
    sessions = make_sessions(tmp_path)
    with pytest.raises(FileNotFoundError, match="metadata"):
        import_dictionaries(
            sessions=sessions,
            data_path=tmp_path / "absent.xz",
            meta_path=tmp_path / "absent.json",
        )


def test_import_keeps_previous_data_when_a_language_has_no_records(tmp_path):
    sessions = make_sessions(tmp_path)
    data_path, meta_path = write_seed(
        tmp_path,
        version="v1",
        records=[record("sv", "hund", "ett djur")],
        languages=("sv",),
    )
    import_dictionaries(sessions=sessions, data_path=data_path, meta_path=meta_path)

    data_path, meta_path = write_seed(
        tmp_path,
        version="v2",
        records=[record("fi", "talo", "rakennus")],
        languages=("sv",),
    )
    result = import_dictionaries(
        sessions=sessions, data_path=data_path, meta_path=meta_path
    )

    assert result["imported"] == {}
    assert result["skipped"] == ["sv"]
    with sessions() as session:
        source = session.execute(select(DictionarySource)).scalar_one()
        assert source.version == "v1"
        assert session.execute(
            select(DictionaryEntry.definition)
        ).scalar_one() == "ett djur"


def test_definitions_are_ordered_by_preferred_pos_and_rank(tmp_path):
    sessions = make_sessions(tmp_path)
    with sessions() as session:
        add_definition(session, "sv", "hund", "ett djur", pos="NOUN")
        add_definition(session, "sv", "hund", "jaga", pos="VERB", rank=0)
        add_definition(session, "sv", "hund", "springa ikapp", pos="VERB", rank=1)
        result = get_definitions(
            session,
            "sv",
            term_hash("hund"),
            preferred_pos=["VERB"],
        )

    assert result["available"] is True
    assert result["source"]["label"] == "Swedish Wiktionary"
    assert [sense["pos"] for sense in result["senses"]] == ["VERB", "VERB", "NOUN"]
    assert result["senses"][0]["definition"] == "jaga"
    assert result["truncated"] is False


def test_definitions_report_missing_source_and_missing_word(tmp_path):
    sessions = make_sessions(tmp_path)
    with sessions() as session:
        assert get_definitions(
            session, "fi", term_hash("talo")
        ) == {
            "available": False,
            "reason": "No definition data is imported for this language.",
            "source": None,
            "senses": [],
            "truncated": False,
        }
        add_definition(session, "fi", "talo", "rakennus")
        missing = get_definitions(session, "fi", term_hash("kissa"))
        assert missing["available"] is True
        assert missing["senses"] == []
        assert "No definition" in missing["reason"]


def test_definitions_truncate_large_sense_lists(tmp_path):
    sessions = make_sessions(tmp_path)
    with sessions() as session:
        for rank in range(15):
            add_definition(
                session, "fi", "talo", f"merkitys {rank}", pos="NOUN", rank=rank
            )
        result = get_definitions(session, "fi", term_hash("talo"), limit=12)

    assert len(result["senses"]) == 12
    assert result["truncated"] is True
    assert result["senses"][0]["definition"] == "merkitys 0"


def test_word_profile_includes_dictionary_definitions(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [("lemon", "NOUN", {"lemon": 8})])
    with sessions() as session:
        add_definition(session, "en", "lemon", "a yellow citrus fruit", name="oewn")

    profile = repository.get_word_profile("en", "lemon")

    assert profile["definitions"]["available"] is True
    assert profile["definitions"]["source"]["name"] == "oewn"
    assert profile["definitions"]["source"]["label"] == "Open English WordNet"
    assert profile["definitions"]["senses"][0]["definition"] == "a yellow citrus fruit"
    assert profile["in_library"] is True


def test_search_words_includes_definition_only_entries(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [("lemon", "NOUN", {"lemon": 8})])
    with sessions() as session:
        add_definition(session, "en", "lemur", "a small primate", name="wordnet")

    by_lemma = {item["lemma"]: item for item in repository.search_words("lem")}

    assert by_lemma["lemon"]["in_library"] is True
    assert by_lemma["lemon"]["definition_only"] is False
    assert by_lemma["lemur"]["in_library"] is False
    assert by_lemma["lemur"]["definition_only"] is True
    assert by_lemma["lemur"]["book_count"] == 0
    assert by_lemma["lemur"]["definition_preview"] == "a small primate"

    exact = repository.search_words("lemur")
    assert exact[0]["lemma"] == "lemur"
    assert exact[0]["definition_only"] is True


def test_search_merges_library_and_dictionary_results_with_limit(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [("lemon", "NOUN", {"lemon": 8})])
    with sessions() as session:
        add_definition(session, "en", "lemur", "a small primate", name="wordnet")
        add_definition(session, "sv", "lemur", "ett litet djur")

    filtered = repository.search_words("lem", language="en", limit=2)
    assert [item["lemma"] for item in filtered] == ["lemon", "lemur"]
    assert filtered[0]["in_library"] is True
    assert filtered[1]["definition_only"] is True

    combined = repository.search_words("lem", limit=2)
    assert len(combined) == 2
    assert combined[0]["lemma"] == "lemon"
    assert combined[1]["language"] == "en"
    assert combined[1]["definition_only"] is True

    limited = repository.search_words("lem", limit=1)
    assert [item["lemma"] for item in limited] == ["lemon"]


def test_dictionary_prefix_does_not_displace_saved_substring_results(tmp_path):
    repository, sessions = make_repository(tmp_path)
    save_book(repository, 1, [("kierkegaard", "NOUN", {"kierkegaard": 1})])
    with sessions() as session:
        add_definition(session, "en", "aardwolf", "a small hyena", name="wordnet")

    limited = repository.search_words("aard", language="en", limit=1)
    assert [item["lemma"] for item in limited] == ["kierkegaard"]
    assert limited[0]["in_library"] is True

    full = repository.search_words("aard", language="en", limit=2)
    assert [item["lemma"] for item in full] == ["kierkegaard", "aardwolf"]
    assert full[1]["definition_only"] is True


def test_dictionary_prefix_search_starts_at_three_characters(tmp_path):
    sessions = make_sessions(tmp_path)
    with sessions() as session:
        add_definition(session, "en", "aa", "volcanic rock", name="wordnet")
        add_definition(session, "en", "aardwolf", "a small hyena", name="wordnet")

        two_letters = search_dictionary_entries(session, "aa", language="en")
        three_letters = search_dictionary_entries(session, "aar", language="en")

    assert [item["lemma"] for item in two_letters] == ["aa"]
    assert [item["lemma"] for item in three_letters] == ["aardwolf"]


def test_dictionary_prefix_index_matches_mariadb_model_metadata():
    index = next(
        index for index in DictionaryEntry.__table__.indexes
        if index.name == "ix_dictionary_entry_lemma"
    )
    assert index.dialect_options["mysql"]["length"] == {"lemma": 191}


def test_word_profile_falls_back_to_a_definition_only_entry(tmp_path):
    repository, sessions = make_repository(tmp_path)
    with sessions() as session:
        add_definition(session, "en", "lemur", "a small primate", name="wordnet")

    profile = repository.get_word_profile("en", "Lemur")

    assert profile["in_library"] is False
    assert profile["definition_only"] is True
    assert profile["lemma"] == "lemur"
    assert profile["definitions"]["available"] is True
    assert profile["definitions"]["senses"][0]["definition"] == "a small primate"
    assert "summary" not in profile
    assert repository.get_word_profile("en", "absent") is None


def test_dictionary_languages_lists_imported_sources(tmp_path):
    sessions = make_sessions(tmp_path)
    with sessions() as session:
        add_definition(session, "en", "lemon", "citrus fruit", name="wordnet")
        add_definition(session, "sv", "hund", "ett djur")

    with sessions() as session:
        languages = list_dictionary_languages(session)

    assert {item["language"] for item in languages} == {"en", "sv"}
    assert {item["name"] for item in languages} == {"wordnet", "sv.wiktionary"}


def test_dictionary_lemma_coverage_matches_language_and_normalized_lemmas(tmp_path):
    sessions = make_sessions(tmp_path)
    with sessions() as session:
        add_definition(session, "en", "Alpha", "first letter", name="wordnet")
        add_definition(session, "en", "beta", "second letter", pos="VERB", name="wordnet")
        add_definition(session, "sv", "gamma", "tredje bokstaven")

    with sessions() as session:
        coverage = get_dictionary_lemma_coverage(
            session, "en", ["alpha", "BETA", "gamma", "alpha"]
        )

    assert coverage["available"] is True
    assert coverage["source"]["label"] == "WordNet"
    assert coverage["checked"] == 3
    assert coverage["matched"] == 2
    assert coverage["lemmas"] == ["alpha", "beta"]

    with sessions() as session:
        missing = get_dictionary_lemma_coverage(session, "fi", ["alpha"])

    assert missing["available"] is False
    assert missing["reason"] == "No definition data is imported for this language."
    assert missing["lemmas"] == []


def test_dictionary_coverage_degrades_when_the_dictionary_tables_are_missing(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old-coverage-schema.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    DictionaryEntry.__table__.drop(engine)
    DictionarySource.__table__.drop(engine)

    with sessions() as session:
        coverage = get_dictionary_lemma_coverage(session, "en", ["alpha"])

    assert coverage["available"] is False
    assert coverage["reason"] == "Dictionary data is unavailable."


def test_definitions_degrade_when_the_dictionary_tables_are_missing(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old-schema.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    DictionaryEntry.__table__.drop(engine)
    DictionarySource.__table__.drop(engine)

    with sessions() as session:
        result = get_definitions(session, "sv", term_hash("hund"))

    assert result["available"] is False
    assert result["senses"] == []
