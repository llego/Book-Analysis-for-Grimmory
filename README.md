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
transient; database persistence, the cross-book lemma index, and author MATTR
comparisons remain future work. For Swedish and Finnish, Simplemma 2.0.0 maps
recognized inflections to lemmas using dictionaries bundled with the package;
it needs no model download at runtime. The frequency table retains observed
word forms in a smaller variants column while ranking by lemma and combining
their counts; the top-terms chart also groups forms by lemma. Unknown forms fall
back to their normalized surface spelling. English keeps its existing
WordNet-based lemmatization and surface-word table. See [DESIGN.md](DESIGN.md)
for scope and architecture.

## Development

Enter the Nix development shell, install the locked Python dependencies, and
start the web UI:

```bash
nix develop
uv sync
uv run main.py --server --host 0.0.0.0 --port 8455
```

Configure the server-side Grimmory account in an untracked `.env` file (copy
`.env.example` and fill in the values), then start the app:

```bash
set -a
source .env
set +a
uv run main.py --server --host 0.0.0.0 --port 8455
```

Open `http://<server-hostname-or-tailnet-name>:8455` from a trusted device. For
example, the development instance on crisuflix is at
`http://crisuflix.tailnet.cri.su:8455/`. Do not expose this development server
publicly.

The Grimmory integration uses its REST API from the backend. The account should
have only the library and download access needed for analysis. No credentials
are sent to the browser. The app does not write to Grimmory or persist analysis
results in this initial slice; downloaded EPUBs are held only in memory except
for a short-lived temporary file required by the EPUB parser.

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
analyzes that book read-only; results are still transient:

```bash
uv run python scripts/capture_ui.py --book-id <book-id>
```

Screenshots can be read locally during UI review and may contain private book
metadata and analysis output; do not attach them to public issues.

## Project constraints

- Grimmory integration is read-only; never modify its metadata or library.
- Store companion data separately from Grimmory's database schema.
- Keep credentials out of tracked files.

## License

MIT
