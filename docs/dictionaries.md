# Bundled word definitions

The companion ships a compact dictionary seed that is imported into the
`dictionary_source` and `dictionary_entry` tables in the companion-owned
`grimmory_book_analysis` schema. The feature is offline: the app never sends
library words to a third-party dictionary service. The imported entries also
power the word-cloud dictionary filter and the Top 100 coverage marker.

## Sources

| Language | Source | Data version | License |
| --- | --- | --- | --- |
| English | Princeton WordNet 3.0 via NLTK | 3.0 | [WordNet license](https://wordnet.princeton.edu/license-and-commercial-use) |
| Swedish | Swedish Wiktionary (`sv.wiktionary.org`) | 2026-12-01 dump | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| Finnish | Finnish Wiktionary (`fi.wiktionary.org`) | 2026-12-01 dump | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |

The Swedish and Finnish definition text is derived from Wiktionary
contributors and is distributed under CC BY-SA 4.0. The imported dictionary rows
remain available under that license; the application source code remains under
the repository's MIT license. If a database dump or the bundled seed is
redistributed, keep the attribution and license notice with it.

The source pages are:

- <https://sv.wiktionary.org/>
- <https://fi.wiktionary.org/>
- <https://wordnet.princeton.edu/>

## WordNet notice

WordNet Release 3.0

This software and database is being provided to you, the LICENSEE, by
Princeton University under the following license. By obtaining, using and/or
copying this software and database, you agree that you have read, understood,
and will comply with these terms and conditions.

Permission to use, copy, modify and distribute this software and database and
its documentation for any purpose and without fee or royalty is hereby granted,
provided that you agree to comply with the following copyright notice and
statements, including the disclaimer, and that the same appear on ALL copies of
the software, database and documentation, including modifications that you make
for internal use or for distribution.

WordNet 3.0 Copyright 2006 by Princeton University. All rights reserved.

THIS SOFTWARE AND DATABASE IS PROVIDED "AS IS" AND PRINCETON UNIVERSITY MAKES
NO REPRESENTATIONS OR WARRANTIES, EXPRESS OR IMPLIED. BY WAY OF EXAMPLE, BUT
NOT LIMITATION, PRINCETON UNIVERSITY MAKES NO REPRESENTATIONS OR WARRANTIES OF
MERCHANT-ABILITY OR FITNESS FOR ANY PARTICULAR PURPOSE OR THAT THE USE OF THE
LICENSED SOFTWARE, DATABASE OR DOCUMENTATION WILL NOT INFRINGE ANY THIRD PARTY
PATENTS, COPYRIGHTS, TRADEMARKS OR OTHER RIGHTS.

The name of Princeton University or Princeton may not be used in advertising or
publicity pertaining to distribution of the software and/or database. Title to
copyright in this software, database and any associated documentation shall at
all times remain with Princeton University and LICENSEE agrees to preserve same.

## Rebuilding the seed

The build script reads the public dumps, extracts base-form definition lines
from the Swedish and Finnish language sections, renders the small wikitext
subset used by those lines, and adds WordNet senses. It skips inflected and
derived form-of entries because the application looks definitions up by lemma.

```sh
python scripts/build_dictionaries.py \
  --output /usr/local/share/dictionary/dictionary.jsonl.xz \
  --meta /usr/local/share/dictionary/dictionary-meta.json \
  --sv-date 20261201 \
  --fi-date 20261201
```

The container image runs this during the Docker build. The raw dumps are not
copied into the final image. The startup importer compares the seed version
with `dictionary_source.version`; unchanged data is skipped and changed data is
replaced in a per-language transaction. The seed version is derived from the
record contents, so a changed dump, WordNet resource, or extraction rule
triggers a fresh import automatically. The importer reads
`/usr/local/share/dictionary/dictionary.jsonl.xz` and `dictionary-meta.json` by default;
`DICTIONARY_DATA_PATH` and `DICTIONARY_META_PATH` override those paths for development
or a custom data image.

To rebuild the seed locally, install the NLTK WordNet resource first:

```sh
uv run python -m nltk.downloader -d "$NLTK_DATA" wordnet
python scripts/build_dictionaries.py --output /tmp/dictionary.jsonl.xz --meta /tmp/dictionary-meta.json
```

To import it into an existing analysis database:

```sh
docker compose exec analysis \
  python -m storage.dictionary_import --data /usr/local/share/dictionary/dictionary.jsonl.xz
```

Use `--force` to reimport even when the saved version matches, for example
after manually clearing the dictionary tables. Use `--strict` to make a failed
import return a nonzero exit code instead of leaving the app running without
definitions.

## Words tab search

The Words search covers both the saved analysis index and the imported
dictionary. Dictionary matches use exact and prefix lemma lookup; a lemma with
no occurrences in the library is returned as a definition-only result with a
short preview. Two-character queries use exact dictionary lemmas only; prefix
matching starts at three characters so short queries do not sweep large
dictionary ranges. Selecting any match dismisses the result list while keeping
the query in the search box; editing, pressing Enter, changing language, or
navigating back restores the matches. Selecting a definition-only result opens
a profile with the language, definitions, examples/synonyms, and source
attribution, but without library statistics, Zipf, book, or form panels. The
language chips also include languages that only have imported definitions.

The search index is `dictionary_entry (language_code, lemma prefix)`, created by
migration `0006_dictionary_search_index`; it avoids scanning the full dictionary for
each search.

## Interpretation

- Definitions are dictionary glosses for lemmas, not context-sensitive
  translations and not an analysis of the book's use of the word.
- Wiktionary coverage varies by word and by language. The Words tab shows a
  "no definition found" state instead of inventing a definition.
- Parts of speech come from Wiktionary section headings and WordNet. The
  Finnish and Swedish analysis index records its own lexical POS as `UNKNOWN`;
  the dictionary POS is display metadata and does not change saved statistics.
- Wikitext context labels such as "vardagligt" or "tekniikka" may be kept as
  short parentheticals; source templates, references, and examples are not
  retained from Wiktionary. WordNet examples and synonyms are retained.
