# Companion database model

This diagram describes the implemented tables in the companion-owned
`grimmory_book_analysis` database. It does not show Grimmory's schema. A
Grimmory book is identified by its external ID on `analysis_run`; no foreign key
or write path reaches Grimmory.

```mermaid
erDiagram
    ANALYSIS_RUN {
        string id PK
        string grimmory_book_id UK
        string title
        string author_display
        json metadata_snapshot
        string language_code
        string source_sha256
        string analyzer_version
        string lemmatizer_name
        string lemmatizer_version
        bigint total_words
        int total_chapters
        datetime created_at
    }

    ANALYSIS_RESULT {
        string analysis_run_id PK, FK
        string name PK
        json payload
    }

    LIBRARY_ANALYSIS_BATCH {
        string id PK
        string active_key UK
        string mode
        string status
        boolean scan_completed
        int total
        int unsupported
        int already_analyzed
        string message
        datetime created_at
        datetime finished_at
    }

    LIBRARY_ANALYSIS_ITEM {
        int id PK
        string batch_id FK
        string grimmory_book_id
        string title
        string status
        string error
        string analysis_run_id FK
    }

    AUTHOR {
        int id PK
        string identity_key UK
        string grimmory_author_id UK
        string display_name
    }

    ANALYSIS_RUN_AUTHOR {
        string analysis_run_id PK, FK
        int author_id PK, FK
    }

    WORD {
        int id PK
        string language_code
        text lemma
        string lemma_hash
        string pos
    }

    WORD_FORM {
        int id PK
        int word_id FK
        text normalized_form
        string form_hash
    }

    BOOK_WORD {
        string analysis_run_id PK, FK
        int word_id PK, FK
        bigint occurrences
        float relative_frequency
        int document_frequency
    }

    BOOK_WORD_FORM {
        string analysis_run_id PK, FK
        int word_form_id PK, FK
        int word_id FK
        bigint occurrences
    }

    DISTINCTIVE_BASELINE {
        int id PK
        string group_hash UK
        string language_code
        string lemmatizer_name
        string lemmatizer_version
        int rules_version
        int book_count
        datetime updated_at
    }

    DISTINCTIVE_BASELINE_WORD {
        int baseline_id PK, FK
        string lemma_hash PK
        text lemma
        int containing_books
        float rate_sum
    }

    DICTIONARY_SOURCE {
        int id PK
        string language_code UK
        string name
        string version
        string license
        string license_url
        string source_url
        int entry_count
        datetime imported_at
    }

    DICTIONARY_ENTRY {
        int id PK
        int source_id FK
        string language_code
        text lemma
        string lemma_hash
        string pos
        int sense_rank
        text definition
        json examples
        json synonyms
        string source_url
    }

    ANALYSIS_RUN ||--o{ ANALYSIS_RESULT : contains
    LIBRARY_ANALYSIS_BATCH ||--o{ LIBRARY_ANALYSIS_ITEM : queues
    ANALYSIS_RUN o|--o{ LIBRARY_ANALYSIS_ITEM : saved_by
    ANALYSIS_RUN ||--o{ ANALYSIS_RUN_AUTHOR : credits
    AUTHOR ||--o{ ANALYSIS_RUN_AUTHOR : links
    ANALYSIS_RUN ||--o{ BOOK_WORD : indexes
    WORD ||--o{ BOOK_WORD : occurs_as
    WORD ||--o{ WORD_FORM : has
    BOOK_WORD ||--o{ BOOK_WORD_FORM : counts
    WORD_FORM ||--o{ BOOK_WORD_FORM : observed_as
    DISTINCTIVE_BASELINE ||--o{ DISTINCTIVE_BASELINE_WORD : summarizes
    DICTIONARY_SOURCE ||--o{ DICTIONARY_ENTRY : supplies
```

## Keys and interpretation

- `analysis_run` holds at most one successful analysis per Grimmory book ID.
  A successful reanalysis replaces the previous run atomically; failures leave
  the old run intact. Older analyses are removed during the upgrade to this
  policy and cannot be recovered without a backup.
- `analysis_result` stores named JSON result payloads for a run. The `analysis`
  payload's `statistics` object includes `vocabulary_diversity` with the lemma
  MATTR score, window, metric version, token count, and window count. Books
  shorter than the window have `available: false` and a reason. Older payloads
  lack the key; MATTR requires reanalysis because token order is not retained.
- `library_analysis_batch` records each library scan, mode, state, and summary.
  A nullable unique `active_key` permits only one active batch. Items represent
  eligible books in the scan snapshot; unsupported or previously analyzed
  exclusions are counted on the batch instead.
- `library_analysis_item` tracks an individual book's status, safe failure
  message, and successful run. A successful result and its item checkpoint
  commit in the same transaction, so restart recovery does not repeat a
  committed reanalysis. Batch and item history is retained; when an older run
  is replaced, its historical items remain but their run references are cleared.
- `analysis_run_author` connects runs and authors. Authors use Grimmory IDs when
  available; otherwise their identity is scoped to the book.
- `word` stores a canonical lemma per language and part of speech. Its unique
  key is `(language_code, lemma_hash, pos)`.
- `word_form` stores normalized observed forms for a canonical word. Its unique
  key is `(word_id, form_hash)`.
- `book_word` connects a run to each lemma and stores that run's counts.
- `book_word_form` connects each run/lemma pair to its observed forms and their
  counts. Its composite foreign keys require both the run/lemma link and the
  matching word/form link to exist.
- `distinctive_baseline` groups compatible runs by language, lemmatizer name,
  lemmatizer version, and the stopword/form-filter rules version. `book_count`
  is the number of retained runs in the group with a positive word total.
- `distinctive_baseline_word` stores the shared peer statistics for one lemma:
  the number of books containing it and the sum of their per-10,000-word rates.
  Rows are derived from `book_word_form`; they do not store excerpts or per-book
  distinctive-word decisions.
- `dictionary_source` records one imported dictionary source per analysis language:
  its name, bundled data version, license and attribution links, entry count, and
  import timestamp. The startup importer skips an unchanged version and replaces
  a changed language in one transaction.
- `dictionary_entry` stores dictionary definitions independently of analyzed books.
  Its lookup key is `(language_code, lemma_hash)`, matching the normalized lemma
  hash used by `word`; the unique key includes source, part of speech, and sense
  rank. Definitions are not deleted when an analysis run is replaced.

## Worked example: *Malma station*

One saved run for Grimmory book `17` has language `sv`, 61,807 total words, and
uses Simplemma 2.0.0. Its `analysis_result` JSON includes 6,710 unique words,
3,918 sentences, and 33 chapters. In the examples below, `run_id` and `hon_id`
stand for the generated primary keys for that run and lemma.

| Table | Example values |
|---|---|
| `analysis_run` | `grimmory_book_id=17`, `title="Malma station"`, `language_code=sv`, `total_words=61807`, `lemmatizer=simplemma 2.0.0` |
| `analysis_result` | `name=analysis`, with the summary statistics and frequency lists in `payload`; `statistics.vocabulary_diversity` holds `mattr=47.83`, `window=500`, `version=1` |
| `word` | `id=hon_id`, `language_code=sv`, `lemma=hon`, `pos=UNKNOWN` |
| `book_word` | `analysis_run_id=run_id`, `word_id=hon_id`, `occurrences=2989`, `relative_frequency=0.0483602` |

The form tables explain how the lemma count is composed:

| `word_form.normalized_form` | `book_word_form.occurrences` |
|---|---:|
| `hon` | 2,229 |
| `henne` | 483 |
| `hennes` | 277 |
| **Total for `hon`** | **2,989** |

Each form is stored once in `word_form` under `hon_id`; `book_word_form` records
its count for `run_id`. `book_word` holds the run's full lexical counts, while
the frequency lists in `analysis_result` are presentation results and can
exclude stopwords.

The diagram on the Database tab is generated from this Mermaid source
with `python scripts/render_data_model.py`. Update the diagram layout in that
script when adding or changing relationships.
