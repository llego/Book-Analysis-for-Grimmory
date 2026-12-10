# Word rarity

The word-rarity metric estimates how much of a book's content vocabulary is
rare in general-language reference corpora. It is computed locally during
analysis and stored in the saved statistics; the app never sends book text or
lemmas to an external service.

## Method

- Collect every word token whose surface form is not in the existing
  language-specific stopword list.
- Replace each token with its saved lemma.
- Look up the lemma's Zipf frequency with `wordfreq`, using the `large`
  wordlist. A Zipf score of 4.0 is about 10 occurrences per million; a score
  of 3.0 is about one per million.
- A content-word token is **rare** when its lemma's Zipf score is at or below
  `4.0`.
- A lemma with no entry in the reference list has a Zipf score of `0.0`. It
  counts as rare and is also reported separately as an unknown share, so
  archaic forms, proper nouns, OCR noise, and lemmatizer misses are visible.
- `rare_share` and `unknown_share` are percentages of eligible content-word
  tokens, not of all tokens. Stopwords are excluded from both the numerator
  and the denominator.
- `mean_zipf` is the token-weighted mean over known lemmas only. It is absent
  when every lemma is unknown to the reference.

The saved result also records the metric version, reference name and version,
wordlist, threshold, language, and token counts. The Book rankings tab exposes
`rare_share` as **Word rarity (rare share)**. The book analysis view shows the
score and notes the unknown share when it is non-zero. The Top 100 words table
shows each lemma's Wordfreq Zipf score and highlights scores at or below 4.0
as rare. The word cloud has an initially-off **Rare words only** switch that
uses those scores and composes with the distinctive and dictionary filters.
Because the word cloud is built from the top 100 rows, a distinctive lemma
outside the top 100 has no attached score and is omitted while the rare filter
is active. Analyses saved before per-word scores were added need reanalysis to
enable the switch.

## Words tab

The selected word profile shows two Zipf scores, each with its linear
equivalent in parentheses:

- **Library Zipf score** converts the observed library rate to the same
  logarithmic scale as the reference data: `log10(occurrences per billion)`,
  or equivalently `log10(frequency_per_million) + 3`. The parenthetical is the
  observed library frequency per million words. For example, 10 occurrences
  per million is 4.00 and 15,000 per million is 7.18. It is still a descriptive
  score for the analyzed library, not a general-language norm.
- **Wordfreq Zipf score** is the general-language reference score for the
  lemma, with the equivalent reference frequency per million words in
  parentheses (`10^(score - 3)`). It is not computed from the Grimmory library.
  A score of 0 means the lemma is not listed in the reference data.

The Wordfreq score covers analyzed words and definition-only dictionary
entries. The web process loads the selected language's reference list lazily
on first use and retains at most one language's list, releasing the previous
one when the selected language changes; a small per-lemma score cache remains.
The lookup is local and never sends lemma text to another service.

## Supported languages

The metric is scored for English, Swedish, and Finnish. Those languages also
have pinned lemmatizers and local reference data. Books with another language
code keep their other analysis results but store word rarity as unavailable.
They are not silently scored with English frequencies, because the analysis
pipeline lemmatizes those books with the English fallback.

## Comparison and versioning

Compare rare shares only within the same analysis language and compatible
`wordfreq` reference version and threshold. The metric version changes when
token eligibility, unknown handling, the threshold, or the mean formula
changes. Upgrading the reference data changes `reference_version` without
necessarily changing the metric version.

Existing analyses do not contain this field and need reanalysis. In the
library database tab, use the reanalyse-all action; the `new` mode intentionally
skips books that already have a saved analysis. MATTR cannot be backfilled
because token order is not retained. No word-rarity backfill is implemented;
reanalysis keeps every derived metric aligned with the current analyzer.

## Reference data and attribution

The reference frequencies come from
[`wordfreq`](https://github.com/rspeer/wordfreq/) 3.1.1. Its word lists are a
snapshot of general-language usage through about 2021.

`wordfreq` is Copyright 2022 Robyn Speer. Its code is distributed under the
Apache License 2.0. Its data files are distributed under the Creative Commons
Attribution-ShareAlike 4.0 license. The data is derived in part from Google
Books Ngrams, OpenSubtitles, SUBTLEX, Wikipedia, ParaCrawl, Twitter, Reddit,
news, web crawls, the Leeds Internet Corpus, and other sources; see the
`wordfreq` README and `NOTICE.md` for the full attribution and source terms.
Robyn Speer must be credited as Robyn Speer. If you use the metric in academic
work, cite:

> Robyn Speer. (2022). rspeer/wordfreq: v3.0 (v3.0.2).
> <https://doi.org/10.5281/zenodo.7199437>

The application source remains MIT. The CC BY-SA terms apply to the bundled
reference data, not to the application code.

## Runtime data

The `wordfreq` wheel contains lists for more than 40 languages and is about
57 MB compressed. The Docker build keeps only the large English, Swedish, and
Finnish lists (about 8 MB) because the application only scores those languages.
The data stays in the image and is not imported into MariaDB.

## Limitations

- Reference frequencies are corpus-wide estimates, not judgments about a
  particular book's style.
- Proper nouns, invented words, and OCR errors often have no reference entry
  and therefore increase both the rare share and the unknown share.
- Finnish and Swedish lemmatization is dictionary-based and context-free;
  words that Simplemma cannot resolve may remain inflected and appear unknown.
- The threshold is a fixed heuristic chosen for readability, not a
  statistically derived cutoff.
