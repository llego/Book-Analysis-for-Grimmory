# Grimmory Book Analysis Companion

A self-hosted, read-only companion for exploring unencrypted EPUBs from a
Grimmory library.

## What it does

- **Browse books:** choose a book and view its cover and Grimmory details,
  including author, series, language, and reading progress. When configured,
  the title and available author names link to their Grimmory pages.
- **Analyze books:** run analysis on unencrypted EPUBs and see progress while
  results are saved.
- **Explore results:** view book statistics, sentence and chapter lengths, a
  word cloud, and a scrollable **Top 100 words** table. Hover over a histogram
  bar to see that lemma's occurrences per 10,000 words.
- **Compare books:** rank the latest saved analysis of each book with inline
  bars by word count, unique words, sentences, chapters, median sentence length,
  or estimated reading time. Filter by title, author, or analysis language. The
  list uses saved metadata snapshots and can include books no longer in Grimmory.
- **Share views:** individual books have URLs such as `/books/17`. The `/compare`
  URL includes the current search, language, metric, and sort order when set;
  for example, `/compare?language=fi&metric=unique_words&order=ascending`.
  Opening a link loads saved results and never starts a new analysis. URLs can
  appear in browser history or proxy logs, including any search text.
- **Group inflections:** rank words by lemma and show the observed forms that
  contribute to each count—for example, *go*, *went*, and *gone* under *go*.
- **Find distinctive words:** switch the word cloud to highlight lemmas used
  unusually often in the selected book. A star marks them in the Top 100 table.
  This comparison needs at least three other analyzed books with the same
  language and lemmatizer; a term must occur at least five times in this book
  and have at least twice the peer books' average rate, with a small adjustment
  for rare terms.
- **Handle languages:** English uses WordNet; Swedish and Finnish use the
  bundled Simplemma 2.0.0 dictionaries. Grimmory's `en`, `fi`, or `sv` language
  code selects the stopword list. Common grammatical words are hidden from
  frequent-word results by default but still count toward the book's total.
- **Keep analysis data separate:** completed results and full per-book word and
  form counts are stored in the companion's own MariaDB database. The original
  EPUB and full text are not retained, and the companion never changes Grimmory.

Full cross-book word search and author comparisons using MATTR are planned, not
yet available. See [DESIGN.md](DESIGN.md) for scope and architecture, and
[DATA_MODEL.md](DATA_MODEL.md) for the database ER diagram and worked example.

## Development

Enter the Nix development shell, install the locked Python dependencies, and
configure `.env` from `.env.example`. For direct development outside Docker,
create the separate `grimmory_book_analysis` database and a dedicated account on
the existing MariaDB server; grant that account access only to this database
(do not reuse Grimmory's database account). For example, run the following as a
MariaDB administrator, replacing the placeholder with a generated secret:

```sql
CREATE DATABASE grimmory_book_analysis
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'analysis_app'@'%' IDENTIFIED BY 'REPLACE_WITH_A_GENERATED_SECRET';
GRANT ALL PRIVILEGES ON grimmory_book_analysis.* TO 'analysis_app'@'%';
```

Put the dedicated account's URL in the untracked `.env`, then run the migration
and start the web UI:

```bash
nix develop
uv sync
set -a
source .env
set +a
uv run alembic upgrade head
uv run main.py --server --host 0.0.0.0 --port 8455
```

The example URL uses `mariadb`, which resolves inside the Grimmory Compose
network. When running the app directly on the host for development, configure
the URL with a MariaDB address reachable from the host. URL-encode special
characters in the database username or password.

## Container startup and database provisioning

[`compose.example.yaml`](compose.example.yaml) is a standalone example that
includes MariaDB, the Grimmory container, and the analysis companion. It keeps
MariaDB private to the Compose network and binds both web ports to loopback by
default. It is a reference deployment; do not run it alongside another stack
using the same host ports or data directories.

Copy `.env.example` to `.env`, replace every placeholder, set
`GRIMMORY_BOOKS_DIR` to the host's Grimmory library path, and ensure the
`analysis-reader` account exists in Grimmory with the library/download access
needed by the companion. For this standalone example, keep the root password
in `ANALYSIS_DB_ADMIN_URL` synchronized with `MYSQL_ROOT_PASSWORD`.

The analysis container does not mount Grimmory's library. Before starting
Uvicorn, its entrypoint runs `storage.bootstrap`: it creates or reconciles the
`grimmory_book_analysis` database and restricted app account, then applies
pending Alembic migrations. This runs on each container start, is safe to repeat,
and does not drop existing data. If bootstrap fails, the web server does not
start. The app account and password come from `ANALYSIS_DATABASE_URL`; startup
never writes or generates `.env` values.

Set `ANALYSIS_DB_ADMIN_URL` in the stack's `.env` to a separate MariaDB
administrator URL, for example
`mysql+pymysql://db_admin:URL_ENCODED_ADMIN_PASSWORD@mariadb:3306/mysql`. This
account must connect from the Compose network, create a database and user, and
grant access to that database. This must be different from the restricted
account in `ANALYSIS_DATABASE_URL`; do not use Grimmory's application account.
URL-encode special characters in the password. The admin URL is passed to the
analysis container for bootstrap and is visible in its Docker configuration
metadata to Docker administrators. The entrypoint unsets it before starting
Uvicorn, so the web-server process does not inherit it. Restrict access to the
host `.env` and Docker accordingly.

Set both `ANALYSIS_DATABASE_URL` and `ANALYSIS_DB_ADMIN_URL` in `.env`, then
start the standalone example with:

```bash
docker compose -f compose.example.yaml up -d --build
```

On an existing stack, rebuild/restart the analysis service with
`docker compose up -d --build analysis`. The UI port binds to loopback by
default. On crisuflix, `ANALYSIS_BIND_ADDRESS` is set to its Tailnet IP so
Traefik-Kop can reach the app; Traefik publishes
`https://book-analysis.vpn.cri.su` with the `tailnet-only` middleware. Keep the
host port bound only to the Tailnet interface.

Open `https://book-analysis.vpn.cri.su` from a Tailnet device. Direct access to
port 8455 is also available at
`http://crisuflix.tailnet.cri.su:8455/`. Do not expose the app publicly.

The Grimmory integration uses its REST API from the backend. The account should
have only the library and download access needed for analysis. No credentials
are sent to the browser. The app does not write to Grimmory. Analysis results
and full lexical counts are stored only in the companion's separate database;
downloaded EPUBs are held only in memory except for a short-lived temporary file
required by the EPUB parser.

Optionally set `GRIMMORY_PUBLIC_URL` to the browser-accessible Grimmory base URL,
for example `https://grimmory.example.com`, to link book titles and author names
to Grimmory.
This must be an HTTP(S) URL without credentials, a query, or a fragment, and is
separate from the internal `GRIMMORY_BASE_URL` used for API requests. If it is
unset or invalid, names and titles remain plain text. Author names also remain
plain text when Grimmory's author directory is unavailable or the name cannot be
matched uniquely. When adding this to an existing
Compose stack, pass `GRIMMORY_PUBLIC_URL` into the `analysis` service's
environment as shown in `compose.example.yaml`; setting it in the stack's `.env`
alone does not pass it to the container.

Run tests with:

```bash
uv run pytest tests/ -v
```

## Visual UI checks

The dev shell includes headless Chromium and the `capture_ui.py` helper saves a
browser screenshot under `/tmp/opencode`. To capture the library screen, start
the server with `.env` loaded and run:

```bash
uv run python scripts/capture_ui.py
```

To capture analysis results too, pass a Grimmory book ID. This downloads and
analyzes that book read-only; results are saved in the companion database:

```bash
uv run python scripts/capture_ui.py --book-id <book-id>
```

Screenshots can be read locally during UI review and may contain private book
metadata and analysis output; do not attach them to public issues.

## Project constraints

- Grimmory integration is read-only; never modify its metadata or library.
- Store companion data separately from Grimmory's database schema.
- Use a dedicated MariaDB account with grants limited to `grimmory_book_analysis`.
- Keep credentials out of tracked files.

## License

MIT
