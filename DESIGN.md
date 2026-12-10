# Grimmory Book Analysis Companion

**Status:** In progress — first Grimmory vertical slice implemented
**Date:** 2026-12-05
**Working name:** Grimmory Book Analysis Companion

## Purpose

Build a self-hosted companion to Grimmory that lets a user choose a book in their
Grimmory library, run the analysis capabilities in this repository, and view
those results alongside Grimmory's book metadata. The companion runs as a
separate service and keeps its own persistent analysis data.

### Current implementation

The first slice is a read-only flow: the FastAPI backend lists and
retrieves books through Grimmory's REST API, including normalized reading status
and EPUB/PDF progress, downloads a selected EPUB with a bounded response size,
rejects encrypted or invalid EPUB packages, and returns basic statistics,
chapter word counts, sentence-length distributions, and word frequencies
alongside Grimmory metadata. JWT login and one-time
refresh/retry are handled server-side. The UI is now Grimmory-based. Completed
analysis runs, summary results, and full per-book lexical counts are persisted
in the companion-owned MariaDB schema. Individual-book analysis is synchronous;
library analysis uses the persistent queue and on-demand worker described below.
Cross-book lookup endpoints and book-level lemma MATTR are implemented;
author-level MATTR comparison remains future work. Downloaded books are parsed
in memory, so a terminated worker does not leave an EPUB in a temporary file;
no Grimmory metadata or library file is changed. Analysis uses NFC-normalized
Unicode tokenization
and English, Swedish, or Finnish stopwords selected from Grimmory's `en`, `fi`,
or `sv` language code. Swedish and Finnish use pinned Simplemma 2.0.0 dictionaries
for lemmas; surface-form frequencies are preserved and an additional grouped
lemma frequency list is returned for English, Swedish, and Finnish. English uses
pinned Open English WordNet 2025+ through NLTK for both lemmatization and
definitions. Each saved analysis also stores a word-rarity summary: the
token-weighted share of content-word lemmas with a `wordfreq` Zipf score at or
below 4.0, the share of lemmas missing from the reference, and the
token-weighted mean Zipf score. Word definitions are available from a bundled
dictionary: Open English WordNet 2025+ senses for English and monolingual
definitions from the Swedish and Finnish Wiktionary dumps. The seed is imported
into the companion schema at startup when its version changes; the Words tab
reads it without calling an external dictionary service.

The synchronous individual-book endpoint exposes short-lived, in-memory
progress: it remains indeterminate during download and analysis, then reports
database batch progress while saving. Completion is reported only after commit.
Library batches instead use database-backed batch and item state, so their
progress survives browser disconnects and service restarts.

The adapter, parser validation, and route flow have fixture/mock tests. The
installed Grimmory instance was also checked live with the configured account:
authentication, library listing, progress fields, book details, and read-only
EPUB analysis all worked.

Available covers are fetched through Grimmory's authenticated media endpoint and
proxied by the companion on a same-origin route; the browser never receives
Grimmory credentials. Books without a cover simply omit the image.
An optional, credential-free `GRIMMORY_PUBLIC_URL` provides browser-facing book
and author links to Grimmory, separate from the internal `GRIMMORY_BASE_URL` used
by the API adapter. When book metadata lacks author IDs, a read-only directory
lookup supplies link targets only for unique exact-name matches; this does not
assign identities to persisted analyses. Missing or invalid public URLs, missing
or ambiguous author matches, and author-directory errors leave affected text
unlinked without preventing the library from loading.

The word cloud has an initially-on “Distinctive to this book” switch; the Top
100 table marks qualifying lemmas with a star in the lemma column. An
initially-off “In dictionary” switch limits the cloud to lemmas with an imported
dictionary entry, and the Top 100 table marks words without one. An
initially-off “Rare words only” switch limits the cloud to lemmas whose
Wordfreq Zipf score is at or below 4.0; the three word-cloud filters
compose. The Top 100
table also reports each lemma's Wordfreq Zipf score; scores at or
below 4.0 are highlighted as rare. Coverage is
matched at request time by analysis language and normalized lemma hash against
`dictionary_entry`, so dictionary seed updates need no reanalysis. Distinctive
rows carry their own membership flag so the two filters compose. Distinctive
terms are compared with the latest analysis of each other book using the same
language and lemmatizer version. The peer baseline is the equal-weight mean of
per-book rates per 10,000 words; a term needs at least five occurrences in the
selected book and a smoothed rate at least twice the peer mean. Comparison is
available when at least three compatible peer books have been analyzed.
Shared peer statistics are persisted per language, lemmatizer name/version, and
stopword/form-filter rules version. Each baseline stores the compatible book
count and, per lemma, the number of books containing it and the sum of their
per-10,000-word rates. Requests subtract the selected book's contribution and
divide by the remaining books, preserving the equal-weight peer mean. Baseline
rows are updated in the same transaction as a saved analysis, so new books and
replacements are reflected immediately and failed saves roll back both. Saves
and rebuilds share a MariaDB advisory write lock, so the CLI rebuild cannot
interleave with analyses running in the web process. The comparison still
fetches local form counts for only the selected run; it no longer scans every
peer book. Lemmas are keyed by their normalized hash, so
MariaDB collation rules and query batch boundaries do not merge or double-count
equivalent spellings. Baselines can be recomputed from saved analyses with
`python -m storage.rebuild_distinctive`; this does not download or reanalyze
books. It is a maintenance action for filtering-rule changes or repairing stale
derived data, not part of routine analysis.

The Book rankings tab ranks saved statistics with inline comparison bars without
reanalyzing books. It selects the latest saved run for each Grimmory book ID
(breaking timestamp ties by run ID, as in the individual view), and offers
search, single-select analysis-language and rank-by chips, and sort-order controls.
The selected metric's definition appears directly above the ranking table, with
a fuller MATTR explanation and the word-rarity threshold and unknown-word
caveat. The API returns
compact statistics and metadata snapshots, not full lexical payloads. The
comparison query reads only the needed run fields and the statistics JSON
object, avoiding full analysis payloads and metadata snapshots. Snapshots can
include books no longer available from Grimmory; only books in the current
library can be opened in the individual view. Unique-word counts depend on book
length and language and are not presented as length-adjusted diversity scores;
the same tab offers lemma MATTR as the length-adjusted measure and word rarity
as a content-word rare-share measure.

Zipf's-law graphs show lemma rank-frequency distributions from saved analyses
without reading or reanalyzing EPUBs. The selected-book chart can overlay the
whole library in the same language; the Library tab has a language selector for
the library curve. Counts are grouped by normalized lemma hash
across parts of speech, include stopwords, and are token-weighted across the
latest saved run of each book. Ranks are logarithmically binned at 10 bins per
decade, and each point reports the average frequency per lemma type in its bin.
The full tail is therefore visible without returning one point per lemma. A
dashed ideal Zipf line (frequency proportional to 1/rank) is anchored to the
primary series' top lemma and clipped to the plotted frequency range. A weighted
least-squares fit over the binned series reports the fitted exponent α and R²
for each plotted series, alongside the ideal α = 1.00. The fit is labelled as
approximate because it uses log-binned points rather than every lemma rank. The
ten most frequent lemmas are returned with rank, occurrence count, and frequency
per million. The top five are labelled on the primary curve with collision
avoidance, and a compact lemma list below the book and Library tab charts
preserves the names when a label is skipped. Library charts also sample
representative lemmas along the binned tail for labels here and there. Book
charts instead always label up to 20 of the book's distinctive lemmas in rose
text, without markers; a label is skipped when it duplicates a top-five label
or does not fit. Distinctive rows
carry their exact book-wide Zipf rank and frequency so the labels land at the
correct chart position. The book and library endpoints read only
`book_word`, `word`, and `analysis_run`; they add no schema or retained text.
Full-library aggregations are cached in the
web process and invalidated when an analysis is saved, so a 200-book library is
not recomputed for every chart request.

The Words tab (`/words`) searches saved canonical lemmas and observed forms;
the search query, selected lemma, and analysis language are encoded in query
parameters. A selected word shows its Library Zipf frequency (observed
occurrences per million tokens) and rank, a Library Zipf score computed as
`log10(occurrences per billion)` so it uses the same scale as Wordfreq Zipf
scores, the median per-book Zipf frequency, the lemma's Wordfreq Zipf score
from local general-language reference data, coverage across books, the books
containing it with counts, top forms, and per-book Zipf frequencies, a
distinctive badge and lift where comparable, summary cards whose tooltips
explain each metric, including the Distinctive in qualification threshold and
strongest book, and form and part-of-speech breakdowns. Wordfreq Zipf scores
are loaded lazily by the web process for the selected lemma and its cached
language dictionary is released afterward; definitions still come only from
MariaDB. Counts shown in the UI
include every stored form, including stopwords. Distinctiveness uses only forms
of at least two characters that are not stopwords, with the same thresholds and
peer baseline as the book view; the UI keeps that eligibility detail internal.
Books are compared within their own language/lemmatizer cohort, and per-book
status labels and the unavailable-state note explain when a word is filtered,
lacks a baseline, or has too few peers. Book word-cloud terms and lemma-table
rows link to the matching `/words` profile using the saved analysis language,
and their hover text reports per-million frequencies. The tab reads its saved
statistics from MariaDB and adds no schema; it does not reanalyze books.

The web UI uses explicit paths for book views (`/books/{id}`), comparison
(`/rankings`), words (`/words`), the Library tab (`/library-analysis`), and the
Database tab (`/database`), with `/` and `/books` as entry points. The entry points start without a selected book; book
details appear only after choosing a book or opening a specific book URL.
Comparison search, language,
metric, and sort order are encoded in query parameters. FastAPI serves the same
UI at these paths; client-side navigation and browser history restore the
corresponding view without reanalyzing a book. Links to unavailable books show
an error instead of selecting a different book. Query strings may appear in
browser history and proxy logs.

## Goals

- Browse and select books from the configured Grimmory instance.
- Display Grimmory metadata (cover, title, authors, series, publication data,
  identifiers, and file formats) with analysis results.
- Run analysis on supported book files and show progress, completion, and
  errors in the web UI.
- Persist completed results so they remain available after restarts.
- Build a language-aware word/lemma index across analyzed books, with links
  between a word and every book/run where it occurs.
- Show lemma rank-frequency (Zipf) distributions for individual books and for
  the library by language.
- Measure length-adjusted vocabulary diversity (MATTR) and content-word rarity
  with local reference frequencies.
- Compare authors using a length-adjusted lexical-diversity metric (MATTR).
- Reuse this fork's Python analysis modules and current FastAPI/static UI where
  practical.
- Make development reproducible with Nix and keep Python dependencies managed
  by the repository's existing `uv` workflow.

## Non-goals for the first release

- Modifying Grimmory metadata, reading progress, or library files. The
  integration is read-only; metadata editing and syncing are out of scope.
- Replacing Grimmory's library-management UI.
- Supporting anything other than unencrypted EPUB files for analysis.
- Multi-user accounts or a general-purpose public SaaS deployment.

## Decisions

### Grimmory integration: use the REST API

Use a server-side Grimmory client, behind a small adapter interface, for both
book metadata and book-file retrieval. The current public API documents:

- `GET /api/v1/books` for listing books. Request full list metadata rather than
  the stripped list view (currently `stripForListView=false`).
- `GET /api/v1/books/{bookId}` for one book's details.
- Book file download endpoints, including `GET /api/v1/books/{bookId}/download`.
- `POST /api/v1/auth/login` and `POST /api/v1/auth/refresh` for JWT
  authentication.

The API documentation explicitly warns that the API is unstable. Keep all
Grimmory-specific URLs, authentication, response parsing, and file download
logic in the adapter; do not let API response shapes leak into analysis code.
Check the installed Grimmory version's OpenAPI document during implementation
and cover the adapter with fixture-based tests. If an API change breaks the
adapter, it should fail with a visible integration error, not silently return
partial metadata.

Prefer the API over querying Grimmory's MariaDB tables directly. The API
respects Grimmory permissions and gives the companion a supported boundary;
direct SQL would couple the app to private schema details and Grimmory's
migrations. A direct, read-only database adapter is a fallback only if a
required operation cannot be done through the API.

The companion authenticates from its backend using a dedicated Grimmory user
with only the library access and book-download permission it needs. Keep its
credentials in an untracked environment file or Docker secret, never in the
browser or source control. The backend obtains and refreshes JWTs; it must not
log passwords or tokens. The adapter should tolerate expired access tokens by
refreshing once and retrying the request. Authentication setup (especially if
Grimmory is configured for OIDC-only login) is an implementation-time
compatibility check.

### Analysis database: separate database on the existing MariaDB server

Create a separate schema, `grimmory_book_analysis`, on the MariaDB service
already in the Compose stack, with a dedicated application user granted access
only to that schema. Do **not** connect the companion to or write into
Grimmory's schema. This avoids another database container while separating
application migrations, data, and grants. A separate MariaDB server would offer
stronger fault and resource isolation, but is unnecessary for the initial
single-host deployment; it remains an option if the workload or risk changes.

Use SQLAlchemy for persistence and Alembic for versioned migrations. Migrations
must affect only `grimmory_book_analysis`. Configure a dedicated analysis database
URL through the environment and wait for MariaDB health before starting the
app. Back up the analysis schema along with the stack, but ensure it can be
restored independently of Grimmory's schema.

### File support: unencrypted EPUB only

Only analyze unencrypted EPUB files. Reject DRM/content-encrypted EPUBs with a
clear explanation; do not attempt to decrypt them. The OCF encryption manifest
may list only the standard IDPF or Adobe font-obfuscation algorithms for font
resources; those fonts do not affect the readable text and are accepted. Reject
the EPUB if the manifest encrypts another resource, uses another algorithm, or
cannot be parsed. Books in other formats remain visible in the library but
cannot be analyzed. Do not silently fall back to plain text or treat another
binary format as EPUB. Validate the downloaded file type and EPUB package before
parsing, and make encryption detection part of the parser's tested input
validation.

### Language-aware lemmatization and lexical diversity

Unicode-aware tokenization and language-specific stopword filtering for English,
Swedish, and Finnish are implemented for the current statistics and frequency
analysis. Missing or unsupported language metadata falls back to English.
Swedish and Finnish lemmatization uses pinned Simplemma 2.0.0, whose dictionaries
are included with the package and require no runtime model downloads. The
frequency result preserves each surface form with its lemma and also provides
grouped lemma counts with the observed forms. Unknown words retain their
normalized surface spelling. English uses the existing NLTK Morphy algorithm
against pinned Open English WordNet 2025+ data. The lemmatizer cohort is recorded
as `nltk-oewn` version `2025+`; bump the recorded version when the corpus edition
or Morphy behavior changes. Analyses from the earlier Princeton WordNet 3.0
cohort remain separate. Existing English books need reanalysis to join the new
cohort; their saved results are not rewritten.

Build the cross-book index around lemmas while retaining each observed surface
form. Simplemma performs dictionary-based, context-free lemmatization, so it
cannot resolve every ambiguous form and may leave rare forms unchanged. Keep it
behind the language-aware lemmatization interface and record language,
lemmatizer, and version with each result. Revisit a contextual morphological
pipeline if fixture or real-book evaluations show that the current coverage is
not sufficient. Unknown lemmas must not be dropped or aggressively conflated.

Use the language declared in Grimmory metadata when available. If it is absent
or wrong, allow an analysis-only language override stored by this companion;
never write it back to Grimmory. Compare lexical statistics only between
corpora processed with the same language and compatible model versions.

### Lexical metrics

**Vocabulary diversity: lemma MATTR (implemented).** Each saved analysis scores
lemma-based moving-average type–token ratio with a fixed 500-token sliding
window over all word tokens, including stopwords. The token stream is the same
normalized sequence used for the saved word index; parts of speech collapse so
the metric stays lemma-based in every supported language. The score is the mean
type–token ratio of every fully contained window, reported as a percentage, and
incremental counts keep the calculation linear in the number of tokens.

The result is stored in the run's statistics JSON as `vocabulary_diversity`,
with the metric name, metric version, window, token and window counts, and the
score. Books shorter than the window store an unavailable result with a reason
instead of being scored with a different method. MATTR cannot be backfilled from
saved analyses because token order is not retained; existing books need
reanalysis. Compare scores only within the same language, window size, metric
version, and compatible lemmatizer version. The Book rankings tab exposes the
score with these caveats, and the per-book value can later feed author
comparisons as an equal-weight mean across eligible books.

**Word rarity: rare-word share (implemented).** Each analysis calculates the
token-weighted percentage of content-word tokens whose lemma has a Wordfreq
Zipf score at or below 4.0 (about 10 occurrences per million in
general-language reference corpora). `wordfreq` runs locally against pinned
reference data for English, Swedish, and Finnish; no text or lemmas are sent to
an external service. Stopwords are excluded using the existing language-specific
lists. Unknown or unlisted lemmas count as rare and are also recorded as a
separate unknown share, so archaic forms, proper nouns, OCR noise, and
lemmatizer misses are visible. The result also stores the token-weighted mean
Wordfreq Zipf score over known lemmas and the reference name/version, wordlist,
threshold, metric version, language, and token counts.

The result is stored in the run's statistics JSON as `word_rarity`, with
`rare_share` and `unknown_share` as percentages of eligible content-word tokens.
Books with fewer than one eligible token store an unavailable result with a
reason. Languages other than English, Swedish, and Finnish also store an
unavailable result instead of being scored with English frequencies. Existing
analyses need reanalysis; no backfill is implemented. Compare scores only within
the same language and compatible reference, threshold, and metric versions.
The Book rankings tab exposes the rare share as **Word rarity**, and the
individual analysis view shows the score with the unknown share when it is
non-zero. This metric does not affect the Zipf charts.

### Word definitions: bundled dictionaries imported into the companion schema

English definitions use Open English WordNet 2025+, the maintained community
successor to Princeton WordNet, which is also provisioned for lemmatization. It
keeps WordNet's synset structure, definitions, examples, and synonyms while
adding newer vocabulary and corrections; the 2025+ edition also includes curated
proper nouns. Swedish and Finnish definitions use the Swedish and Finnish
Wiktionary dumps. Wiktionary has substantially better coverage for those
languages than the smaller open alternatives: Lexin's Swedish definitions cover
roughly half of non-stopword tokens in a common-frequency sample, and FinnWordNet
has lower Finnish coverage and English glosses. A runtime dictionary API was
rejected as the primary source because the app is self-hosted and offline-first,
and because Wikimedia's clean definition endpoint works only on the English
Wiktionary; the Swedish and Finnish editions would still require HTML or wikitext
parsing. A runtime service would send the selected lemma to a third party; the
bundled dictionary sends nothing.

The Docker image builds a compressed seed from pinned `svwiktionary` and
`fiwiktionary` page dumps plus the pinned Open English WordNet 2025+ corpus. The
build script keeps base-form definition lines from the local-language section,
skips inflected and derived form-of entries, strips references and templates,
preserves short context labels where available, and records part of speech,
sense order, source URL, source name, and data version. The raw dumps are not
copied into the runtime image.

At startup, after migrations and before Uvicorn, `storage.dictionary_import`
compares the content-derived seed version with `dictionary_source.version`.
Unchanged data is skipped. A changed language is replaced in one transaction:
old entries and the old source row are deleted, then new entries are inserted
in batches. A malformed seed or a failed insert rolls back and leaves the
previous dictionary available. A missing seed is a warning, not a startup
failure; definitions are optional and analysis continues.

Definitions live in the companion schema but not in `word`:
`dictionary_source` identifies one source per language, and `dictionary_entry`
stores each sense keyed by `(language_code, lemma_hash, pos, sense_rank)`. This
keeps analysis lemmas independent of whether a book used the word, supports
multiple senses and parts of speech, and prevents run replacement cleanup from
removing dictionary data. Lookup uses the same normalized lemma hash as `word`;
no schema coupling or foreign key is needed.

The Words tab shows a Definitions card for the selected lemma with part-of-speech
chips, definitions, Open English WordNet examples and synonyms, and the license
link. Missing definitions are shown explicitly. The definitions service reads
MariaDB only, so the web process does not load NLTK for dictionary lookups. The
Words profile separately performs one lazy local Wordfreq lookup for the
selected lemma and releases the cached language list afterward.
The Words search merges analyzed lemmas/forms with exact and prefix dictionary
lemma matches. Dictionary-only results carry a preview and are marked as
definitions; selecting one loads a definition-only profile with the word,
language, definitions, and attribution but without library statistics, Zipf,
books, or forms. The same profile endpoint serves direct `/words?lemma=` URLs,
so a dictionary-only word remains usable after reload. `/api/dictionary/languages`
exposes imported languages for the Words language chips even when a language has
no analyzed books.

Choosing a search result commits the selected word: the match list and its
status are dismissed, while the query stays in the search box. Editing the
query, pressing Enter, changing language, or navigating back to the search URL
restores the matches. The URL keeps the query and selected word separate, so
history and direct links reproduce the same state without a client-only flag.

Open English WordNet 2025+ is derived from Princeton WordNet under the
WordNet License and distributed under CC BY 4.0; attribution to both Princeton
WordNet and the Open English WordNet team applies to the data. The Swedish and
Finnish definition data is derived from Wiktionary and is distributed under
CC BY-SA 4.0; attribution and share-alike apply to that data, while the
application source remains MIT. `docs/dictionaries.md` records the source
versions, notices, and rebuild instructions. The definitions are dictionary
glosses, not context-sensitive translations; coverage varies and unsupported
words remain undefined rather than being guessed.

### Debloating (partially implemented)

A repository review identified inherited functionality, build artifacts, and
duplicate work that can be reduced without changing the Grimmory companion's
intended features. The measurements below are snapshots from the separate
development image and database, not production measurements or guaranteed
savings. Check consumers before removing other documented or exposed behavior;
absence from the current UI alone does not prove disuse.

**1. Remove inherited Gutenberg interfaces (implemented).** The legacy
Gutenberg API, CLI, unused frontend, and their exclusive analysis modules have
been removed. This intentionally breaks clients of the old Gutenberg routes and
CLI; Grimmory API routes and saved companion analyses remain available. The old
local-path and upload endpoints could read app-accessible files, overwrite
writable files, and retain book text; those paths and their caches no longer
exist. The validated, in-memory EPUB parser and companion analysis functions
remain. Existing cached books and other user data are not deleted.

**2. Restrict build inputs and image contents (implemented).** A default-deny
`.dockerignore` admits only runtime source files, static assets, migrations, and
build inputs; the Dockerfile copies only the required application paths.
Local `data/`, environment files, and unrelated files stay out of the build
context. Git ignores `data/` and environment files other than the examples.
Update the allowlist when adding runtime paths and the Dockerfile when adding
runtime directories. Tests build an isolated context with representative private
files to verify the boundary.

BuildKit mounts the `uv` executable and dependency cache only during install;
neither the cache nor `uv`/`uvx` is copied into the runtime image. The build
uses the installed virtual environment's Python directly for NLTK resources.
Both mounts are scratch space for the build, so previous images and cached
layers may still occupy disk. Rebuild only the development image during normal
development, and do not delete existing images or database volumes as cleanup.

**3. Prune dependencies and linguistic resources (partially implemented).** The
unused scientific, graph, template, and upload dependencies and the VADER
sentiment resource were removed along with the Gutenberg interfaces. In this
development build, the image decreased from about 1.52 GiB to 0.54 GiB. This
is an image-size comparison, not necessarily reclaimed disk space: previous
images and shared layers remain.

The `wordfreq` wheel includes reference lists for more than 40 languages and is
about 57 MB compressed. The Docker build keeps only the large English, Swedish,
and Finnish lists used by the word-rarity metric (about 8 MB) and removes the
remaining data files. The package version is pinned so the keep-list remains
valid and saved reference versions stay comparable.

NLTK startup recognizes ZIP resources for Open English WordNet, so on-demand
workers do not try to download the image-provisioned resource. The POS tagger and
Punkt must still be extracted because their NLTK loaders use filesystem access.
Analysis now tracks Open English WordNet, tagger, and Punkt availability
separately and only reports `nltk-oewn` when the WordNet data is actually
usable, so saved lemmatizer metadata matches the code path that ran. Missing
resources fall back per step (rules lemmatizer, heuristic tagger, regex sentence
splitting) instead of disabling all NLTK behavior at once.

**4. Share expensive library aggregation.** Opening a Words profile requests
both the word profile and library Zipf series. On a cold cache,
`library_word_index` and `_zipf_series` independently aggregate and rank much
of the same library data; saves invalidate both caches. Profile first, then
consider a shared ranked aggregation or coordinated cache fill. Preserve exact
hash-based tie ordering, token totals, Zipf bins and labels, per-language
isolation, concurrent-request behavior, and invalidation after successful saves.
Measure the memory tradeoff as well as query time.

**5. Remove repeated analysis work.** Calculate syllable counts once per
distinct word, and investigate sharing tokenization between basic statistics and
frequency analysis without changing results. The English POS tagger also runs
for Finnish and Swedish even though their saved lexical POS is `UNKNOWN`;
skipping it may change exposed frequency fields, so first assess API consumers
and compatibility. Preserve English Open English WordNet and POS behavior, MATTR
and saved analysis semantics; version and document any intentional output
changes rather than silently mixing incompatible results.

**6. Decide whether both rebuild interfaces are needed.** The UI documents the
maintenance CLI, but `/api/distinctive/rebuild` and its progress store remain
available to API clients. Remove them only after checking consumers; otherwise
keep the shared write-lock and safety behavior of both interfaces.

Implement the remaining work in the order above, preserving resource metadata.
Add regression tests for route/file boundaries, offline resource handling,
cache invalidation, and schema migrations as relevant. Run the existing suite
and a development-stack smoke test for each affected workflow. Preserve
Grimmory's read-only boundary, the separate companion database, existing saved
results, and rollback paths; production deployment requires an explicit request.

## Architecture

The diagram describes the single deployable service, its lightweight queue
coordinator, and its on-demand analysis subprocess. The Zipf distribution and
word lookup services are implemented; author comparison remains future work.

```text
Browser
  │ same-origin UI and JSON requests
  ▼
FastAPI companion service ─── Grimmory REST API (metadata and JWT auth)
  ├── persistent job coordinator
  ├── on-demand analysis subprocess ─── Grimmory REST API (EPUB download)
  └── SQLAlchemy ────────────────────── MariaDB / grimmory_book_analysis schema
      subprocess writes to the same companion schema using its own connections
```

Keep one deployable application service for the first release. Its modules
should have clear boundaries:

- **Grimmory client:** authentication, listing/searching books, book details,
  covers/links, and supported file downloads.
- **Book/source service:** maps Grimmory IDs and file details to the existing
  parser's input format and computes an input fingerprint.
- **Analysis service:** runs the EPUB parser and analysis functions in a child
  process and persists the resulting language-aware lexical index.
- **Word index service:** resolves normalized lemmas and observed forms, and
  provides word-to-book and book-to-word lookups across completed runs.
- **Dictionary service:** reads imported Open English WordNet and Wiktionary
  senses from the companion schema, searches exact and prefix lemmas, and
  returns definitions for one selected lemma; it does not call external
  dictionary services or load analysis models.
- **Zipf distribution service:** aggregates saved lemma counts into book and
  language-level rank-frequency bins for the charts.
- **Author comparison service (future work):** will group books by Grimmory
  author identity and calculate comparable MATTR summaries from persisted
  per-book results.
- **Persistence/job service:** records requested work, status, timestamps,
  errors, analysis version, and results.
- **FastAPI/UI:** exposes same-origin endpoints and the book selection/results
  screens. Keep credentials and database access on the server.

### Analysis flow

1. The UI can analyze a selected book through the synchronous endpoint, or start
   a library batch in `new` or `all` mode. Library actions ignore UI filters and
   use the library visible to the configured Grimmory account.
2. The library endpoint persists a batch and returns immediately. The coordinator
   snapshots Grimmory's current list. It counts non-EPUB primary files as
   unsupported. In `new` mode, it excludes book IDs with a saved analysis and
   retries failures without one; it does not detect changed files or analyzer
   versions. The `all` mode reanalyzes supported books and replaces each previous
   result only after its replacement is saved successfully. Books added after the snapshot are
   considered on the next scan.
3. One worker downloads, validates, parses, and analyzes each queued EPUB. It
   stores each result and its successful item checkpoint in one transaction.
   Individual failures are recorded without stopping the other books; temporary
   connection, authentication, and storage failures wait and retry. The UI polls
   progress and can request cancellation after the current book.
4. On restart, queued work resumes and an interrupted, uncommitted book is
   retried. A saved result is never repeated because of a crash between its
   commit and its job checkpoint. Cancellation keeps completed results. The
   `new` mode checks for a saved result again immediately before analysis so an
   individual-book request completed since the snapshot is skipped.

One Uvicorn process owns the queue and serializes individual and batch analyses
with an in-process lock. It starts the analysis subprocess only when a book
actually needs analysis. A single-book request stops the child after the result;
a batch reuses it across books and stops it when idle, waiting, or cancelled.
The child uses its own Grimmory client and database connections; it sends only
progress and the compact result to the web process. If forwarding progress
fails, the supervisor stops the child before accepting another request, so a
previous result cannot be mistaken for the next book's. The web process
invalidates its library-rank and Zipf caches after every attempt, including an
uncertain worker failure that may have occurred after commit. On Linux the child
is also terminated if its parent dies, so queue recovery cannot race an
orphaned writer.
Normal Grimmory browsing does not load NLTK or the analysis modules in the web
process; the Words profile's lazy Wordfreq lookup is the exception and releases
its cached language list after the request.
Do not run multiple replicas or Uvicorn worker processes with this queue. No
Redis/Celery is needed. Batch and item history is retained; there is no
automatic history cleanup.

The companion retains one successful run per Grimmory book ID, enforced by a
database unique key. Replacement, old-run deletion, and the library item
checkpoint occur in one transaction; failed saves roll back to the previous run.
Unreferenced word forms, words, and authors touched by the old run are removed,
while shared rows remain. Historical batch items retain their status but their
run reference is cleared when that run is replaced. The upgrade migration
automatically prunes older results (preferring a complete result, then newest
timestamp and run ID) and unreferenced dictionary records. Back up and verify
the companion database before this upgrade; a downgrade cannot restore deleted
results. The migration must run before the worker starts.

The Database tab has a Controls box for starting library analysis, followed by
a read-only database overview. MariaDB
`information_schema` supplies approximate row counts and table/data/index
allocation for the current companion schema only; allocation is not total disk
usage or reclaimable space. The table list gives each table a short description
and combines data and index sizes into one storage bar, while retaining the
total allocation and its share of the schema total. Summary book and token
totals use retained complete runs; lemma and form totals count stored
vocabulary, including stopwords. The
per-table row counts remain MariaDB estimates, so they need not match the exact
vocabulary totals. Statistics refresh on tab entry, manually, and after a batch
finishes, not on each progress poll. The Library tab's Summary section also shows analyzed-book, lemma, word-form,
and token totals by analysis language with exact grouped counts; the summary
total is the sum of those groups, and missing or unsupported language metadata
uses the normal English fallback. Table previews fetch up to three primary-key-ordered rows
on demand, limit long values at the database, and render them as text. They may
contain private library metadata and vocabulary and are subject to the same
private-network access controls as the rest of the app. A locally generated SVG
shows the ER model; `DATA_MODEL.md` is its source.

Distinctive-word baselines are maintained incrementally in the same transaction
as each saved analysis. The Database tab explains the maintenance-only CLI
command instead of exposing a rebuild control. The CLI rebuild is reserved for
filtering-rule changes, restoring or repairing analysis data without its derived
baseline tables, or repairing stale comparison data; it does not read or
reanalyze EPUBs.

From the production Compose stack, run:

```bash
docker compose exec analysis python -m storage.rebuild_distinctive
```

For the development stack:

```bash
docker compose --env-file .env.dev -f compose.dev.yaml exec analysis-dev python -m storage.rebuild_distinctive
```

The rebuild uses the same MariaDB advisory write lock as analysis saves, so it
can run while the web service is active, but avoid starting it during a library
batch. It does not need the web UI.

API clients can start a batch with `POST /api/library-analysis` and a `mode` of
`new` or `all`, and check progress with `GET /api/library-analysis`. Starting or
cancelling a batch requires the `X-Requested-With: XMLHttpRequest` header.
`POST /api/distinctive/rebuild` starts the derived-data rebuild and
`GET /api/distinctive/rebuild` reports its progress; the POST also requires the
same header. The web UI does not expose or poll these rebuild endpoints.

### Data model

See [DATA_MODEL.md](DATA_MODEL.md) for a Mermaid ER diagram of the implemented
companion database tables and their foreign-key relationships.

- **`library_analysis_batch` / `library_analysis_item` (implemented)**: batch
  mode and status, a unique active key, snapshot counts, per-book state and safe
  errors, and a reference to the saved run. Atomic result/checkpoint commits
  enable retry after interruption without duplicating a committed run.
- **`analysis_run` (implemented)**: UUID, Grimmory book ID, source SHA-256,
  analyzer and lemmatizer versions, language, metadata snapshot, totals, and
  creation timestamp. Each successful individual or library analysis replaces
  the previous run for that book.
- **`analysis_result`**: run ID, result name, and JSON payload. Keep
  heterogeneous results as JSON initially instead of creating a
  table for every analysis output. Store large future artifacts (for example,
  word-cloud images) as files in the app's persistent data directory with a
  database reference.
- **`word`**: one canonical lexeme per language, normalized lemma, and part of
  speech (using an explicit `UNKNOWN` value when POS is unavailable). Enforce a
  unique key across those fields so the same lemma is shared between books.
- **`word_form`**: distinct observed spellings/forms, each linked to its
  canonical `word`; preserve language-appropriate characters and normalize
  consistently without stripping diacritics.
- **`dictionary_source` / `dictionary_entry` (implemented)**: imported
  dictionary sources and their senses. Entries are keyed by language, normalized
  lemma hash, part of speech, and sense rank; they are independent of analysis
  runs and are replaced by the version-gated startup importer. The source row
  keeps the data version, license, attribution URL, entry count, and import
  timestamp.
- **`book_word`**: join table from an analysis run to a `word`, with token count
  and relative frequency. This is the persistent word-to-book link; the run
  identifies the Grimmory book; older run links are removed on reanalysis.
- **`book_word_form`**: per-run counts for observed forms under a lemma, so the
  UI can explain that e.g. *walk*, *walking*, and *walked* contributed to one
  underlying word count.
- **`distinctive_baseline` / `distinctive_baseline_word` (implemented)**: shared
  peer statistics derived from retained runs. A baseline is keyed by language,
  lemmatizer name/version, and filtering-rules version; its word rows store the
  containing-book count and summed per-10,000-word rate. They contain no book
  text and are updated with each saved analysis; the maintenance CLI rebuilds
  them from `book_word_form` when filtering rules change or derived data needs
  repair. The upgrade migration backfills them from stored form counts; it does
  not read or reanalyze EPUBs.
- **`author` / `analysis_run_author`**: preserve Grimmory author IDs when
  available and link them to run-time metadata. When no author ID is supplied,
  keep the fallback identity book-scoped rather than merging names silently.
- **Metadata snapshot**: save the relevant Grimmory metadata with each
  successful run so the result remains understandable if metadata later
  changes. Also fetch current metadata for the UI when available and distinguish
  the live metadata from the run-time snapshot.

Index all lexical tokens, including stopwords; presentation filters may hide
them but must not remove them from the word index. Store language and lemmatizer
name/version with the run; the MATTR result in the run's statistics JSON carries
its window and metric version. Word search should support looking
up a lemma and listing the books/runs where it appears, and opening a book to
see its indexed lemmas and observed forms. Default book lookup to the latest
successful run per Grimmory book.

Use the Grimmory book ID as the external identity, never title/author strings.
For author comparisons, use Grimmory author IDs where provided; do not silently
merge different people based only on equal display names.
Compute a content fingerprint from the downloaded source so a re-run can be
associated with the actual analyzed file. Existing results remain viewable;
the UI can indicate when the current book file differs from the last analyzed
fingerprint. Avoid persisting the original book file unless required by the
parser; temporary downloads/cache belong in the app's own data volume, not in
Grimmory's library mount.

## Web experience

1. **Library view:** search/filter Grimmory books; show cover, title, authors,
   series, and format. Clearly identify unsupported formats. The separate
   Library tab shows language-level vocabulary totals and a language-split Zipf
   word-distribution chart. The Database tab's Controls box analyzes only
   unsaved books or reanalyzes all supported books, with durable progress,
   cancellation, and a paginated failure list.
2. **Book detail:** show selected Grimmory metadata, last analysis status, and
   actions to analyze or open the book in Grimmory.
3. **Analysis view:** show progress/errors and the available statistics,
   frequency, Zipf, and chapter panels using the saved result for the selected
   run. Statistics include the lemma MATTR score, or a short-book/reanalysis
   note when it is unavailable, and the word-rarity rare share with an unknown
   share note and a reanalysis note for older analyses. The Zipf panel can
   overlay the same-language library curve and reports fitted α/R² readouts. The
   word cloud can be limited to bundled-dictionary lemmas, and the Top 100 table
   marks words without an entry.
4. **Book rankings (implemented):** rank the latest saved statistics with inline
   comparison bars, filters, and links back to available books. MATTR is a
   selectable metric with its window and comparability caveats stated, and
   word rarity is selectable with its threshold, unknown-word handling, and
   reference-version caveats stated.
5. **Word index (implemented):** search lemmas/forms and imported dictionary
   lemmas, view counts and variants, and navigate from a word to the Grimmory
   books in which it appears (and back). A dictionary lemma with no book
   occurrences opens a definition-only profile. Each analyzed word gets a
   library Zipf marker, per-million per-book Zipf frequencies, forms, parts of
   speech, a distinctive-book breakdown, and a Definitions card with bundled
   dictionary senses, examples, synonyms, source, and license.
6. **Author comparison:** select authors and compare lemma-based MATTR with the
   window size, language, eligible book count, and per-book scores visible.
7. **Analysis provenance:** show the retained run's timestamp, analyzer/model
   version, and whether it matches the current source file. Previous runs are
   not retained.
8. **Database (implemented):** show the companion database overview, table
   previews, and the data-model diagram in a dedicated tab.

The static UI and FastAPI avoid a second frontend build stack. The Grimmory
library selector and result panels load current metadata and persisted analysis
data. The single-origin deployment does not enable wildcard CORS.

## Deployment and configuration

Add an `analysis` service to the existing Grimmory Compose project. It should:

- Join the same internal Compose network as `grimmory` and `mariadb`.
- Connect to Grimmory by its Compose service name, not a public URL.
- Use a separate database/schema and separate credentials from Grimmory.
- Mount only its own persistent app-data directory (temporary downloads,
  optional cache, and language model data); do not mount Grimmory's books
  read/write.
- Start after MariaDB is healthy, and use a health check and restart policy.
- Before starting Uvicorn, run `storage.bootstrap` in the analysis container.
  It receives `ANALYSIS_DB_ADMIN_URL` to create/reconcile only the
  `grimmory_book_analysis` database and its dedicated account, then applies
  Alembic migrations using `ANALYSIS_DATABASE_URL`. Startup must stop if
  bootstrap fails and must never generate or write `.env` values.
- Bootstrap is safe to repeat, but migrations may change or remove data; back
  up the companion schema before upgrades.
- The admin URL is present in the analysis container's Docker configuration
  metadata, where Docker administrators can inspect it. The entrypoint unsets
  it before starting Uvicorn, so the web-server process does not inherit it.
- Listen on the container interface and bind the published UI port to loopback
  by default. For remote access, use a private interface and restrict access to
  trusted clients with a firewall or private VPN; do not expose the app publicly.

Configuration should include the Grimmory base URL and API user credentials,
the analysis database URL, a separate bootstrap-admin URL used at container
startup, data directory, language-model data directory, and log level. Keep
access to the host `.env` and Docker administration restricted.
Provide `.env.example` with names and safe placeholders only. Do not commit
real tokens, passwords, library paths, or database dumps.

### Releases

GitHub Actions publishes the container image when a GitHub release is
published. The workflow verifies that the release tag matches the version in
`pyproject.toml`, builds for `linux/amd64`, and pushes the image to
`ghcr.io/llego/book-analysis-for-grimmory`. It publishes the exact version
(for example `0.2.1`), the major/minor tag (`0.2`), and `latest` for
non-prereleases. Production pins the exact version and never deploys `latest`.

To cut a release:

1. Update `version` in `pyproject.toml`, commit, and merge to `master`.
2. Tag the commit and push the tag: `git tag v0.2.1 && git push origin v0.2.1`.
3. Publish a GitHub release for that tag.
4. After the first publish, set the GHCR package visibility to **Public**.
   GHCR packages start private; public visibility allows pulls without logging
   in.

The image uses the same locked application dependencies from `uv.lock`, and
dev-only tooling stays out of the runtime image.

## Development environment

Run the development app with `compose.dev.yaml`: a separate reload-enabled
companion uses a dedicated MariaDB container and persistent volume, while
accessing Grimmory only through its read-only API. It never mounts the Grimmory
library and saves analyses only in the development database. Mount source
directories read-only and keep development credentials in an untracked `.env.dev`.
The database has no published host port, and the UI binds to loopback by default;
remote access must use a private interface restricted to trusted clients. Never
point development at the deployed analysis database or expose the UI publicly.

Copy `.env.dev.example` to `.env.dev`, restrict access to it, and set
`GRIMMORY_DEV_BASE_URL` to an API URL reachable from the development container.
Generate different values for `ANALYSIS_DEV_DB_ROOT_PASSWORD` and
`ANALYSIS_DEV_DB_PASSWORD`, and set `ANALYSIS_DEV_UID` and `ANALYSIS_DEV_GID`
to the checkout owner's IDs (`id -u` and `id -g`). The `GRIMMORY_DEV_USERNAME`
account must already exist in Grimmory with local password login, access to the
libraries to analyze, and download permission; see the README's reader-account
instructions. The example URL uses `host.docker.internal`; it cannot reach a
Grimmory service bound only to the host's loopback interface. Optionally set
`GRIMMORY_DEV_PUBLIC_URL`.

The development UI binds to `127.0.0.1:8456` by default. For headless remote
development, set `ANALYSIS_DEV_BIND_ADDRESS` to a private host interface and
restrict the port with the host firewall or a VPN; do not expose it publicly.

Start the stack with:

```bash
docker compose --env-file .env.dev -f compose.dev.yaml up -d --build --wait
```

Open `http://localhost:8456/` on the host, or use the configured private
address. Stopping the stack does not remove its database volume; do not remove
the volume unless development analysis data should be deleted. The production
container and database are not modified by this stack.

Use the `flake.nix` development shell and `uv` for host-side tests. The shell
provides the Python version pinned in `.python-version` and tooling; `uv.lock`
remains the source of truth for Python packages. Provision linguistic resources
in the application image. Changes in mounted Python packages reload in the
development container; static-file changes appear after a browser refresh.
Dependency and other unmounted-file changes require an image rebuild, and
migration changes require a restart to run bootstrap:

```bash
docker compose --env-file .env.dev -f compose.dev.yaml restart analysis-dev
```

Run tests on the host with:

```bash
nix develop
uv sync --locked
uv run python -m nltk.downloader -d "$NLTK_DATA" averaged_perceptron_tagger_eng english_wordnet punkt_tab
uv run pytest tests/ -v
```

The NLTK download requires network access and can be skipped once the data is
present. The development image also builds and imports the bundled dictionary
seed; the importer is version-gated, so ordinary restarts do not repeat it.
Parser and import tests use small fixture dumps and do not need network access.
To inspect or rebuild the real seed, use `scripts/build_dictionaries.py` and
`docs/dictionaries.md`; the raw dumps belong in a temporary directory, not the
repository or a data volume. The x86_64 Linux dev shell includes headless Chromium. With the
development server running on its default loopback address, capture the library
screen with:

```bash
uv run python scripts/capture_ui.py --url http://127.0.0.1:8456/ --output "$HOME/grimmory-library.png"
```

Replace `BOOK_ID` with a Grimmory book ID to capture analysis results too. This
downloads and analyzes that book read-only; results are saved in the companion
database:

```bash
uv run python scripts/capture_ui.py --url http://127.0.0.1:8456/ --output "$HOME/grimmory-book.png" --book-id BOOK_ID
```

Screenshots may contain private book metadata and analysis output; do not attach
them to public issues.

## Operational and security requirements

- All Grimmory and database credentials stay server-side and are redacted from
  logs/errors.
- The companion uses read-only Grimmory operations; it never modifies metadata
  or changes the library. Do not implement metadata write endpoints.
- The Grimmory database user is not reused. The analysis database user cannot
  access Grimmory's schema.
- Bound download size and request timeouts; validate file type and clean up
  temporary files. Reject encrypted EPUBs and do not accept arbitrary
  filesystem paths from the UI.
- Return useful messages for network/auth/unsupported-format failures without
  exposing secrets or stack traces to the browser.
- Treat book content and stored excerpts as private library data; keep data on
  the local stack and make retention/clear-history behavior explicit.
- Word definitions are bundled and imported locally. Do not replace them with a
  runtime dictionary API that sends library vocabulary off the host. Keep the
  Open English WordNet attribution, Princeton WordNet notice, and Wiktionary
  CC BY-SA attribution with any generated seed or database dump.

## First implementation milestones

1. [x] Add Nix dev shell and establish the baseline test command.
2. [x] Implement the Grimmory API adapter, book endpoints, bounded download,
   and unencrypted EPUB validation with mocked tests. Live verification against
   the installed version is still pending.
3. [x] Add the separate MariaDB analysis schema, Alembic migrations, persisted
   completed runs/results, author links, and full normalized word, form, and
   per-run book-word tables. Persistent library batches were added subsequently.
4. [x] Add Finnish/Swedish lemmatization with a pinned offline dictionary and
   fixture tests for inflected forms; preserve surface forms and expose grouped
   lemma frequencies.
5. [x] Add word lookup/link endpoints and the persistent single-worker library
   analysis flow; individual book analysis remains synchronous.
6. [x] Replace the prototype selector with a Grimmory library UI and display
   metadata with saved analysis results. Add word and author views after the
   index and comparison endpoints are implemented.
7. [x] Add the companion and one-shot database bootstrap services to the stack
   Compose file, with an app-only DB URL and an initializer-only admin secret.
   Private-network firewall setup and operational deployment verification
   remain.
8. [x] Add book-level lemma MATTR to saved statistics, the analysis view, and the
   Book rankings. Author-level MATTR comparison remains future work.
9. [x] Bundle monolingual definitions for English, Swedish, and Finnish, import
   them into the companion schema at startup, and show them on the Words tab.

## References

- [Grimmory API overview](https://grimmory.org/api/) — current docs describe the
  API as unstable.
- [Get all books](https://grimmory.org/api/operations/getbooks_1/)
- [Get a book by ID](https://grimmory.org/api/operations/getbook_2/)
- [Download a book](https://grimmory.org/api/operations/downloadbook_2/)
- [Login user](https://grimmory.org/api/operations/loginuser/)
- [Refresh JWT token](https://grimmory.org/api/operations/refreshtoken/)
- [Grimmory GitHub repository](https://github.com/grimmory-tools/grimmory)
- [NixOS package info: Python 3.13 and uv](https://search.nixos.org/packages)
