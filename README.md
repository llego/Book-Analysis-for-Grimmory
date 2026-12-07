# Grimmory Book Analysis Companion

A self-hosted, read-only fork of the [Gutenberg corpus analysis app](https://github.com/nichsedge/gutenberg), adapted to explore EPUBs from a [Grimmory](https://grimmory.org) library. It reads books through Grimmory's REST API and stores results in its own MariaDB schema. It never changes Grimmory metadata, library files, or Grimmory's database.

## What it does

Understand and compare the vocabulary and structure of your library. The app analyzes unencrypted EPUBs by:

- **Measuring structure:** counting words, unique words, sentences, and chapters; charting sentence and chapter lengths; and estimating reading time at 200 words per minute.
- **Analyzing vocabulary:** grouping inflected words by their base form (lemma). English uses WordNet; Finnish and Swedish use Simplemma, selected from Grimmory's language metadata. Common stopwords are hidden from frequency.
- **Measuring vocabulary diversity:** scoring each book with lemma-based MATTR over a fixed 500-token moving window, including stopwords. Books shorter than the window are left unscored, and scores are comparable only within the same language and lemmatizer version.
- **Finding distinctive words:** comparing lemma frequencies per million words with other analyzed books using the same language and lemmatizer version. Words occurring at least five times are highlighted when their smoothed rate is at least twice the smoothed peer average.
- **Plotting lemma distributions:** charting Zipf's-law rank-frequency curves for a selected book and for the whole library by analysis language.
- **Looking up saved words:** searching lemmas and observed forms across books, viewing a word's library Zipf rank and the books where it is distinctive.

Browse books with Grimmory metadata, explore a word cloud and the top 100 lemmas with their forms, and filter and sort saved book statistics.

Lemma-based MATTR vocabulary diversity is implemented. Word-rarity (rare-word share) is specified in [DESIGN.md](DESIGN.md) but is not yet implemented. Analyses saved before MATTR was added need reanalysis because token order is not retained. Zipf charts need no reanalysis because they are built from saved lemma counts.

Analysis results and word/form counts are stored in the companion's own MariaDB database, which can run on the same server or container as Grimmory's database. EPUBs and full text are not retained after analysis. See [DESIGN.md](DESIGN.md) for scope and architecture and [DATA_MODEL.md](DATA_MODEL.md) for the database model.

Book analyses run in an on-demand subprocess, which exits after an individual
analysis or when a library batch becomes idle. Saved results can be browsed
without keeping the analysis models loaded. A batch reuses the process across
books, and its progress and completed results remain in the companion database.

The inherited Gutenberg API and CLI are no longer available. Existing companion
analyses are unaffected; old Gutenberg cache files are not deleted.

## Requirements

- Docker Engine with BuildKit enabled and Compose v2.
- An existing Grimmory installation running in Docker Compose, with a MariaDB database the companion can reach.
- A Grimmory account with library and download access. A dedicated read-only account is recommended.
- MariaDB administrator credentials that can create the `grimmory_book_analysis` database and its user.
- No need to mount your book library into the analysis container.

## Deploy with Docker Compose

The companion runs as an additional service in your existing Grimmory Compose project. It does not modify Grimmory or its database.

### 1. Clone this repository

The checkout is used for the image build and as a reference for the service definition.

```bash
git clone git@github.com:llego/Book-Analysis-for-Grimmory.git
cd Book-Analysis-for-Grimmory
```

### 2. Add the analysis service

Copy the `analysis` service from [`compose.example.yaml`](compose.example.yaml) into your Grimmory Compose stack or a new Compose stack. Adjust:

- **Build context:** set `build.context` to this checkout, for example `/opt/Book-Analysis-for-Grimmory`. Alternatively, build once with `docker build -t grimmory-book-analysis:local /opt/Book-Analysis-for-Grimmory` and remove the `build:` block.
- **Service names:** update `depends_on` to match your MariaDB and Grimmory services. If your MariaDB service has no healthcheck, use `condition: service_started` instead of `service_healthy`.
- **Network:** if your stack uses custom networks, attach `analysis` to the same network as Grimmory and MariaDB.
- **Grimmory URL:** set the service's `GRIMMORY_BASE_URL` to Grimmory's internal URL, for example `http://grimmory:6060`.
- **Database host:** use your MariaDB service name, for example `mariadb`, in both database URLs.
- **Port:** the UI is published on `${ANALYSIS_BIND_ADDRESS:-127.0.0.1}:8455`. Change the host side if `8455` is already in use.

### 3. Configure the environment

Add these values to the `.env` file next to your existing Compose file, or set them directly in the `analysis` service's `environment:` block. A variable in `.env` reaches the container only if the Compose file references it. The repository's `.env.example` contains the same analysis values with placeholders; its lower section is only for the bundled reference stack.

| Variable                | Required | Description                                                                                                                                                                         | Example                                                                                      |
| ----------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `GRIMMORY_BASE_URL`     | Yes      | Internal URL the container uses to call Grimmory's API.                                                                                                                             | `http://grimmory:6060`                                                                       |
| `GRIMMORY_USERNAME`     | Yes      | Grimmory account used by the companion. Needs library and download access.                                                                                                          | `analysis-reader`                                                                            |
| `GRIMMORY_PASSWORD`     | Yes      | Password for that account.                                                                                                                                                          | `change-me-to-a-long-random-password`                                                        |
| `ANALYSIS_DATABASE_URL` | Yes      | Connection URL for the companion's own schema and restricted account. Must use `mysql+pymysql` and database `grimmory_book_analysis`.                                               | `mysql+pymysql://analysis_app:change-me@mariadb:3306/grimmory_book_analysis?charset=utf8mb4` |
| `ANALYSIS_DB_ADMIN_URL` | Yes      | MariaDB administrator URL used only during startup to create the schema/user and apply migrations. Must target the same server as `ANALYSIS_DATABASE_URL` and use a different user. | `mysql+pymysql://root:change-me@mariadb:3306/mysql`                                          |
| `GRIMMORY_PUBLIC_URL`   | No       | Browser-facing Grimmory URL for links from book titles and authors. Leave empty to show plain text.                                                                                 | `https://grimmory.example.com`                                                               |
| `ANALYSIS_BIND_ADDRESS` | No       | Host interface for the companion UI. Defaults to loopback.                                                                                                                          | `127.0.0.1`                                                                                  |
| `ANALYSIS_DB_USER_HOST` | No       | MariaDB host pattern for the app account. The example sets `%`.                                                                                                                     | `%`                                                                                          |

Notes:

- URL-encode special characters in database passwords, for example `@` as `%40`.
- Use different passwords for the MariaDB admin account, Grimmory's database user, and the analysis app user.
- The analysis app password is defined inside `ANALYSIS_DATABASE_URL`. Do not reuse Grimmory's database user or password.
- `compose.example.yaml` also defines variables for its bundled MariaDB and Grimmory (for example `MYSQL_ROOT_PASSWORD`, `GRIMMORY_DB_PASSWORD`, and `GRIMMORY_BOOKS_DIR`). Ignore those when adding only the analysis service to an existing stack; the file is also available as a complete reference stack.

### 4. Start the companion

From your existing stack directory:

```bash
docker compose up -d --build --wait analysis
```

Open <http://localhost:8455/>, or the configured address. To follow startup or troubleshoot:

```bash
docker compose logs -f analysis
```

You do not need to create the analysis database or its user manually. The entrypoint creates or reconciles them on every start. See [DESIGN.md](DESIGN.md) for startup, backup, and access details.

## Maintenance

Grimmory Book Analysis identifies the words that are distinctive to each book by
comparing its lemma frequencies with the latest saved analyses of other books in
the same language. The shared baseline tables hold the peer statistics used for
those comparisons.

The baseline tables are updated automatically in the same transaction as each
saved analysis, so individual analyses and library batches do not need a manual
rebuild. The rebuild command recomputes them from saved analyses and form
counts; it does not download or reanalyze EPUBs.

Run it only in these maintenance scenarios:

- A release changes the distinctive-word stopword or form-filtering rules
  (`DISTINCTIVE_RULES_VERSION`), so existing baselines must be recomputed for
  peer comparisons to stay available.
- The analysis results were restored or imported without the derived baseline
  tables, or the baseline tables are missing or inconsistent after a failed
  upgrade or manual database repair.
- Distinctive-word comparisons look stale despite saved analyses.

From the production Compose stack directory:

```bash
docker compose exec analysis python -m storage.rebuild_distinctive
```

For the development stack:

```bash
docker compose --env-file .env.dev -f compose.dev.yaml exec analysis-dev python -m storage.rebuild_distinctive
```

The rebuild uses the same MariaDB advisory write lock as analysis saves, so it
can run while the web service is active, but avoid starting it during a library
batch. It does not need the web UI and does not require reanalyzing books.

## Development

`compose.dev.yaml` runs a separate, automatically reloading companion and a private development MariaDB with its own persistent Docker volume. It reads books through an existing Grimmory API, never mounts the library, and saves analyses only to the development database.

Copy `.env.dev.example` to `.env.dev`, restrict access to the file, and set `GRIMMORY_DEV_BASE_URL` to an API URL reachable from the development container. Generate different values for `ANALYSIS_DEV_DB_ROOT_PASSWORD` and `ANALYSIS_DEV_DB_PASSWORD`, and set `ANALYSIS_DEV_UID` and `ANALYSIS_DEV_GID` to the checkout owner's IDs (`id -u` and `id -g`). The example URL uses `host.docker.internal` to reach a Grimmory instance on the Docker host; it cannot reach a service bound only to the host's loopback interface. Optionally set `GRIMMORY_DEV_PUBLIC_URL` for links back to Grimmory.

The development UI binds to `127.0.0.1:8456` by default. For headless remote development, set `ANALYSIS_DEV_BIND_ADDRESS` to a private host interface and restrict the port with the host firewall or a VPN; do not expose it publicly.

```bash
docker compose --env-file .env.dev -f compose.dev.yaml up -d --build --wait
```

Open `http://localhost:8456/` on the host, or use the configured private address. Mounted source is read-only in the container; changes in the mounted Python packages reload automatically, and static-file changes appear after a browser refresh. Rebuild after changing dependencies, the Dockerfile, the entrypoint, or other unmounted files. Restart `analysis-dev` after changing migrations:

```bash
docker compose --env-file .env.dev -f compose.dev.yaml restart analysis-dev
```

Stopping the development services does not remove their database volume. Do not remove the volume unless you intend to delete development analysis data. The production container and database are not modified by this stack.

Docker builds use a default-deny `.dockerignore` and explicit runtime copies;
update the allowlist when adding runtime paths and the `Dockerfile` when adding
runtime directories. Local `data/` and environment files are excluded from the
build context; Git also ignores those files, except for the environment examples.
BuildKit keeps the dependency download cache outside the final image.

Run tests on the host using the Nix development shell and locked Python dependencies. The NLTK data download requires network access and can be skipped once the data is present:

```bash
nix develop
uv sync --locked
uv run python -m nltk.downloader -d "$NLTK_DATA" averaged_perceptron_tagger_eng wordnet punkt_tab vader_lexicon
uv run pytest tests/ -v
```

The x86_64 Linux dev shell includes headless Chromium. With the development server running on its default loopback address, capture the library screen with:

```bash
uv run python scripts/capture_ui.py --url http://127.0.0.1:8456/ --output "$HOME/grimmory-library.png"
```

To capture analysis results too, replace `BOOK_ID` with a Grimmory book ID. This downloads and analyzes that book read-only; results are saved in the companion database:

```bash
uv run python scripts/capture_ui.py --url http://127.0.0.1:8456/ --output "$HOME/grimmory-book.png" --book-id BOOK_ID
```

Screenshots may contain private book metadata and analysis output; do not attach them to public issues.

## Project constraints

- Grimmory integration is read-only; never modify its metadata or library.
- Store companion data separately from Grimmory's database schema.
- Use a dedicated MariaDB account with grants limited to `grimmory_book_analysis`.
- Keep credentials out of tracked files.

## License

MIT
