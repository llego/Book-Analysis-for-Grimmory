# Grimmory Book Analysis Companion

Do you have a Grimmory library? Do you like analysing and visualizing big data sets? Do you find enjoyment in comparing the linguistics between books and authors and time periods? Do you know what Zipf's law is? If you answer yes to all of the above, then you are at the right place. If you have books in multiple different languages, you will find this project even more enticing.

This app is fork of the [Gutenberg corpus analysis app](https://github.com/nichsedge/gutenberg), adapted to explore EPUBs from a [Grimmory](https://grimmory.org) library. It reads books through Grimmory's REST API, stores results in its own MariaDB schema, and displays statistics from a nice web UI. It never changes Grimmory metadata, library files, or Grimmory's database.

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
- **Analyzing vocabulary:** grouping inflected words by their base form (lemma). English uses WordNet; Finnish and Swedish use Simplemma, selected from Grimmory's language metadata. Common stopwords are hidden from frequency. Only tested on English, Finnish and Swedish.
- **Measuring vocabulary diversity:** scoring each book with lemma-based MATTR over a fixed 500-token moving window.
- **Identifying those words that are _distinctive_ to the book:** i.e words that are used in that book not so much in other books.
- **Exploring the top 100 words:** see lemmas and the forms used in the book.
- **Enjoy a pretty word cloud:** you can filter only for _distinctive_ words.
- **Plotting lemma distributions:** charting Zipf's-law rank-frequency curves for a selected book and for the whole library.
- **Looking up saved words:** searching words across books, viewing a word's library Zipf rank and the books where it is distinctive.

Analysis results and word/form counts are stored in the companion's own MariaDB database, which can run on the same server or container as Grimmory's database. EPUBs and full text are not retained after analysis. See [DESIGN.md](DESIGN.md) for scope and architecture and [DATA_MODEL.md](DATA_MODEL.md) for the database model.

## Performance

On a library of roughly 300 analyzed books:

- **Analysis time:** about 80 minutes for the complete library. Books are analyzed one at a time by a single-threaded worker, so analysis is effectively limited to one CPU core, which in my case is capped at 2.5 GHz.
- **Memory:** about 100 MB idle, rising to 400 MB while analyzing.
- **Database size:** about 1.9 GB for the analysis database.

Actual timings and sizes depend on book length, language, and hardware.

## Planned

- **Word-rarity metric:** token-weighted share of rare lemmas using local `wordfreq` Zipf scores, with unknown lemmas reported separately.
- **Author comparison:** compare authors using lemma-based MATTR across their books.
- **Automatic analysis of new books:** detect EPUBs added to the Grimmory library and analyze them without a manual library scan.
- **Grimmory UI link:** discuss with the Grimmory team whether a link to Book Analysis can be added to the Grimmory UI.
- **Zipf chart enhancements:** overlay a second book and add a per-book library spread band.
- **Language-aware POS tagging:** improve part-of-speech data for Finnish and Swedish.
- **Storage and search optimizations:** reduce the analysis database size and make word search faster.

See [DESIGN.md](DESIGN.md) for the full backlog.

## Requirements

- An existing Grimmory installation running in Docker Compose, with a MariaDB database the companion can reach.
- A Grimmory account with library and download access. A dedicated read-only account is recommended.
- MariaDB administrator credentials that can create the `grimmory_book_analysis` database and its user.
- No need to mount your book library into the analysis container.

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
      GRIMMORY_BASE_URL: ${GRIMMORY_BASE_URL:?Set GRIMMORY_BASE_URL}
      GRIMMORY_USERNAME: ${GRIMMORY_USERNAME:?Set GRIMMORY_USERNAME}
      GRIMMORY_PASSWORD: ${GRIMMORY_PASSWORD:?Set GRIMMORY_PASSWORD}
    depends_on:
      mariadb:
        condition: service_healthy
      grimmory:
        condition: service_started
    ports:
      - "${ANALYSIS_BIND_ADDRESS:-127.0.0.1}:8455:8455"
```

[`compose.example.yaml`](compose.example.yaml) also adds optional settings such as a healthcheck and restart policy.

Adjust:

- **Service names and network:** update `depends_on` to match your MariaDB and Grimmory services (use `condition: service_started` if MariaDB has no healthcheck), and attach `analysis` to your stack's network if it uses a custom one. The image, URLs, credentials, and bind address are configured through the environment variables below.

### 2. Configure the environment

Add these values to the `.env` file next to your Compose file. A variable reaches the container only if the Compose file references it. [`.env.example`](.env.example) contains placeholders for these values; its lower section is only for the bundled reference stack.

| Variable                | Required | Description                                                                                                                                                                         | Example                                                                                      |
| ----------------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `ANALYSIS_IMAGE_TAG`    | Yes      | Published release to run. Pin an exact version; do not use `latest` in production.                                                                                                  | `0.2.0`                                                                                      |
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
docker compose up -d --no-deps --wait --wait-timeout 120 analysis
```

To roll back, set `ANALYSIS_IMAGE_TAG` to the previous release and run the same commands. If the newer release already applied migrations, restore the database backup; the old image may not work with the migrated schema.

## License

MIT
