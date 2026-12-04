# Grimmory Book Analysis Companion

**Status:** In progress — first Grimmory vertical slice implemented
**Date:** 2026-12-02
**Working name:** Grimmory Book Analysis Companion

## Purpose

Build a self-hosted companion to Grimmory that lets a user choose a book in their
Grimmory library, run the analysis capabilities in this repository, and view
those results alongside Grimmory's book metadata. The companion runs as another
service in `/mnt/illby/docker/stacks/grimmory` and keeps its own persistent
analysis data.

### Current implementation

The first slice is a synchronous, read-only flow: the FastAPI backend lists and
retrieves books through Grimmory's REST API, including normalized reading status
and EPUB/PDF progress, downloads a selected EPUB with a bounded response size,
rejects encrypted or invalid EPUB packages, and returns basic statistics,
chapter word counts, sentence-length distributions, and word frequencies
alongside Grimmory metadata. JWT login and one-time
refresh/retry are handled server-side. The UI is now Grimmory-based. Completed
analysis runs, summary results, and full per-book lexical counts are persisted
in the companion-owned MariaDB schema. Analysis is still synchronous; the job
worker, cross-book lookup endpoints, and MATTR remain future work. The parser
uses a short-lived temporary file; no Grimmory metadata or library file is
changed. Analysis uses NFC-normalized Unicode tokenization
and English, Swedish, or Finnish stopwords selected from Grimmory's `en`, `fi`,
or `sv` language code. Swedish and Finnish use pinned Simplemma 2.0.0 dictionaries
for lemmas; surface-form frequencies are preserved and an additional grouped
lemma frequency list is returned for English, Swedish, and Finnish. English
continues to use NLTK/WordNet.
Language-aware POS tagging remains future work.

The synchronous analysis endpoint exposes short-lived, in-memory progress for
the UI: it remains indeterminate during download and analysis, then reports
database batch progress while saving. It reports completion only after the
transaction commits. This is user feedback, not durable job state; persistent
job tracking remains future work.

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

The word cloud has an initially-off “Distinctive to this book” switch; the Top
100 table marks qualifying lemmas with a star in the lemma column. Distinctive
terms are compared with the latest analysis of each other book using the same
language and lemmatizer version. The peer baseline is the equal-weight mean of
per-book rates per 10,000 words; a term needs at least five occurrences in the
selected book and a smoothed rate at least twice the peer mean. Comparison is
available when at least three compatible peer books have been analyzed.

The Compare books tab ranks saved statistics with inline comparison bars without
reanalyzing books. It selects the latest saved run for each Grimmory book ID
(breaking timestamp ties by run ID, as in the individual view), and offers
search, analysis-language, metric, and sort-order controls. The API returns
compact statistics and metadata snapshots, not full lexical payloads. The
comparison query reads only the needed run fields and the statistics JSON
object, avoiding full analysis payloads and metadata snapshots. Snapshots can
include books no longer available from Grimmory; only books in the current
library can be opened in the individual view. Unique-word counts depend on book
length and language and are not presented as length-adjusted diversity scores.

The web UI uses explicit paths for book views (`/books/{id}`) and comparison
(`/compare`), with `/` and `/books` as entry points. Comparison search, language,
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
clear explanation; do not attempt to decrypt them. Books in other formats remain
visible in the library but cannot be analyzed. Do not silently fall back to
plain text or treat another binary format as EPUB. Validate the downloaded file
type and EPUB package before parsing, and make encryption detection part of the
parser's tested input validation.

### Language-aware lemmatization and lexical diversity

Unicode-aware tokenization and language-specific stopword filtering for English,
Swedish, and Finnish are implemented for the current statistics and frequency
analysis. Missing or unsupported language metadata falls back to English.
Swedish and Finnish lemmatization uses pinned Simplemma 2.0.0, whose dictionaries
are included with the package and require no runtime model downloads. The
frequency result preserves each surface form with its lemma and also provides
grouped lemma counts with the observed forms. Unknown words retain their
normalized surface spelling. English continues to use the existing WordNet
lemmatizer.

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

For author comparisons, calculate lemma-based MATTR using a fixed sliding
window (default 500 tokens). Calculate each book's score independently, then
show an equal-weight mean across the author's eligible analyzed books, along
with the per-book scores and book count. This avoids comparing raw unique-word
counts and prevents a single long book from dominating an author's summary.
Use the same window and language/model for all authors in a comparison; books
shorter than the selected window are flagged and excluded from that comparison
by default. Surface-form MATTR may be offered as a secondary metric so
inflectional variety is not hidden by lemmatization.

## Architecture

The diagram below describes the **target persisted architecture**, not the
current synchronous slice.

```text
Browser
  │ same-origin UI and JSON requests
  ▼
FastAPI companion service ─── Grimmory REST API
  │                            (metadata, file download, JWT auth)
  ├── analysis engine
  ├── persistent job worker
  └── SQLAlchemy ───────────── MariaDB / grimmory_book_analysis schema
```

Keep one deployable application service for the first release. Its modules
should have clear boundaries:

- **Grimmory client:** authentication, listing/searching books, book details,
  covers/links, and supported file downloads.
- **Book/source service:** maps Grimmory IDs and file details to the existing
  parser's input format and computes an input fingerprint.
- **Analysis service:** invokes `EbookAnalysisEngine` and translates its
  results into persistable results, including the language-aware lexical index.
- **Lexicon service:** resolves normalized lemmas and observed forms, and
  provides word-to-book and book-to-word lookups across completed runs.
- **Author comparison service:** groups books by Grimmory author identity and
  calculates comparable MATTR summaries from persisted per-book results.
- **Persistence/job service:** records requested work, status, timestamps,
  errors, analysis version, and results.
- **FastAPI/UI:** exposes same-origin endpoints and the book selection/results
  screens. Keep credentials and database access on the server.

### Analysis flow

1. The UI loads books from the companion API, which in turn calls Grimmory.
2. The user selects a supported book and starts analysis.
3. The companion creates a database job and returns its ID immediately.
4. A single background worker downloads the selected book through Grimmory,
   verifies that it is an unencrypted EPUB, hashes the content, parses it,
   determines/uses the analysis language, and runs the analysis suite.
5. The worker stores a successful result, upserts lemma and surface-form rows,
   links those rows to the analysis run, or stores a sanitized error and marks
   the job complete/failed. The UI polls job status and then loads saved data.

A database-backed job record makes status and completed results survive a web
request ending or an app restart. For the initial single-instance deployment,
one worker is sufficient; do not add Redis/Celery until real concurrency needs
justify it. On startup, recover queued jobs and mark interrupted `running` jobs
as failed/retryable. Limit the worker to one analysis at a time to control CPU
and memory use.

### Data model

See [DATA_MODEL.md](DATA_MODEL.md) for a Mermaid ER diagram of the implemented
companion database tables and their foreign-key relationships.

- **`analysis_job` (future queued flow)**: UUID, Grimmory book ID, selected file ID when available,
  status (`queued`, `running`, `succeeded`, `failed`), requested/started/
  finished timestamps, error summary, input SHA-256, and analyzer version.
- **`analysis_run` (implemented)**: UUID, Grimmory book ID, source SHA-256,
  analyzer and lemmatizer versions, language, metadata snapshot, totals, and
  creation timestamp. Each successful synchronous analysis creates a new run.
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
- **`book_word`**: join table from an analysis run to a `word`, with token count
  and relative frequency. This is the persistent word-to-book link; the run
  identifies the Grimmory book and preserves history when a book is reanalyzed.
- **`book_word_form`**: per-run counts for observed forms under a lemma, so the
  UI can explain that e.g. *walk*, *walking*, and *walked* contributed to one
  underlying word count.
- **`author` / `analysis_run_author`**: preserve Grimmory author IDs when
  available and link them to run-time metadata. When no author ID is supplied,
  keep the fallback identity book-scoped rather than merging names silently.
- **Metadata snapshot**: save the relevant Grimmory metadata with each
  successful run so the result remains understandable if metadata later
  changes. Also fetch current metadata for the UI when available and distinguish
  the live metadata from the run-time snapshot.

Index all lexical tokens, including stopwords; presentation filters may hide
them but must not remove them from the lexicon. Store language, lemmatizer
name/version, and MATTR window with the run. Word search should support looking
up a lemma and listing the books/runs where it appears, and opening a book to
see its indexed lemmas and observed forms. Default book lookup to the latest
successful run per Grimmory book while retaining historical run links.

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
   series, and format. Clearly identify unsupported formats.
2. **Book detail:** show selected Grimmory metadata, last analysis status, and
   actions to analyze or open the book in Grimmory.
3. **Analysis view:** show progress/errors and the available statistics,
   frequency and chapter panels using the saved result for the selected run.
4. **Compare books (implemented):** rank the latest saved statistics with inline
   comparison bars, filters, and links back to available books.
5. **Word index:** search lemmas/forms, view counts and variants, and navigate
   from a word to the Grimmory books in which it appears (and back).
6. **Author comparison:** select authors and compare lemma-based MATTR with the
   window size, language, eligible book count, and per-book scores visible.
7. **History:** show previous runs, timestamps, analyzer/model version, and
   whether the run matches the current source file.

Keep the existing static UI and FastAPI initially; this avoids introducing a
second frontend build stack. Replace the Gutenberg catalog/ID controls with a
Grimmory library selector, and adapt current result panels to load persisted
analysis data. Remove wildcard CORS for the single-origin deployment.

## Deployment and configuration

Add an `analysis` service to the existing Compose project in
`/mnt/illby/docker/stacks/grimmory`. It should:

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
- The admin URL is present in the analysis container's Docker configuration
  metadata, where Docker administrators can inspect it. The entrypoint unsets
  it before starting Uvicorn, so the web-server process does not inherit it.
- Listen on the container interface and publish the UI through VPS Traefik at
  `https://book-analysis.vpn.cri.su`. Use Traefik-Kop and the
  `tailnet-only@file` middleware so the route is available only to Tailnet
  clients. Bind the host port only to crisuflix's Tailnet IP; do not add a LAN
  firewall opening or expose the app publicly. Direct Tailnet access is also
  available at `http://crisuflix.tailnet.cri.su:8455/`.

Configuration should include the Grimmory base URL and API user credentials,
the analysis database URL, a separate bootstrap-admin URL used at container
startup, data directory, language-model data directory, and log level. Keep
access to the host `.env` and Docker administration restricted.
Provide `.env.example` with names and safe placeholders only. Do not commit
real tokens, passwords, library paths, or database dumps.

## Development environment

Use a `flake.nix` development shell for `nix develop`, providing the Python
version pinned in `.python-version` (currently 3.13), `uv`, and the system tools
needed to build/test the existing scientific Python
dependencies and language models. Keep `uv` and the checked-in `uv.lock` as the
source of truth for Python packages; Nix supplies the interpreter/tooling and
reproducible system environment. Development should cover dependency sync,
tests, model provisioning, and local server startup without requiring Docker.
Because development runs on a headless server, the app must be startable with
`--host 0.0.0.0` and a configurable port (for example,
`uv run main.py --server --host 0.0.0.0 --port 8455`). The developer can then
open `http://crisuflix.tailnet.cri.su:8455/` over the Tailnet. Do not bind the
host port only to loopback; a separate LAN firewall opening is not required for
the current Tailnet access path.

Configure required linguistic models in known data paths and avoid an
undocumented network download during normal startup; provision pinned models
explicitly for development and the container image/runtime.

For deployment, build a versioned container image from the same Python project
and use the same locked application dependencies. Keep dev-only tooling out of
the runtime image.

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

## First implementation milestones

1. [x] Add Nix dev shell and establish the baseline test command.
2. [x] Implement the Grimmory API adapter, book endpoints, bounded download,
   and unencrypted EPUB validation with mocked tests. Live verification against
   the installed version is still pending.
3. [x] Add the separate MariaDB analysis schema, Alembic migrations, persisted
   completed runs/results, author links, and full normalized word, form, and
   per-run book-word tables. Persisting queued jobs remains future work.
4. [x] Add Finnish/Swedish lemmatization with a pinned offline dictionary and
   fixture tests for inflected forms; preserve surface forms and expose grouped
   lemma frequencies.
5. Add the persistent single-worker analysis flow, word lookup/link endpoints,
   and MATTR author-comparison endpoints.
6. [x] Replace the prototype selector with a Grimmory library UI and display
   metadata with saved analysis results. Add word and author views after the
   index and comparison endpoints are implemented.
7. [x] Add the companion and one-shot database bootstrap services to the stack
   Compose file, with an app-only DB URL and an initializer-only admin secret.
   Tailnet firewall setup, backup/restore notes, and operational deployment
   verification remain.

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
