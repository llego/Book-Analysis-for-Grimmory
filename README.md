# Grimmory Book Analysis Companion

A self-hosted companion app for analyzing books from a Grimmory library. The
target is unencrypted EPUB analysis, with persistent results, Grimmory metadata,
a cross-book lemma index, and author comparisons using MATTR.

The first Grimmory vertical slice is implemented: browse books, inspect their
metadata, and analyze unencrypted EPUBs. Here, **tokenization** means splitting
book text into individual word units (“tokens”) so they can be counted and
analyzed. The Unicode-aware tokenizer keeps letters such as å, ä, and ö within
words and normalizes equivalent Unicode spellings. Grimmory's language code
(`en`, `fi`, or `sv`) selects the stopword list. **Stopwords** are common
grammatical words—such as “the,” “och,” or “ja”—that appear frequently but
usually say little about a book's subject. They are excluded from the frequent
word list by default, but still count toward total word counts. Results are
saved in the companion database. For Swedish and Finnish, Simplemma 2.0.0 maps
recognized inflections to lemmas using dictionaries bundled with the package;
it needs no model download at runtime. The frequency table retains observed
word forms in a smaller variants column while ranking by lemma and combining
their counts; the top-terms chart also groups forms by lemma. Unknown forms fall
back to their normalized surface spelling. English keeps its existing
WordNet-based lemmatization and surface-word table. Completed analysis results
and the full per-book word/lemma counts are saved in the companion's separate
MariaDB database; the original EPUB and full text are not retained. Cross-book
and author comparisons remain future work. See [DESIGN.md](DESIGN.md) for scope
and architecture.

## Development

Enter the Nix development shell, install the locked Python dependencies, and
configure `.env` from `.env.example`. For direct development outside Docker,
create the separate `grimmory_book_analyzer` database and a dedicated account on
the existing MariaDB server; grant that account access only to this database
(do not reuse Grimmory's database account). For example, run the following as a
MariaDB administrator, replacing the placeholder with a generated secret:

```sql
CREATE DATABASE grimmory_book_analyzer
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'analysis_app'@'%' IDENTIFIED BY 'REPLACE_WITH_A_GENERATED_SECRET';
GRANT ALL PRIVILEGES ON grimmory_book_analyzer.* TO 'analysis_app'@'%';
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

The Grimmory Compose stack includes a one-shot `analysis-db-init` service. When
the stack starts, it waits for MariaDB to become healthy, ensures the
`grimmory_book_analyzer` database and dedicated app account exist, then applies
pending Alembic migrations before the web container starts. It is safe to run
again: it does not drop existing data. The app account/password come from the
manually configured `ANALYSIS_DATABASE_URL`; startup never writes or generates
`.env` values.

The initializer needs a separate MariaDB administrator URL in a Docker secret
file (default path beside the Compose file:
`secrets/analysis-db-admin-url`). The account must be able to connect from the
Compose network, create a database and user, and grant access to that database.
Only the one-shot initializer receives this secret; the web app receives only
the restricted analysis account. Do not use Grimmory's application account.
The file contains a URL such as
`mysql+pymysql://db_admin:URL_ENCODED_ADMIN_PASSWORD@mariadb:3306/mysql`;
URL-encode special characters and restrict the file to the deployment
administrator (for example, mode `0600`).

Before starting the stack, set `ANALYSIS_DATABASE_URL` in the stack's `.env` and
create the admin URL secret file with restrictive permissions. Then start the
services with `docker compose up -d --build analysis`. The UI port binds to
loopback by default; set `ANALYSIS_BIND_ADDRESS` to the host's Tailnet IP if you
want remote Tailnet access, and keep it restricted by the host firewall.

Open `http://<server-hostname-or-tailnet-name>:8455` from a trusted device. For
example, the development instance on crisuflix is at
`http://crisuflix.tailnet.cri.su:8455/`. Do not expose this development server
publicly.

The Grimmory integration uses its REST API from the backend. The account should
have only the library and download access needed for analysis. No credentials
are sent to the browser. The app does not write to Grimmory. Analysis results
and full lexical counts are stored only in the companion's separate database;
downloaded EPUBs are held only in memory except for a short-lived temporary file
required by the EPUB parser.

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
- Use a dedicated MariaDB account with grants limited to `grimmory_book_analyzer`.
- Keep credentials out of tracked files.

## License

MIT
