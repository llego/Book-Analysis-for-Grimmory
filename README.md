# Grimmory Book Analysis Companion

Do you have a Grimmory library? Do you like analysing and visualizing big data sets? Do you enjoy comparing the linguistics between books and authors and time periods? Do you know what Zipf's law is? If yes, then you are at the right place. Furthermore, if you read books in different languages, you will find this project even more relevant.

This app is fork of the [Gutenberg corpus analysis app](https://github.com/nichsedge/gutenberg), adapted to explore EPUBs from a [Grimmory](https://grimmory.org) library. It reads books through Grimmory's REST API, stores results in its own MariaDB schema, and displays statistics from a nice web UI. It never changes Grimmory metadata, library files, or Grimmory's database.

Note that this app is in early alpha.

> Is it vibe-coded?

Yes.

## Screenshots

|                                         Book details                                         |                                 Book rankings                                 |
| :------------------------------------------------------------------------------------------: | :---------------------------------------------------------------------------: |
| ![Book details tab with a selected book and its metadata](docs/screenshots/book-details.png) | ![Book rankings tab sorted by word count](docs/screenshots/book-rankings.png) |

|                                     Analysis and word cloud                                     |                                         Words                                         |
| :---------------------------------------------------------------------------------------------: | :-----------------------------------------------------------------------------------: |
| ![Analysis summary and word cloud for a selected book](docs/screenshots/analysis-wordcloud.png) | ![Word lookup tab with a lemma profile and Zipf position](docs/screenshots/words.png) |

|                                           Library                                           |                                           Database                                            |
| :-----------------------------------------------------------------------------------------: | :-------------------------------------------------------------------------------------------: |
| ![Library tab with aggregate totals and a library Zipf chart](docs/screenshots/library.png) | ![Database tab with analysis controls and table storage usage](docs/screenshots/database.png) |

## What it does

Understand and compare the vocabulary and structure of books in your library. The app analyzes EPUBs by:

- **Measuring structure:** counting words, unique words, sentences, and chapters; charting sentence and chapter lengths; and estimating reading time.
- **Analyzing vocabulary:** grouping inflected words by their base form (lemma). English uses Open English WordNet; Finnish and Swedish use Simplemma, selected from Grimmory's language metadata. Only tested on English, Finnish and Swedish.
- **Measuring vocabulary diversity:** scoring each book with lemma-based MATTR over a fixed 500-token moving window.
- **Measuring word rarity:** comparing content words with [wordfreq](https://github.com/rspeer/wordfreq) general-language Zipf scores; rare words score at or below 4.0, and words missing from the reference are reported separately.
- **Identifying those words that are _distinctive_ to the book:** i.e words that are used frequently in a given book not so frequently in other books.
- **Exploring the top 100 words:** see words used frequently in the book, with their [wordfreq](https://github.com/rspeer/wordfreq) Zipf scores.
- **Rendering a pretty word cloud:** you can filter for _distinctive_ words only, limit it to words in the bundled dictionary, or show rare words only.
- **Plotting lemma distributions:** charting Zipf's-law rank-frequency curves for a selected book and for the whole library.
- **Looking up saved words:** searching words and bundled dictionary entries across books, viewing a word's library frequency and rank, its Wordfreq Zipf score, and the books where it is _distinctive_.
- **Looking up definitions:** showing Open English WordNet definitions for English and bundled Wiktionary definitions for Swedish and Finnish on the Words tab, including words that do not occur in any analyzed book. The dictionaries are imported into the companion database at startup and never send library words to an external service.

[wordfreq](https://github.com/rspeer/wordfreq) combines general-language frequency data from sources such as Wikipedia, Twitter, Reddit, subtitles, news, books, and web crawls. Its scores are a reference corpus, not a measurement of your library.

Analysis results and word/form counts are stored in the companion's own MariaDB database, which can share Grimmory's MariaDB server or use a separate MariaDB server. EPUBs and full text are not retained after analysis. See [DESIGN.md](DESIGN.md) for scope and architecture and [DATA_MODEL.md](DATA_MODEL.md) for the database model.

English definitions come from Open English WordNet 2025+, which is derived from Princeton WordNet and distributed under CC BY 4.0. Swedish and Finnish definitions come from the respective Wiktionary dumps and are distributed under CC BY-SA 4.0. See [docs/dictionaries.md](docs/dictionaries.md) for source versions, attribution, and licensing.

## Performance

On a library of roughly 300 analyzed books:

- **Analysis time:** about 80 minutes for the complete library. Books are analyzed one at a time by a single-threaded worker, so analysis is effectively limited to one CPU core, which in my case is capped at 2.5 GHz.
- **Memory:** about 100 MB idle, rising to 400 MB while analyzing.
- **Database size:** about 1.9 GB for the analysis database.

Actual timings and sizes depend on book length, language, and hardware. The bundled dictionary seed is about 25 MB compressed and is imported into MariaDB once per data version; its database footprint depends on MariaDB overhead. The word-frequency reference data for the three supported languages is about 8 MB in the image and is not stored in the database.

## Planned

- **Author comparison:** compare authors using lemma-based MATTR across their books.
- **Automatic analysis of new books:** detect EPUBs added to the Grimmory library and analyze them without a manual library scan.
- **Grimmory UI link:** discuss with the Grimmory team whether a link to Book Analysis can be added to the Grimmory UI.
- **OIDC:** cause why not.

See [DESIGN.md](DESIGN.md) for the full backlog.

## Requirements

- An existing Grimmory installation running in Docker Compose, with a MariaDB server the analysis container can reach. The companion creates its own database on that server; it can be the same MariaDB server as Grimmory's or a separate one. This release is verified against Grimmory 3.5.1.
- A Grimmory account that can sign in with a username and password, can see the libraries you want to analyze, and can download books. The companion does not create this account. A dedicated read-only account is recommended. OIDC-only accounts cannot authenticate through the companion's API integration yet
- MariaDB administrator credentials that can create the `grimmory_book_analysis` database and its user.
- No need to mount your book library into the analysis container.

If you do not have Grimmory yet, the [complete reference stack](#optional-run-the-complete-reference-stack) runs it alongside the companion.

## Deploy with Docker Compose

The companion runs as an additional service in your existing Grimmory Compose project. It does not modify Grimmory or its database.

### 1. Add the analysis service

Add the `analysis` service under the existing `services:` key in your Grimmory Compose stack. Here is a minimal config:

```yaml
  analysis:
    image: ghcr.io/llego/book-analysis-for-grimmory:${ANALYSIS_IMAGE_TAG:?Set ANALYSIS_IMAGE_TAG}
    environment:
      ANALYSIS_DATABASE_URL: ${ANALYSIS_DATABASE_URL:?Set ANALYSIS_DATABASE_URL}
      ANALYSIS_DB_ADMIN_URL: ${ANALYSIS_DB_ADMIN_URL:?Set ANALYSIS_DB_ADMIN_URL}
      ANALYSIS_DB_USER_HOST: ${ANALYSIS_DB_USER_HOST:-%}
      GRIMMORY_BASE_URL: ${GRIMMORY_BASE_URL:?Set GRIMMORY_BASE_URL}
      GRIMMORY_PUBLIC_URL: ${GRIMMORY_PUBLIC_URL:-}
      GRIMMORY_USERNAME: ${GRIMMORY_USERNAME:?Set GRIMMORY_USERNAME}
      GRIMMORY_PASSWORD: ${GRIMMORY_PASSWORD:?Set GRIMMORY_PASSWORD}
    depends_on:
      mariadb:
        condition: service_healthy
      grimmory:
        condition: service_started
    ports:
      - "${ANALYSIS_BIND_ADDRESS:-127.0.0.1}:${ANALYSIS_PORT:-8455}:8455"
```

[`compose.example.yaml`](compose.example.yaml) is a complete reference stack that also starts MariaDB and Grimmory, and it adds a healthcheck and restart policy to the analysis service.

Adjust:

- **Service names and network:** update `depends_on` to match your MariaDB and Grimmory services (use `condition: service_started` if MariaDB has no healthcheck), and attach `analysis` to your stack's network if it uses a custom one. The image, URLs, credentials, bind address, and host port are configured through the environment variables below. If port 8455 is already in use, set `ANALYSIS_PORT`.

### 2. Configure the environment

Add these values to the `.env` file next to your Compose file. A variable reaches the container only if the Compose file references it. [`.env.example`](.env.example) contains placeholders for these values; its lower section is only for the bundled reference stack.

| Variable                | Required | Description                                                                                                                                                                         | Example                                                                                      |
| ----------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `ANALYSIS_IMAGE_TAG`    | Yes      | Published release to run. Pin an exact version; do not use `latest` in production.                                                                                                  | `0.2.1`                                                                                      |
| `GRIMMORY_BASE_URL`     | Yes      | Internal URL the container uses to call Grimmory's API.                                                                                                                             | `http://grimmory:6060`                                                                       |
| `GRIMMORY_USERNAME`     | Yes      | Existing Grimmory account used by the companion. Needs library and download access. Not created by the companion.                                                                    | `analysis-reader`                                                                            |
| `GRIMMORY_PASSWORD`     | Yes      | Password for that account.                                                                                                                                                          | `change-me-to-a-long-random-password`                                                        |
| `ANALYSIS_DATABASE_URL` | Yes      | Connection URL for the companion's own schema and restricted account. Must use `mysql+pymysql` and database `grimmory_book_analysis`.                                               | `mysql+pymysql://analysis_app:change-me@mariadb:3306/grimmory_book_analysis?charset=utf8mb4` |
| `ANALYSIS_DB_ADMIN_URL` | Yes      | MariaDB administrator URL used only during startup to create the schema/user and apply migrations. Must target the same server as `ANALYSIS_DATABASE_URL` and use a different user. | `mysql+pymysql://root:change-me@mariadb:3306/mysql`                                          |
| `GRIMMORY_PUBLIC_URL`   | No       | Browser-facing Grimmory URL for links from book titles and authors. Leave empty to show plain text.                                                                                 | `https://grimmory.example.com`                                                               |
| `ANALYSIS_BIND_ADDRESS` | No       | Host interface for the companion UI. Defaults to loopback.                                                                                                                          | `127.0.0.1`                                                                                  |
| `ANALYSIS_PORT`         | No       | Host port for the companion UI. Defaults to `8455`.                                                                                                                                 | `8455`                                                                                       |
| `ANALYSIS_DB_USER_HOST` | No       | MariaDB host pattern for the app account. Defaults to `%` for container-to-container access.                                                                                         | `%`                                                                                          |

Notes:

- Generate URL-safe secrets for each account, for example with `openssl rand -hex 24`, and use different passwords for the MariaDB admin account, Grimmory's database user, and the analysis app user.
- If a database password contains reserved URL characters, URL-encode it in both database URLs, for example `@` as `%40`. In `.env`, wrap values containing `$` or `#` in single quotes, or escape `$` as `$$`.
- The analysis app user and password are created from `ANALYSIS_DATABASE_URL` on startup. The Grimmory account is not created; create it first and set `GRIMMORY_USERNAME` and `GRIMMORY_PASSWORD`.
- Restrict access to `.env`, for example with `chmod 600 .env`. Changing credentials requires recreating the analysis service because environment variables are read at container start.
- `compose.example.yaml` also defines variables for its bundled MariaDB and Grimmory (for example `MYSQL_ROOT_PASSWORD`, `GRIMMORY_DB_PASSWORD`, and `GRIMMORY_BOOKS_DIR`). Ignore those when adding only the analysis service to an existing stack; the file is also available as a complete reference stack.

### 3. Start the companion

From your existing stack directory:

```bash
docker compose pull analysis
docker compose up -d --wait analysis
```

Open <http://localhost:8455/>, or the configured address. To follow startup or troubleshoot:

```bash
docker compose logs -f analysis
```

You do not need to create the analysis database or its user manually. The entrypoint creates or reconciles them on every start. See [DESIGN.md](DESIGN.md) for startup, backup, and access details.

If startup fails, the log identifies the stage that failed. Common causes are:

- **Database bootstrap fails:** `ANALYSIS_DB_ADMIN_URL` cannot create the database, user, or grants. Verify its host, port, credentials, and privileges, and confirm it uses a different account from `ANALYSIS_DATABASE_URL`.
- **Grimmory login fails:** `GRIMMORY_BASE_URL` is unreachable from the container, or the reader account cannot use username/password login. Check the URL and credentials.
- **The UI loads but lists no books:** the account cannot see a Grimmory library with EPUBs, or the library scan has not finished.

After changing `.env`, recreate the service:

```bash
docker compose up -d --force-recreate analysis
```

### 4. Upgrade or roll back

Back up the analysis schema before upgrading. For the example stack, dump the companion database with:

```bash
docker compose exec -T mariadb sh -c \
  'mariadb-dump -u root -p"$MYSQL_ROOT_PASSWORD" grimmory_book_analysis' \
  > "grimmory_book_analysis-$(date +%F).sql"
```

Adjust the service name and credentials for your stack. Migrations may not be reversible.

Set `ANALYSIS_IMAGE_TAG` in `.env` to the new release, then run:

```bash
docker compose pull analysis
docker compose up -d --no-deps --wait --wait-timeout 600 analysis
```

The first upgrade that contains a new bundled dictionary version imports the seed into MariaDB before the web server starts. That one-time import can add a few minutes to startup on slow hardware; later starts skip unchanged data. The longer wait timeout covers it.

To roll back, set `ANALYSIS_IMAGE_TAG` to the previous release and run the same commands. If the newer release already applied migrations, restore the database backup; the old image may not work with the migrated schema.

### Optional: run the complete reference stack

If you do not already have a Grimmory installation, `compose.example.yaml` can run Grimmory, MariaDB, and the companion together:

```bash
cp compose.example.yaml compose.yaml
cp .env.example .env
chmod 600 .env
# Edit .env: set GRIMMORY_BOOKS_DIR to an existing host directory of EPUBs
# and replace every placeholder password with a distinct, strong secret.
docker compose --env-file .env -f compose.yaml up -d
```

On first start:

1. Open <http://localhost:6060> and complete Grimmory's initial setup.
2. Create a Grimmory library whose path is `/books`, the container mount for `GRIMMORY_BOOKS_DIR`, and wait for the library scan to finish.
3. Create the reader account described above.
4. Set `GRIMMORY_USERNAME` and `GRIMMORY_PASSWORD` in `.env`, then run `docker compose --env-file .env -f compose.yaml up -d --force-recreate analysis`.
5. Open <http://localhost:8455/>.

The analysis container may show a Grimmory error until steps 1–4 are complete. `GRIMMORY_PORT` and `ANALYSIS_PORT` change the published host ports if the defaults are already in use. The MariaDB, Grimmory, and bookdrop data directories default to `./data`; keep them with the stack and back them up if needed.

## License

The application source code is MIT.

The bundled word-definition data has separate terms: English definitions come
from Open English WordNet 2025+, which is derived from Princeton WordNet and
distributed under CC BY 4.0, and Swedish and Finnish definitions come from
Wiktionary under CC BY-SA 4.0. See [docs/dictionaries.md](docs/dictionaries.md).

The bundled word-frequency reference data comes from `wordfreq` 3.1.1. Its code
is Apache-2.0 and its data files are distributed under CC BY-SA 4.0, with
attribution to Robyn Speer and the underlying corpora. See
[docs/word-rarity.md](docs/word-rarity.md) for the metric, sources, and notices.
Those terms apply to the data, not to the application source code.
