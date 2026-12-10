#!/usr/bin/env python3
"""Build the bundled definition seed from Open English WordNet and Wiktionary.

The runtime image imports the seed into MariaDB at startup. This script only
reads public dictionary sources and writes a compressed JSONL artifact plus a
metadata file. It has no application imports so it can run in a build layer.

Sources:
- English: Open English WordNet 2025+ (WNDB through NLTK)
- Swedish: sv.wiktionary pages-articles dump
- Finnish: fi.wiktionary pages-articles dump
"""

from __future__ import annotations

import argparse
import bz2
from collections import defaultdict
import gzip
import hashlib
import html
import json
import logging
import lzma
import re
from pathlib import Path
import sys
import tempfile
import warnings
from datetime import datetime, timezone
from typing import Iterator
import unicodedata
from urllib.parse import quote
import urllib.request
import xml.etree.ElementTree as ET


LOGGER = logging.getLogger("build_dictionaries")

BUILDER_VERSION = "2"
OPEN_ENGLISH_WORDNET_EDITION = "2025+"
OPEN_ENGLISH_WORDNET_RESOURCES = (
    "corpora/english_wordnet",
    "corpora/english_wordnet.zip/english_wordnet/",
)
DEFAULT_SV_DATE = "20261201"
DEFAULT_FI_DATE = "20261201"
MAX_DEFINITION_CHARS = 2000
MAX_EXAMPLES = 5
MAX_SYNONYMS = 8
DOWNLOAD_TIMEOUT_SECONDS = 300
USER_AGENT = (
    "BookAnalysisDictionaryBuilder/1.0 "
    "(https://github.com/llego/Book-Analysis-for-Grimmory)"
)

SOURCES = {
    "en": {
        "name": "oewn",
        "version": OPEN_ENGLISH_WORDNET_EDITION,
        "license": (
            "CC BY 4.0 (Open English WordNet; derived from Princeton WordNet)"
        ),
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "source_url": "https://en-word.net/",
    },
    "sv": {
        "name": "sv.wiktionary",
        "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "source_url": "https://sv.wiktionary.org/",
        "wiki": "svwiktionary",
        "header": "Svenska",
    },
    "fi": {
        "name": "fi.wiktionary",
        "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "source_url": "https://fi.wiktionary.org/",
        "wiki": "fiwiktionary",
        "header": "Suomi",
    },
}

# Templates that mark inflected forms, derived forms, old spellings, or name
# types rather than a definition. Removing them and finding no remaining text
# skips the line. The first positional parameter of {{tagg}} and {{yhteys}} is
# kept as a short parenthetical label.
FORM_TEMPLATES = {
    "sv": {"böjning", "avledning", "gammalstavning", "dödform"},
    "fi": {
        "taivm",
        "fi-v-taivm",
        "v-taivm",
        "teonnimi",
        "sukunimi",
        "etunimi",
        "rinnakkaismuoto",
    },
}

POS_MAPS = {
    "sv": {
        "substantiv": "NOUN",
        "verb": "VERB",
        "adjektiv": "ADJ",
        "adverb": "ADV",
        "pronomen": "PRON",
        "preposition": "ADP",
        "konjunktion": "CONJ",
        "räkneord": "NUM",
        "interjektion": "X",
        "artikel": "DET",
        "partikel": "PRT",
        "fras": "X",
        "egennamn": "NOUN",
    },
    "fi": {
        "substantiivi": "NOUN",
        "verbi": "VERB",
        "adjektiivi": "ADJ",
        "adverbi": "ADV",
        "pronomini": "PRON",
        "numeraali": "NUM",
        "konjunktio": "CONJ",
        "postpositio": "ADP",
        "prepositio": "ADP",
        "partikkeli": "PRT",
        "interjektio": "X",
        "erisnimi": "NOUN",
        "lyhenne": "X",
        "suffiksi": "X",
        "prefiksi": "X",
    },
}

WORDNET_POS = {
    "n": "NOUN",
    "v": "VERB",
    "a": "ADJ",
    "s": "ADJ",
    "r": "ADV",
}


def normalize_term(value: object) -> str:
    return unicodedata.normalize("NFC", str(value)).lower()


def term_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_local(element: ET.Element, name: str) -> ET.Element | None:
    for child in element.iter():
        if _localname(child.tag) == name:
            return child
    return None


def _find_text(element: ET.Element, name: str) -> str | None:
    child = _find_local(element, name)
    return child.text if child is not None else None


def iter_pages(path: Path) -> Iterator[tuple[str | None, str, str]]:
    """Yield (namespace, title, wikitext) from a MediaWiki XML dump."""
    if path.suffix == ".gz":
        opener = gzip.open
    elif path.suffix == ".bz2":
        opener = bz2.open
    else:
        opener = open
    with opener(path, "rb") as handle:
        context = ET.iterparse(handle, events=("end",))
        for _event, element in context:
            if _localname(element.tag) != "page":
                continue
            title = _find_text(element, "title") or ""
            namespace = _find_text(element, "ns")
            text = _find_text(element, "text") or ""
            yield namespace, title, text
            element.clear()


def heading(line: str) -> tuple[int, str] | None:
    match = re.match(r"^(={2,6})\s*(.*?)\s*\1\s*$", line)
    if not match:
        return None
    return len(match.group(1)), match.group(2)


def _placeholder_label(template: str) -> str:
    """Keep a short context label from tagg/yhteys templates."""
    match = re.match(r"\s*([^|}]+)", template)
    if not match:
        return ""
    label = match.group(1).strip()
    if not label or "=" in label:
        return ""
    return f"({label}) "


def render_wikitext(value: str) -> str:
    """Render the small wikitext subset used by definition lines."""
    text = re.sub(r"<!--.*?-->", " ", value, flags=re.S)
    text = re.sub(r"<ref[^>]*/>", " ", text, flags=re.I)
    text = re.sub(r"<ref[^>]*>.*?</ref>", " ", text, flags=re.S | re.I)
    text = re.sub(
        r"\{\{\s*(?:tagg|yhteys)\s*\|([^}]*)\}\}",
        lambda match: _placeholder_label(match.group(1)),
        text,
        flags=re.I,
    )
    # Remove innermost templates until none are left. Definitions use
    # formatting and source templates; the surrounding prose is the content.
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\{\{[^{}]*\}\}", " ", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", lambda m: m.group(1) or "", text)
    text = re.sub(r"\[https?://[^\s\]]+\s+([^\]]+)\]", r"\1", text, flags=re.I)
    text = re.sub(r"\[https?://[^\]]*\]", " ", text, flags=re.I)
    text = text.replace("'''", "").replace("''", "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("{{", " ").replace("}}", " ")
    text = html.unescape(text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\[\s*\]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.lstrip(" :;*")
    if len(text) > MAX_DEFINITION_CHARS:
        text = text[:MAX_DEFINITION_CHARS].rstrip()
    return text


def _is_form_of(raw: str, language: str) -> bool:
    match = re.match(r"^[\s*]*\{\{\s*([^|}]+)", raw)
    if not match:
        return False
    name = match.group(1).strip().casefold()
    if name in FORM_TEMPLATES.get(language, set()):
        return True
    if language == "fi":
        return name.startswith(("taivm", "fi-v-taivm", "v-taivm"))
    return False


def map_pos(value: str, language: str) -> str:
    cleaned = render_wikitext(value).casefold()
    return POS_MAPS.get(language, {}).get(cleaned, "UNKNOWN")


def wiktionary_entries(
    title: str,
    text: str,
    language: str,
    header: str,
) -> list[dict]:
    """Extract definition lines from one page's local-language section."""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        parsed = heading(line)
        if (
            parsed is not None
            and parsed[0] == 2
            and parsed[1].casefold() == header.casefold()
        ):
            start = index + 1
            break
    if start is None:
        return []

    normalized_title = normalize_term(title)
    lemma_hash = term_hash(normalized_title)
    source_url = (
        f"https://{language}.wiktionary.org/wiki/"
        f"{quote(title.replace(' ', '_'), safe='')}"
    )
    current_pos = "UNKNOWN"
    seen: set[tuple[str, str]] = set()
    ranks: defaultdict[str, int] = defaultdict(int)
    entries: list[dict] = []
    for line in lines[start:]:
        parsed = heading(line)
        if parsed is not None:
            if parsed[0] <= 2:
                break
            if parsed[0] == 3:
                current_pos = map_pos(parsed[1], language)
            continue
        stripped = line.lstrip()
        if (
            not stripped.startswith("#")
            or stripped.startswith("##")
            or stripped.startswith("#:")
            or stripped.startswith("#*")
        ):
            continue
        raw = stripped[1:].strip()
        if not raw or _is_form_of(raw, language):
            continue
        definition = render_wikitext(raw)
        if not definition:
            continue
        dedupe_key = (current_pos, definition.casefold())
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        entries.append({
            "language": language,
            "lemma": normalized_title,
            "lemma_hash": lemma_hash,
            "pos": current_pos,
            "rank": ranks[current_pos],
            "definition": definition,
            "source": SOURCES[language]["name"],
            "source_url": source_url,
        })
        ranks[current_pos] += 1
    return entries


def _find_english_wordnet():
    try:
        import nltk
    except ImportError as exc:  # pragma: no cover - build environment guard
        raise RuntimeError("NLTK is required to build English definitions") from exc
    for resource in OPEN_ENGLISH_WORDNET_RESOURCES:
        try:
            return nltk.data.find(resource)
        except LookupError:
            continue
    raise RuntimeError(
        "Open English WordNet data is unavailable; download 'english_wordnet' first."
    )


def english_wordnet_reader():
    """Load the Open English WordNet WNDB corpus for dictionary extraction."""
    from nltk.corpus.reader import WordNetCorpusReader

    class OpenEnglishWordNetReader(WordNetCorpusReader):
        def map_wn(self, version="wordnet"):
            # Do not require the legacy WordNet 3.0 corpus merely to map sense
            # keys; dictionary extraction only reads synsets and lemmas.
            return None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return OpenEnglishWordNetReader(_find_english_wordnet(), None)


def english_wordnet_entries(wordnet_module=None) -> Iterator[dict]:
    """Yield English definitions from the Open English WordNet corpus."""
    if wordnet_module is None:
        wordnet_module = english_wordnet_reader()
    try:
        synsets = list(wordnet_module.all_synsets())
    except LookupError as exc:
        raise RuntimeError(
            "The Open English WordNet corpus is unreadable; reinstall 'english_wordnet'."
        ) from exc

    senses: defaultdict[tuple[str, str], list[dict]] = defaultdict(list)
    for synset in synsets:
        definition = (synset.definition() or "").strip()
        if not definition:
            continue
        pos = WORDNET_POS.get(synset.pos(), "UNKNOWN")
        examples = [
            example.strip()
            for example in synset.examples()
            if example and example.strip()
        ][:MAX_EXAMPLES]
        lemmas = list(synset.lemmas())
        names = [lemma.name().replace("_", " ").strip() for lemma in lemmas]
        for index, lemma in enumerate(lemmas):
            name = names[index]
            if not name:
                continue
            normalized = normalize_term(name)
            synonyms = []
            for other_index, other in enumerate(names):
                if other_index == index or not other:
                    continue
                candidate = other.strip()
                if candidate.casefold() not in {value.casefold() for value in synonyms}:
                    synonyms.append(candidate)
                if len(synonyms) >= MAX_SYNONYMS:
                    break
            senses[(normalized, pos)].append({
                "count": int(lemma.count()),
                "synset": str(synset),
                "definition": definition,
                "examples": examples,
                "synonyms": synonyms,
            })

    for (lemma, pos), items in sorted(senses.items()):
        items.sort(key=lambda item: (-item["count"], item["synset"]))
        seen: set[str] = set()
        rank = 0
        for item in items:
            key = item["definition"].casefold()
            if key in seen:
                continue
            seen.add(key)
            record = {
                "language": "en",
                "lemma": lemma,
                "lemma_hash": term_hash(lemma),
                "pos": pos,
                "rank": rank,
                "definition": item["definition"],
                "source": SOURCES["en"]["name"],
                "source_url": None,
            }
            if item["examples"]:
                record["examples"] = item["examples"]
            if item["synonyms"]:
                record["synonyms"] = item["synonyms"]
            yield record
            rank += 1


def _parse_checksum_file(text: str, filename: str) -> str | None:
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        if parts[-1].lstrip("*") == filename:
            candidate = parts[0].strip().lower()
            if candidate:
                return candidate
    return None


def _fetch_checksum(wiki: str, date: str, filename: str) -> tuple[str, str] | None:
    for algorithm, sums_name in (
        ("sha1", f"{wiki}-{date}-sha1sums.txt"),
        ("sha256", f"{wiki}-{date}-sha256sums.txt"),
        ("md5", f"{wiki}-{date}-md5sums.txt"),
    ):
        url = f"https://dumps.wikimedia.org/{wiki}/{date}/{sums_name}"
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode("utf-8")
        except OSError as exc:
            LOGGER.warning("Could not fetch checksum list %s: %s", url, exc)
            continue
        expected = _parse_checksum_file(text, filename)
        if expected is not None:
            return algorithm, expected
    return None


def download_dump(wiki: str, date: str, directory: Path) -> Path:
    filename = f"{wiki}-{date}-pages-articles.xml.bz2"
    destination = directory / filename
    if destination.exists():
        LOGGER.info("Using cached dump %s", destination)
        return destination
    url = f"https://dumps.wikimedia.org/{wiki}/{date}/{filename}"
    checksum = _fetch_checksum(wiki, date, filename)
    if checksum is None:
        raise RuntimeError(f"No checksum is available for {url}")
    algorithm, expected = checksum
    LOGGER.info("Downloading %s", url)
    directory.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    digest = hashlib.new(algorithm)
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        with temporary.open("wb") as handle:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                handle.write(chunk)
    actual = digest.hexdigest()
    if actual != expected:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(
            f"Checksum mismatch for {url}: expected {expected}, got {actual}"
        )
    temporary.replace(destination)
    return destination


def _source_metadata(language: str, version: str, entry_count: int) -> dict:
    source = dict(SOURCES[language])
    source.pop("wiki", None)
    source.pop("header", None)
    source["language"] = language
    source["version"] = version
    source["entry_count"] = entry_count
    return source


def build_seed(
    *,
    output: Path,
    meta_output: Path,
    sv_dump: Path | None = None,
    fi_dump: Path | None = None,
    skip_en: bool = False,
    skip_sv: bool = False,
    skip_fi: bool = False,
    version: str | None = None,
    sv_date: str = DEFAULT_SV_DATE,
    fi_date: str = DEFAULT_FI_DATE,
    oewn_data: Path | None = None,
    progress: bool = True,
) -> dict:
    """Build the seed and metadata; return the metadata that was written."""
    if oewn_data is not None:
        import nltk

        nltk.data.path.insert(0, str(oewn_data))

    counts: defaultdict[str, int] = defaultdict(int)

    def records() -> Iterator[dict]:
        if not skip_en:
            LOGGER.info("Reading Open English WordNet definitions")
            for record in english_wordnet_entries():
                counts["en"] += 1
                yield record
            LOGGER.info("Open English WordNet: %s definitions", counts["en"])
        if not skip_sv:
            if sv_dump is None:
                raise ValueError("A Swedish Wiktionary dump is required")
            LOGGER.info("Reading Swedish Wiktionary definitions")
            sv_ranks: defaultdict[tuple[str, str], int] = defaultdict(int)
            sv_next_progress = 25000
            for namespace, title, text in iter_pages(sv_dump):
                if namespace != "0" or not title:
                    continue
                for record in wiktionary_entries(
                    title, text, "sv", SOURCES["sv"]["header"]
                ):
                    key = (record["lemma_hash"], record["pos"])
                    record["rank"] = sv_ranks[key]
                    sv_ranks[key] += 1
                    counts["sv"] += 1
                    yield record
                if progress and counts["sv"] >= sv_next_progress:
                    LOGGER.info("Swedish Wiktionary: %s definitions", counts["sv"])
                    sv_next_progress = (counts["sv"] // 25000 + 1) * 25000
            LOGGER.info("Swedish Wiktionary: %s definitions", counts["sv"])
        if not skip_fi:
            if fi_dump is None:
                raise ValueError("A Finnish Wiktionary dump is required")
            LOGGER.info("Reading Finnish Wiktionary definitions")
            fi_ranks: defaultdict[tuple[str, str], int] = defaultdict(int)
            fi_next_progress = 25000
            for namespace, title, text in iter_pages(fi_dump):
                if namespace != "0" or not title:
                    continue
                for record in wiktionary_entries(
                    title, text, "fi", SOURCES["fi"]["header"]
                ):
                    key = (record["lemma_hash"], record["pos"])
                    record["rank"] = fi_ranks[key]
                    fi_ranks[key] += 1
                    counts["fi"] += 1
                    yield record
                if progress and counts["fi"] >= fi_next_progress:
                    LOGGER.info("Finnish Wiktionary: %s definitions", counts["fi"])
                    fi_next_progress = (counts["fi"] // 25000 + 1) * 25000
            LOGGER.info("Finnish Wiktionary: %s definitions", counts["fi"])

    output.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with lzma.open(output, "wt", encoding="utf-8") as handle:
        for record in records():
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
            handle.write(line + "\n")
    # The output has already been overwritten, so only the languages included
    # in this build contribute records, counts, and version metadata.
    sources = []
    if not skip_en:
        sources.append(
            _source_metadata("en", OPEN_ENGLISH_WORDNET_EDITION, counts["en"])
        )
    if not skip_sv:
        sources.append(_source_metadata("sv", sv_date, counts["sv"]))
    if not skip_fi:
        sources.append(_source_metadata("fi", fi_date, counts["fi"]))
    combined = hashlib.sha256(digest.digest())
    combined.update(
        json.dumps(sources, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    # A content-derived version makes the startup importer re-import whenever
    # the dump data, Open English WordNet data, extraction output, or source
    # metadata changes. An explicit version may still be supplied by release
    # tooling.
    data_version = version or f"{sv_date}.{combined.hexdigest()[:12]}"
    metadata = {
        "version": data_version,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "builder_version": BUILDER_VERSION,
        "sources": sources,
    }
    meta_output.parent.mkdir(parents=True, exist_ok=True)
    meta_output.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    LOGGER.info(
        "Wrote %s definitions (%s bytes) and %s",
        sum(counts.values()),
        output.stat().st_size,
        meta_output,
    )
    return metadata


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dictionary.jsonl.xz"))
    parser.add_argument("--meta", type=Path, default=Path("dictionary-meta.json"))
    parser.add_argument("--download-dir", type=Path, default=None)
    parser.add_argument("--sv-dump", type=Path)
    parser.add_argument("--fi-dump", type=Path)
    parser.add_argument("--sv-date", default=DEFAULT_SV_DATE)
    parser.add_argument("--fi-date", default=DEFAULT_FI_DATE)
    parser.add_argument("--version")
    parser.add_argument("--skip-en", action="store_true")
    parser.add_argument("--skip-sv", action="store_true")
    parser.add_argument("--skip-fi", action="store_true")
    parser.add_argument("--oewn-data", type=Path)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )
    download_dir = args.download_dir or Path(tempfile.gettempdir()) / "dictionary-dumps"
    sv_dump = args.sv_dump
    fi_dump = args.fi_dump
    try:
        if not args.skip_sv and sv_dump is None:
            sv_dump = download_dump(SOURCES["sv"]["wiki"], args.sv_date, download_dir)
        if not args.skip_fi and fi_dump is None:
            fi_dump = download_dump(SOURCES["fi"]["wiki"], args.fi_date, download_dir)
        build_seed(
            output=args.output,
            meta_output=args.meta,
            sv_dump=sv_dump,
            fi_dump=fi_dump,
            skip_en=args.skip_en,
            skip_sv=args.skip_sv,
            skip_fi=args.skip_fi,
            version=args.version,
            sv_date=args.sv_date,
            fi_date=args.fi_date,
            oewn_data=args.oewn_data,
            progress=not args.quiet,
        )
    except Exception as exc:
        LOGGER.error("Dictionary build failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
