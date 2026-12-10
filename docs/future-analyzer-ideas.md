# Future analyzer ideas from the pre-fork engine

**Status:** Idea backlog, not scheduled work
**Date:** 2026-12-10

This companion started as a fork of the Gutenberg corpus analysis app. The
first Grimmory slice kept the parser, basic statistics, frequency analysis, and
NLTK helpers, and removed the Gutenberg-specific interfaces and their exclusive
analysis modules in commit `cc003b1` ("Remove legacy Gutenberg components"). The
removed code is still available in Git history at `8ee0ccf`:

```sh
git show 8ee0ccf:analyzer/compare.py
git show 8ee0ccf:analyzer/concordance.py
```

This note records the removed modules that may be worth revisiting for future
features, what the current saved data can support, and where the old code no
longer matches the companion's design. It is a starting point for discussion,
not an implementation plan.

## Current constraints

Any reuse has to fit the companion's read-only Grimmory boundary and its
storage model:

- Analysis downloads an unencrypted EPUB, parses it in memory, and discards the
  text when the run is saved.
- The companion database stores counts, frequencies, and metadata. It does not
  store token order, passages, or the book text. `DATA_MODEL.md` is the
  authoritative description.
- Word statistics live in `word`, `word_form`, `book_word`, and
  `book_word_form`; presentation payloads live in `analysis_result`. Cross-book
  features read those tables and do not reanalyze books.
- New measurements that depend on token order or chapter text require
  reanalyzing the book. MATTR already demonstrates this limitation.
- Books are compared only within a language and compatible lemmatizer cohort.

The table below summarizes what each candidate needs.

| Candidate | Uses saved data only | Needs EPUB download or reanalysis | Needs stored text or excerpts |
| --- | --- | --- | --- |
| Vocabulary comparison | Yes | No | No |
| Dataset export of saved statistics | Yes | No | No |
| Punctuation statistics | No | Reanalysis (or on-demand download) | No |
| Concordance / word in context | No | On-demand download or reanalysis | Yes, for displayed excerpts |
| Recurring phrases and repeated passages | No | Reanalysis or on-demand download | Yes, for displayed matches |
| Collocations | No | Reanalysis or on-demand download | No, if only pairs are stored |

## Candidate features

### 1. Side-by-side vocabulary comparison

**What it adds.** Compare two books on shared and exclusive vocabulary:
Jaccard overlap of content lemmas, the most distinctive terms on each side, and
size-adjusted frequency differences.

**Source:** `analyzer/compare.py`.

**Fit.** This is the best candidate for a first feature. The stored `book_word`
counts and `word` lemmas already contain what is needed, so the comparison can
run without downloading or reanalyzing anything. It fits the existing Book
rankings tab and the Words tab's cross-book view.

**Caveats.**

- The old module compares lowercased surface words, not lemmas, and filters
  with the English `STOPWORDS` set only. A companion version should compare
  canonical lemmas within the same `language_code`, lemmatizer, and version
  cohort.
- It computes readability and concept-density sections from full book text and
  the Nietzsche-oriented ontology. Those parts do not fit the saved-data model;
  keep per-book readability on the existing statistics payload instead.
- The old module is not the planned author-level MATTR comparison. That remains
  separate work described in `DESIGN.md`.
- `compare.py` itself has no tests; only the basic-statistics functions it
  calls are covered.

### 2. Dataset export from saved analyses

**What it adds.** Download saved statistics and vocabulary as CSV or JSON for
spreadsheet work, research, or archival outside the app.

**Source:** `analyzer/dataset_exporter.py`.

**Fit.** Straightforward and safe if reimplemented against the companion
tables. Useful alongside the Database tab and for users who want to analyze a
library in another tool.

**Caveats.**

- The old exporter depends on pandas and primarily exports verse text and
  full-text bundles. That conflicts with the decision not to retain book text
  after analysis.
- A companion exporter should read `analysis_run`, `analysis_result`,
  `book_word`, and `book_word_form`; it should not need the EPUB or pandas.
- Define stable column names and a versioned export format before publishing
  files, so downstream scripts are not broken by payload changes.

### 3. Punctuation and style statistics

**What it adds.** Counts and per-1,000-word rates for em dashes, exclamation
marks, question marks, semicolons, colons, ellipses, commas, and parentheses,
optionally per chapter. These are simple, intuitive style comparisons between
books.

**Source:** `analyzer/pause_marks.py`.

**Fit.** Cheap to compute during analysis and easy to display next to the
existing structure charts. Punctuation is comparatively language-independent,
although conventions differ by language and edition.

**Caveats.**

- Requires reanalysis because no punctuation counts are saved today.
- The old module also reports speculative "impassioned proclamation,"
  "dialectical interrogation," and "aphoristic clause linking" indices. Prefer
  plain counts and rates; the named indices imply interpretations the data
  cannot support.
- Edition normalization (for example `--` versus `—`) and dialogue conventions
  can distort comparisons. Document what is counted.
- The old module is untested.

### 4. Concordance and word-in-context panels

**What it adds.** For a selected lemma or form, show occurrences with left and
right context, filter by chapter, and sort by left or right context. This would
make the Words tab more exploratory and complement its existing library-wide
statistics.

**Sources:** `analyzer/concordance.py` and the context portions of
`analyzer/word_info.py`.

**Fit.** Natural extension of the Words tab, but it crosses the no-retained-text
boundary. The companion would need to download the EPUB again on demand, or
store capped excerpts during analysis.

**Caveats.**

- The old concordance matches surface tokens, not lemmas, so inflected forms
  of a selected lemma are missed. A companion version should resolve the
  lemma's stored forms through `word_form` and match all of them.
- The old code depends on the parser's `verses` structure, which the companion
  still builds in memory but does not save.
- `word_info.py` overlaps with what the Words tab already shows (rank,
  frequency, forms, POS breakdown). Its distinct value is context, chapter
  dispersion, and collocates.
- The bundled dictionary now covers definitions (`docs/dictionaries.md`), so
  the old module's name "word information" should not imply dictionary senses.
- Displaying excerpts means retaining portions of copyrighted books in the
  database and any backup. That needs an explicit product decision and an
  update to `DESIGN.md` and `DATA_MODEL.md` before implementation.

### 5. Recurring phrases and repeated passages

**What they add.** Find multi-word phrases that recur across a book, and detect
exact or near-duplicate sentences. Useful for refrains, stylistic formulas,
and translation or edition comparisons.

**Sources:** `analyzer/ngrams.py` and `analyzer/repetition.py`.

**Fit.** Interesting for close reading and author style, but the heaviest
candidates here. Both need token order and text, so they require reanalysis or
an on-demand download.

**Caveats.**

- Phrase extraction generates every window from 3 to 10 tokens. The old module
  does not prune sub-phrases that have the same count as a longer phrase,
  despite its comment saying it does, so results can be dominated by nested
  duplicates. It also has no language-aware stopword handling.
- Near-duplicate detection uses Jaccard token similarity over an O(n²) scan and
  silently stops at 1,200 verses. A companion implementation needs sampling or
  indexing limits that are documented rather than hidden.
- Matches displayed in the UI would retain book text in the database unless
  generated on demand.
- The old modules are untested.

### 6. Collocations

**What it adds.** Score word pairs that co-occur within a window using PMI,
normalized PMI, and T-score, for example to explore words associated with a
character or theme.

**Source:** `analyzer/collocation.py`.

**Fit.** A reasonable exploratory feature for the Words tab, and it can run
on demand from a downloaded EPUB. Persisting only scored pairs avoids retaining
text, but it is a new derived artifact that needs schema design.

**Caveats.**

- The old targeted search only filters the first word of a pair. Occurrences
  where the target word is the second token are dropped, so its "target word"
  results are incomplete.
- It assumes English stopwords and does not work at the lemma level.
- PMI is unstable for rare pairs and needs a minimum co-occurrence threshold
  and clear interpretation notes. The old module has these thresholds but does
  not explain them in the UI.
- The old module is untested.

## Removed modules not recommended

These are available in history but should probably not be revived as-is:

- **`sentiment.py` (VADER).** English-only sentiment arcs. VADER is not
  reliable for Finnish, Swedish, or literary prose, and the DESIGN notes that
  its resource was deliberately removed with the legacy interfaces. A future
  sentiment feature would need a different, language-aware approach and an
  explicit accuracy evaluation.
- **`pos_analyzer.py` (POS patterns and queries).** POS tagging currently
  informs English lemmatization only; Finnish and Swedish analyses store
  `UNKNOWN` lexical POS. Presenting POS pattern search as multilingual would
  be misleading. The heuristic fallback tagger is also too weak to build
  grammar features on.
- **`ontology.py`.** The keyword lists and categories are specific to
  Nietzsche's works rather than a general literary ontology. A configurable
  lexicon feature belongs in the planned language-lexicon work, not in a
  restored fixed ontology.
- **`similarity.py` (PPMI word vectors).** Requires numpy and scipy, which were
  removed during debloating. It is memory- and CPU-heavy, caches per book, and
  produces nearest-neighbor lists that are hard to validate against the
  companion's simpler corpus statistics.
- **`wordcloud_gen.py`.** The current UI already renders an interactive word
  cloud from saved frequencies; the old module generated a static base64 PNG
  and does not add capability beyond that.
- **`engine.py` and the legacy CLI.** They orchestrate Gutenberg downloads and
  removed routes. The companion's analysis execution and worker replace them.

## Suggested order

1. **Vocabulary comparison** and **export** — no reanalysis, no text retention,
   directly usable with the current schema.
2. **Punctuation statistics** — cheap reanalysis, but decide the displayed
   metrics carefully.
3. **Concordance / word in context** — high value for the Words tab; requires
   an on-demand download path and a policy for excerpts.
4. **Collocations and recurring phrases** — only after the on-demand download
   path exists and after deciding whether derived artifacts or excerpts are
   stored.
5. **Author comparison** — already planned in `DESIGN.md`; it is not one of the
   old modules and should be built from persisted MATTR values, not from
   `compare.py`.

## Reuse notes

- The removed files are readable without restoring them, for example
  `git show 8ee0ccf:analyzer/pause_marks.py`. Do not copy them into the working
  tree as part of an unrelated change.
- The old code imports the global English `STOPWORDS` set. Use
  `analyzer.language.stopwords_for_language()` and the saved language code
  instead.
- Check dependencies before reuse: the old exporter needs pandas, and the
  similarity module needs numpy and scipy. Neither is a current dependency.
- Test coverage in the old repository covered only `basic_stats`, `frequency`,
  `nltk_helper`, and `sentiment`. Treat the other modules as untested reference
  implementations.
- The upstream README declared MIT, matching this repository's license, but no
  separate `LICENSE` file was included in either snapshot. Confirm attribution
  expectations before copying substantial code.
