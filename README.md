# Grimmory Book Analysis Companion

A self-hosted, read-only companion for exploring unencrypted EPUBs from a Grimmory library.

## What it does

Understand and compare the vocabulary and structure of your Grimmory library. The app analyzes unencrypted EPUBs by:

- **Measuring structure:** counting words, unique words, sentences, and chapters; charting sentence and chapter lengths; and estimating reading time at 200 words per minute.
- **Analyzing vocabulary:** grouping inflected words by their base form (lemma). English uses WordNet; Finnish and Swedish use Simplemma, selected from Grimmory's language metadata. Common stopwords are hidden from frequency results but still count toward book totals.
- **Finding distinctive words:** comparing lemma frequencies per 10,000 words with other analyzed books using the same language and lemmatizer version. Words occurring at least five times are highlighted when their smoothed rate is at least twice the smoothed peer average.

Browse books with Grimmory metadata, explore a word cloud and the top 100 lemmas with their forms, and filter and sort saved book statistics.

### Analyze a library

In the **Library analysis** tab, choose **Analyze new books** to analyze EPUB books without a successfully saved analysis, including previously failed books. Choose **Reanalyze all books** to analyze every supported book, including those already analyzed. Reanalysis keeps older results and can take considerable time and database space. Both actions use the entire library visible to the configured Grimmory account, regardless of the UI's search and language filters. Non-EPUB primary files are skipped; encrypted, invalid, or otherwise unreadable EPUBs are reported as failures.

A background worker processes one book at a time. Progress and failures remain available after closing the page, completed results are saved as they finish, and **Cancel remaining** stops after the current book. If the service restarts, queued books resume and an interrupted book is retried. Temporary Grimmory or database outages are retried; the service must be running for work to continue. Books added after a scan starts are picked up the next time it runs.

“New” means there is no saved analysis for that Grimmory book ID; it does not detect changes to an already analyzed EPUB or a newer analyzer version. Use explicit reanalysis for those cases. A failed reanalysis does not remove a previous result. Batch summaries and per-book failure information remain in the companion database; there is currently no automatic history deletion.

The worker and individual-book analyses share a single-process lock. Run exactly one application instance with one Uvicorn worker; multiple replicas or Uvicorn workers are not supported for this queue. The included Compose configuration uses one process.

For API clients, `POST /api/library-analysis` accepts `{"mode":"new"}` or `{"mode":"all"}`; `GET /api/library-analysis` returns the latest status. Starting or cancelling a batch requires the `X-Requested-With: XMLHttpRequest` header to prevent cross-origin browser forms from triggering these actions. See the app's API documentation for the cancellation and failure-detail endpoints.

Author comparisons using MATTR (moving-average type–token ratio) for length-adjusted vocabulary diversity are planned but not yet available.

Results and word/form counts are stored in the companion's own MariaDB database, which can run on the same server/docker container as Grimmory's database; EPUBs and full text are not retained after analysis. Note that the app does not make any queries to Grimmory's database; the app talks to Grimmory over Grimmory's API. See [DESIGN.md](DESIGN.md) for scope and architecture and [DATA_MODEL.md](DATA_MODEL.md) for the database model.

## Development

`compose.dev.yaml` runs a separate, automatically reloading companion and a private development MariaDB with its own persistent Docker volume. It reads books through an existing Grimmory API, never mounts the library, and saves analyses only to the development database.

If `.env.dev` does not already exist, copy `.env.dev.example` to `.env.dev` and restrict access to the file. Set `GRIMMORY_DEV_BASE_URL` to an API URL reachable from the development container and provide a Grimmory account with library and download access. Set `ANALYSIS_DEV_DB_ROOT_PASSWORD` and `ANALYSIS_DEV_DB_PASSWORD` to different, randomly generated URL-safe values; do not reuse production database credentials. Set `ANALYSIS_DEV_UID` and `ANALYSIS_DEV_GID` to the non-root checkout owner's IDs (`id -u` and `id -g`) so the container can read private source files. The file is untracked and contains secrets.

The example URL uses `host.docker.internal` to reach a Grimmory instance listening on the Docker host. It cannot reach a service bound only to the host's loopback interface; use a private address reachable from the container instead. Optionally set `GRIMMORY_DEV_PUBLIC_URL` for links back to Grimmory.

The development UI binds to `127.0.0.1:8456` by default. For headless remote development, set `ANALYSIS_DEV_BIND_ADDRESS` to a private host interface and restrict the port to trusted clients with the host firewall or a VPN; do not expose it publicly. Start the development services from the repository root:

```bash
docker compose --env-file .env.dev -f compose.dev.yaml up -d --build --wait
```

Open `http://localhost:8456/` on the host, or use the configured private address from an allowed client. Mounted source is read-only in the container; changes in the mounted Python packages reload automatically, and static-file changes appear after a browser refresh. Rebuild the development image after changing dependencies, the Dockerfile, the entrypoint, or other unmounted files. Restart `analysis-dev` after changing migrations so the entrypoint applies them to the development database.

```bash
docker compose --env-file .env.dev -f compose.dev.yaml restart analysis-dev
```

Stopping the development services does not remove their database volume. Do not remove the volume unless you intend to delete development analysis data. The production container and database are not restarted or modified by this development stack.

Run tests on the host using the Nix development shell and locked Python dependencies. The NLTK data download requires network access and can be skipped once the data is present:

```bash
nix develop
uv sync --locked
uv run python -m nltk.downloader -d "$NLTK_DATA" averaged_perceptron_tagger_eng wordnet punkt_tab vader_lexicon
uv run pytest tests/ -v
```

## Container startup and database provisioning

[`compose.example.yaml`](compose.example.yaml) is a standalone example that includes MariaDB, the Grimmory container, and the analysis companion. It keeps MariaDB private to the Compose network and binds both web ports to loopback by default. It is a reference deployment; do not run it alongside another stack using the same host ports or data directories.

Copy `.env.example` to `.env`, replace every placeholder, set `GRIMMORY_BOOKS_DIR` to the host's Grimmory library path, and ensure the `analysis-reader` account exists in Grimmory with the library/download access needed by the companion. For this standalone example, keep the root password in `ANALYSIS_DB_ADMIN_URL` synchronized with `MYSQL_ROOT_PASSWORD`.

The analysis container does not mount Grimmory's library. Before starting Uvicorn, its entrypoint runs `storage.bootstrap`: it creates or reconciles the `grimmory_book_analysis` database and restricted app account, then applies pending Alembic migrations. This runs on each container start, is safe to repeat, and does not drop existing data. If bootstrap fails, the web server does not start. The app account and password come from `ANALYSIS_DATABASE_URL`; startup never writes or generates `.env` values.

Set `ANALYSIS_DB_ADMIN_URL` in the stack's `.env` to a separate MariaDB administrator URL, for example `mysql+pymysql://db_admin:URL_ENCODED_ADMIN_PASSWORD@mariadb:3306/mysql`. This account must connect from the Compose network, create a database and user, and grant access to that database. This must be different from the restricted account in `ANALYSIS_DATABASE_URL`; do not use Grimmory's application account. URL-encode special characters in the password. The admin URL is passed to the analysis container for bootstrap and is visible in its Docker configuration metadata to Docker administrators. The entrypoint unsets it before starting Uvicorn, so the web-server process does not inherit it. Restrict access to the host `.env` and Docker accordingly.

Set both `ANALYSIS_DATABASE_URL` and `ANALYSIS_DB_ADMIN_URL` in `.env`, then start the standalone example with:

```bash
docker compose -f compose.example.yaml up -d --build
```

On an existing stack, rebuild/restart the analysis service with `docker compose up -d --build analysis`.

The standalone example binds the UI to loopback by default; open `http://localhost:8455/` on the Docker host. For access from another machine, set `ANALYSIS_BIND_ADDRESS` to a private host interface and restrict access to trusted clients with a firewall or private VPN. Do not expose the app publicly.

The Grimmory integration uses its REST API from the backend. The account should have only the library and download access needed for analysis. No credentials are sent to the browser. The app does not write to Grimmory. Analysis results and full lexical counts are stored only in the companion's separate database; downloaded EPUBs are held only in memory except for a short-lived temporary file required by the EPUB parser.

Optionally set `GRIMMORY_PUBLIC_URL` to the browser-accessible Grimmory base URL, for example `https://grimmory.example.com`, to link book titles and author names to Grimmory. This must be an HTTP(S) URL without credentials, a query, or a fragment, and is separate from the internal `GRIMMORY_BASE_URL` used for API requests. If it is unset or invalid, names and titles remain plain text. Author names also remain plain text when Grimmory's author directory is unavailable or the name cannot be matched uniquely. When adding this to an existing Compose stack, pass `GRIMMORY_PUBLIC_URL` into the `analysis` service's environment as shown in `compose.example.yaml`; setting it in the stack's `.env` alone does not pass it to the container.

## Visual UI checks

The x86_64 Linux dev shell includes headless Chromium. With the development server running on its default loopback address, use the `capture_ui.py` helper to capture the library screen; if it is bound to another interface, replace the URL with that address:

```bash
uv run python scripts/capture_ui.py --url http://127.0.0.1:8456/ --output "$HOME/grimmory-library.png"
```

To capture analysis results too, replace `BOOK_ID` with a Grimmory book ID. This downloads and analyzes that book read-only; results are saved in the companion database:

```bash
uv run python scripts/capture_ui.py --url http://127.0.0.1:8456/ --output "$HOME/grimmory-book.png" --book-id BOOK_ID
```

Screenshots can be read locally during UI review and may contain private book metadata and analysis output; do not attach them to public issues.

## Project constraints

- Grimmory integration is read-only; never modify its metadata or library.
- Store companion data separately from Grimmory's database schema.
- Use a dedicated MariaDB account with grants limited to `grimmory_book_analysis`.
- Keep credentials out of tracked files.

## License

MIT
