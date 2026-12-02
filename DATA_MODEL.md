# Companion database model

This diagram describes the implemented tables in the companion-owned
`grimmory_book_analysis` database. It does not show Grimmory's schema. A
Grimmory book is identified by its external ID on `analysis_run`; no foreign key
or write path reaches Grimmory.

```mermaid
erDiagram
    ANALYSIS_RUN {
        string id PK
        string grimmory_book_id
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

    ANALYSIS_RUN ||--o{ ANALYSIS_RESULT : contains
    ANALYSIS_RUN ||--o{ ANALYSIS_RUN_AUTHOR : credits
    AUTHOR ||--o{ ANALYSIS_RUN_AUTHOR : links
    ANALYSIS_RUN ||--o{ BOOK_WORD : indexes
    WORD ||--o{ BOOK_WORD : occurs_as
    WORD ||--o{ WORD_FORM : has
    BOOK_WORD ||--o{ BOOK_WORD_FORM : counts
    WORD_FORM ||--o{ BOOK_WORD_FORM : observed_as
```

## Keys and interpretation

- `analysis_run` preserves each successful analysis, so reanalyzing a Grimmory
  book creates another run rather than overwriting history.
- `analysis_result` stores named JSON result payloads for a run.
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

Queued analysis jobs are future work and are not represented in this diagram.
