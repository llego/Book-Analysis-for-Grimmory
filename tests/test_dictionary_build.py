"""Dictionary build parser and seed checks."""

from html import escape
import json
import lzma
from pathlib import Path

import pytest

import scripts.build_dictionaries as builder
from storage.normalization import normalize_term, term_hash


def page(title: str, text: str, namespace: int = 0) -> str:
    return (
        "<page>"
        f"<title>{escape(title)}</title>"
        f"<ns>{namespace}</ns>"
        "<revision><text>"
        f"{escape(text)}"
        "</text></revision>"
        "</page>"
    )


def dump(*pages: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/">'
        "<siteinfo><sitename>Fixture</sitename></siteinfo>"
        + "".join(pages)
        + "</mediawiki>"
    )


def read_seed(path: Path) -> list[dict]:
    with lzma.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def test_normalization_matches_the_application():
    assert builder.normalize_term(" Café\n") == normalize_term(" Café\n")
    assert builder.term_hash("café") == term_hash("café")


def test_checksum_file_finds_the_dump_entry():
    filename = "svwiktionary-20261201-pages-articles.xml.bz2"
    text = (
        "001122  svwiktionary-20261201-site_stats.sql.gz\n"
        "aabbcc  *svwiktionary-20261201-pages-articles.xml.bz2\n"
    )
    assert builder._parse_checksum_file(text, filename) == "aabbcc"
    assert builder._parse_checksum_file(text, "absent") is None


def test_render_wikitext_keeps_context_labels_and_removes_markup():
    rendered = builder.render_wikitext(
        "{{tagg|vardagligt}} [[hund|hunden]] '''skäller''' "
        "<ref>{{källa|bok}}</ref> &amp; springer"
    )
    assert rendered == "(vardagligt) hunden skäller & springer"
    assert builder.render_wikitext("{{yhteys|tekniikka|k=fi}} [[osa]]") == (
        "(tekniikka) osa"
    )
    assert builder.render_wikitext("alaheimoon ({{takso|Felidae}}) kuuluva") == (
        "alaheimoon kuuluva"
    )
    assert builder.render_wikitext("{{böjning|sv|subst|hund}}") == ""


def test_wiktionary_extracts_base_form_definitions_and_pos():
    text = """
==Svenska==
===Substantiv===
{{sv-subst-n-ar}}
'''hund'''
#{{tagg|kat=djur}} ett [[djur]] som skäller
#:''Går du ut med hunden?''
#{{böjning|sv|subst|hund}}
===Verb===
#{{tagg|vardagligt}} jaga
==Finska==
===Substantiivi===
#väärän kielen määritelmä
"""
    entries = builder.wiktionary_entries("Hund", text, "sv", "Svenska")

    assert [entry["pos"] for entry in entries] == ["NOUN", "VERB"]
    assert entries[0]["lemma"] == "hund"
    assert entries[0]["lemma_hash"] == term_hash("hund")
    assert entries[0]["rank"] == 0
    assert entries[0]["definition"] == "ett djur som skäller"
    assert entries[1]["definition"] == "(vardagligt) jaga"
    assert entries[1]["rank"] == 0
    assert entries[0]["source"] == "sv.wiktionary"
    assert entries[0]["source_url"].endswith("/wiki/Hund")


def test_wiktionary_extracts_finnish_definitions_and_skips_name_forms():
    text = """
==Suomi==
===Substantiivi===
#{{yhteys|tekniikka|k=fi}} kaksipyöräisten kulkuvälineiden tukirakenne
#{{sukunimi|fi}}
#{{taivm-mon-nom|talo}}
==Ruotsi==
===Substantiivi===
#fel språk
"""
    entries = builder.wiktionary_entries("Haarukka", text, "fi", "Suomi")

    assert len(entries) == 1
    assert entries[0]["pos"] == "NOUN"
    assert entries[0]["definition"].startswith("(tekniikka) kaksipyöräisten")
    assert entries[0]["source"] == "fi.wiktionary"


class FakeLemma:
    def __init__(self, name: str, count: int):
        self._name = name
        self._count = count

    def name(self) -> str:
        return self._name

    def count(self) -> int:
        return self._count


class FakeSynset:
    def __init__(self, name: str, pos: str, definition: str, lemmas, examples=()):
        self._name = name
        self._pos = pos
        self._definition = definition
        self._lemmas = lemmas
        self._examples = list(examples)

    def __str__(self) -> str:
        return self._name

    def pos(self) -> str:
        return self._pos

    def definition(self) -> str:
        return self._definition

    def examples(self) -> list[str]:
        return self._examples

    def lemmas(self):
        return self._lemmas


class FakeWordNet:
    def __init__(self, synsets):
        self._synsets = synsets

    def all_synsets(self):
        return self._synsets


def test_open_english_wordnet_orders_senses_and_keeps_examples_and_synonyms():
    wordnet = FakeWordNet([
        FakeSynset(
            "bank.n.01", "n", "sloping land beside a river",
            [FakeLemma("bank", 12), FakeLemma("riverbank", 1)],
            ["the bank of the river"],
        ),
        FakeSynset(
            "bank.n.02", "n", "a financial institution",
            [FakeLemma("bank", 30)],
        ),
    ])

    records = list(builder.english_wordnet_entries(wordnet))

    noun_records = [
        record for record in records
        if record["pos"] == "NOUN" and record["lemma"] == "bank"
    ]
    assert [record["rank"] for record in noun_records] == [0, 1]
    assert noun_records[0]["definition"] == "a financial institution"
    assert noun_records[1]["examples"] == ["the bank of the river"]
    assert noun_records[1]["synonyms"] == ["riverbank"]
    assert all(record["language"] == "en" for record in records)
    assert all(record["source"] == "oewn" for record in records)


def test_english_source_metadata_uses_open_english_wordnet():
    from analyzer import nltk_helper

    source = builder.SOURCES["en"]
    assert source["name"] == "oewn"
    assert source["version"] == builder.OPEN_ENGLISH_WORDNET_EDITION == "2025+"
    assert source["version"] == nltk_helper.OPEN_ENGLISH_WORDNET_EDITION
    assert source["license_url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert "Princeton WordNet" in source["license"]


def test_build_seed_writes_compressed_records_and_metadata(tmp_path):
    sv_dump = tmp_path / "sv.xml"
    fi_dump = tmp_path / "fi.xml"
    sv_dump.write_text(dump(
        page("hund", """
==Svenska==
===Substantiv===
#ett [[djur]]
"""),
        page("kissa", """
==Svenska==
===Verb===
#låta urin rinna
"""),
        page("ignored", "==Svenska==\n===Substantiv===\n#{{böjning|sv|subst|hund}}"),
    ), encoding="utf-8")
    fi_dump.write_text(dump(
        page("talo", """
==Suomi==
===Substantiivi===
#rakennus, jossa ihmiset asuvat
"""),
    ), encoding="utf-8")
    output = tmp_path / "dictionary.jsonl.xz"
    meta_path = tmp_path / "dictionary-meta.json"

    metadata = builder.build_seed(
        output=output,
        meta_output=meta_path,
        sv_dump=sv_dump,
        fi_dump=fi_dump,
        skip_en=True,
        progress=False,
    )

    records = read_seed(output)
    assert len(records) == 3
    assert {(record["language"], record["lemma"]) for record in records} == {
        ("sv", "hund"), ("sv", "kissa"), ("fi", "talo"),
    }
    assert {record["source"] for record in records} == {"sv.wiktionary", "fi.wiktionary"}
    assert metadata["version"].startswith("20261201.")
    assert len(metadata["version"].split(".", 1)[1]) == 12
    assert {source["language"] for source in metadata["sources"]} == {"sv", "fi"}
    assert {source["entry_count"] for source in metadata["sources"]} == {1, 2}
    assert json.loads(meta_path.read_text(encoding="utf-8")) == metadata

    repeated = builder.build_seed(
        output=output,
        meta_output=meta_path,
        sv_dump=sv_dump,
        fi_dump=fi_dump,
        skip_en=True,
        progress=False,
    )
    assert repeated["version"] == metadata["version"]

    # Rewriting the same lemma twice from different pages must not create
    # duplicate (lemma, POS, rank) keys for the database importer.
    sv_dump.write_text(dump(
        page("hund", "==Svenska==\n===Substantiv===\n#ett djur"),
        page("Hund", "==Svenska==\n===Substantiv===\n#en hund"),
    ), encoding="utf-8")
    builder.build_seed(
        output=output,
        meta_output=meta_path,
        sv_dump=sv_dump,
        fi_dump=fi_dump,
        skip_en=True,
        skip_fi=True,
        progress=False,
    )
    records = read_seed(output)
    assert len(records) == 2
    assert [record["rank"] for record in records] == [0, 1]
    second_metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    assert second_metadata["version"] != metadata["version"]
    assert {source["language"] for source in second_metadata["sources"]} == {"sv"}
    assert {record["language"] for record in records} == {"sv"}


def test_build_seed_requires_a_dump_when_not_skipped(tmp_path):
    with pytest.raises(ValueError, match="Swedish Wiktionary dump"):
        builder.build_seed(
            output=tmp_path / "out.xz",
            meta_output=tmp_path / "meta.json",
            skip_en=True,
            skip_fi=True,
            progress=False,
        )
