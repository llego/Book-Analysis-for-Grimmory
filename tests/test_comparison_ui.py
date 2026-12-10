"""Browser checks for tab navigation and saved-book comparisons."""

import json
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright


INDEX_HTML = (Path(__file__).parents[1] / "web/static/index.html").read_text(encoding="utf-8")
LIBRARY = [
    {"id": 1, "title": "Alpha", "author": "Ada", "language": "en", "supported": True},
    {"id": 2, "title": "Beta", "author": "Bea", "language": "fi", "supported": True},
]
COMPARISONS = [
    {"book_id": "1", "title": "Alpha", "author": "Ada", "language": "en",
     "statistics": {
         "total_words": 100,
         "unique_words": 35,
         "total_chapters": 2,
         "vocabulary_diversity": {
             "metric": "lemma_mattr", "version": 1, "available": True,
             "mattr": 42.5, "window": 500, "tokens": 1000, "windows": 501,
         },
         "word_rarity": {
             "metric": "wordfreq_rare_share", "version": 1,
             "reference": "wordfreq", "reference_version": "3.1.1",
             "wordlist": "large", "threshold": 4.0, "available": True,
             "tokens": 400, "known_tokens": 380, "unknown_tokens": 20,
             "rare_share": 12.4, "unknown_share": 5.0, "mean_zipf": 5.2,
             "reason": None,
         },
     }},
    {"book_id": "2", "title": "Beta", "author": "Bea", "language": "fi",
     "statistics": {
         "total_words": 200,
         "unique_words": 60,
         "total_chapters": 3,
         "vocabulary_diversity": {
             "metric": "lemma_mattr", "version": 1, "available": True,
             "mattr": 55.0, "window": 500, "tokens": 2000, "windows": 1501,
         },
         "word_rarity": {
             "metric": "wordfreq_rare_share", "version": 1,
             "reference": "wordfreq", "reference_version": "3.1.1",
             "wordlist": "large", "threshold": 4.0, "available": True,
             "tokens": 300, "known_tokens": 250, "unknown_tokens": 50,
             "rare_share": 31.5, "unknown_share": 16.67, "mean_zipf": 4.4,
             "reason": None,
         },
     }},
    {"book_id": "3", "title": "Former book", "author": "Cee", "language": "fi",
     "statistics": {
         "total_words": 200,
         "unique_words": None,
         "total_chapters": 1,
         "vocabulary_diversity": {
             "metric": "lemma_mattr", "version": 1, "available": False,
             "reason": "book_shorter_than_window", "window": 500,
             "tokens": 200, "windows": None, "mattr": None,
         },
         "word_rarity": {
             "metric": "wordfreq_rare_share", "version": 1,
             "reference": "wordfreq", "reference_version": "3.1.1",
             "wordlist": "large", "threshold": 4.0, "available": False,
             "reason": "no_content_words", "tokens": 0,
             "rare_share": None, "unknown_share": None, "mean_zipf": None,
         },
     }},
]

ZIPF_SERIES = [
    {"rank_min": 1, "rank_max": 1, "rank": 1.0, "lemma_count": 1,
     "occurrences": 40, "sample_lemma": "the", "sample_rank": 1,
     "average_count": 40.0, "frequency_per_million": 400000.0},
    {"rank_min": 2, "rank_max": 3, "rank": 2.45, "lemma_count": 2,
     "occurrences": 40, "sample_lemma": "of", "sample_rank": 2,
     "average_count": 20.0, "frequency_per_million": 200000.0},
    {"rank_min": 4, "rank_max": 5, "rank": 4.47, "lemma_count": 2,
     "occurrences": 20, "sample_lemma": "to", "sample_rank": 4,
     "average_count": 10.0, "frequency_per_million": 100000.0},
    {"rank_min": 6, "rank_max": 10, "rank": 7.75, "lemma_count": 4,
     "occurrences": 20, "sample_lemma": "word", "sample_rank": 6,
     "average_count": 5.0, "frequency_per_million": 50000.0},
]
ZIPF_TOP_LEMMAS = [
    {"lemma": "the", "rank": 1, "occurrences": 40, "frequency_per_million": 400000.0},
    {"lemma": "and", "rank": 2, "occurrences": 30, "frequency_per_million": 300000.0},
    {"lemma": "of", "rank": 3, "occurrences": 20, "frequency_per_million": 200000.0},
    {"lemma": "to", "rank": 4, "occurrences": 10, "frequency_per_million": 100000.0},
    {"lemma": "a", "rank": 5, "occurrences": 10, "frequency_per_million": 100000.0},
]
ZIPF_LANGUAGES = [
    {"language": "en", "books": 2, "total_tokens": 1000},
    {"language": "fi", "books": 1, "total_tokens": 500},
]
ZIPF_DISTINCTIVE = {
    "available": True,
    "peer_books": 3,
    "minimum_occurrences": 5,
    "minimum_lift": 2,
    "lemmas": {},
    "distinctive_lemmas": [
        {"lemma": lemma, "word": lemma, "count": count,
         "relative_frequency": 10.0, "lift": lift, "zipf_rank": rank,
         "frequency_per_million": frequency}
        for lemma, count, rank, frequency, lift in [
            ("zeta", 15, 6, 50000.0, 3.1),
            ("kappa", 14, 7, 45000.0, 3.0),
            ("lambda", 13, 8, 40000.0, 2.9),
            ("omega", 12, 9, 35000.0, 2.8),
            ("sigma", 11, 10, 30000.0, 2.7),
        ]
    ],
}


WORDS_RESULTS = [
    {
        "lemma": "lemon", "language": "en", "parts_of_speech": ["NOUN"],
        "occurrences": 75, "book_count": 3, "match": "form", "matched_form": "lemons",
    },
    {
        "lemma": "lemonade", "language": "en", "parts_of_speech": ["NOUN"],
        "occurrences": 12, "book_count": 1, "match": "lemma", "matched_form": None,
    },
]
WORD_PROFILE = {
    "lemma": "lemon",
    "language": "en",
    "in_library": True,
    "definition_only": False,
    "parts_of_speech": [{"pos": "NOUN", "occurrences": 75}],
    "forms": [
        {"form": "lemon", "count": 50, "book_count": 2, "eligible": True},
        {"form": "lemons", "count": 15, "book_count": 1, "eligible": True},
        {"form": "the", "count": 10, "book_count": 1, "eligible": False},
    ],
    "forms_truncated": False,
    "books": [
        {
            "book_id": "1", "title": "Alpha", "author": "Ada", "language": "en",
            "created_at": "2026-12-05T12:00:00Z", "total_words": 1000,
            "occurrences": 50, "frequency_per_million": 50000.0, "share_percentage": 5.0,
            "content_occurrences": 50, "content_frequency_per_million": 50000.0,
            "forms": [{"form": "lemon", "count": 50, "eligible": True}],
            "forms_truncated": False, "cohort": "wordnet 3.0",
            "comparison_status": "available", "peer_books": 3,
            "distinctive": True, "lift": 3.5, "peer_frequency_per_million": 14286.0,
            "peer_books_containing": 2,
        },
        {
            "book_id": "2", "title": "Beta", "author": "Bea", "language": "en",
            "created_at": "2026-12-05T12:00:00Z", "total_words": 2000,
            "occurrences": 15, "frequency_per_million": 7500.0, "share_percentage": 0.75,
            "content_occurrences": 15, "content_frequency_per_million": 7500.0,
            "forms": [{"form": "lemons", "count": 15, "eligible": True}],
            "forms_truncated": False, "cohort": "wordnet 3.0",
            "comparison_status": "available", "peer_books": 3,
            "distinctive": False, "lift": 1.2, "peer_frequency_per_million": 6250.0,
            "peer_books_containing": 2,
        },
        {
            "book_id": "3", "title": "Former", "author": "Cee", "language": "en",
            "created_at": "2026-12-05T12:00:00Z", "total_words": 1000,
            "occurrences": 10, "frequency_per_million": 10000.0, "share_percentage": 1.0,
            "content_occurrences": 0, "content_frequency_per_million": 0.0,
            "forms": [{"form": "the", "count": 10, "eligible": False}],
            "forms_truncated": False, "cohort": "wordnet 3.0",
            "comparison_status": "filtered", "peer_books": 3,
            "distinctive": False, "lift": None, "peer_frequency_per_million": None,
            "peer_books_containing": None,
        },
    ],
    "summary": {
        "book_count": 3, "language_books": 4, "coverage_percentage": 75.0,
        "total_occurrences": 75, "content_occurrences": 65,
        "content_frequency_per_million": 13000.0,
        "median_book_frequency_per_million": 10000.0, "top_three_share_percentage": 100.0,
        "library_rank": 4, "library_percentile": 95.0,
        "frequency_per_million": 15000.0, "library_zipf_score": 7.18,
        "library_total_tokens": 5000, "unique_lemmas": 80,
    },
    "wordfreq_zipf": 3.6,
    "wordfreq_zipf_version": "3.1.1",
    "distinctiveness": {
        "status": "available", "reason": None,
        "comparable_books": 2, "distinctive_books": 1, "filtered_books": 1,
        "insufficient_peer_books": 0, "unprepared_books": 0,
        "minimum_occurrences": 5, "minimum_lift": 2.0, "minimum_peer_books": 3,
        "cohorts": ["wordnet 3.0"], "max_lift": 3.5, "max_lift_book": "Alpha",
    },
    "definitions": {
        "available": True,
        "reason": None,
        "source": {
            "name": "wordnet", "label": "WordNet", "version": "2026-12-01.1",
            "license": "WordNet 3.0 license (Princeton University)",
            "license_url": "https://wordnet.princeton.edu/license-and-commercial-use",
            "url": "https://wordnet.princeton.edu/", "entry_count": 117659,
        },
        "senses": [
            {
                "pos": "NOUN",
                "definition": "A yellow citrus fruit with an acid juicy pulp.",
                "examples": ["a slice of lemon"],
                "synonyms": ["lemon tree"],
                "source_url": None,
            },
            {
                "pos": "NOUN",
                "definition": "Something that is unsatisfactory or disappointing.",
                "examples": [],
                "synonyms": [],
                "source_url": None,
            },
        ],
        "truncated": False,
    },
}


DEFINITION_ONLY_PROFILE = {
    "lemma": "lemur",
    "language": "en",
    "in_library": False,
    "definition_only": True,
    "wordfreq_zipf": 2.3,
    "wordfreq_zipf_version": "3.1.1",
    "definitions": {
        "available": True,
        "reason": None,
        "source": {
            "name": "wordnet", "label": "WordNet", "version": "20261201.19016f83ef4a",
            "license": "WordNet 3.0 license (Princeton University)",
            "license_url": "https://wordnet.princeton.edu/license-and-commercial-use",
            "url": "https://wordnet.princeton.edu/", "entry_count": 1,
        },
        "senses": [{
            "pos": "NOUN",
            "definition": "A small primate with a pointed snout and a long tail.",
            "examples": ["a lemur in the tree"],
            "synonyms": [],
            "source_url": None,
        }],
        "truncated": False,
    },
}
DEFINITION_ONLY_RESULT = {
    "lemma": "lemur",
    "language": "en",
    "parts_of_speech": ["NOUN"],
    "occurrences": 0,
    "book_count": 0,
    "match": "lemma",
    "matched_form": None,
    "in_library": False,
    "definition_only": True,
    "definition_preview": "A small primate with a pointed snout and a long tail.",
}


def zipf_library(language="en", books=2, total_tokens=1000):
    return {
        "language": language,
        "books": books,
        "bins_per_decade": 10,
        "total_tokens": total_tokens,
        "unique_lemmas": 22,
        "top_lemmas": ZIPF_TOP_LEMMAS,
        "series": ZIPF_SERIES,
    }


def zipf_book(book_id, title, language, total_tokens=100):
    return {
        "book_id": str(book_id),
        "title": title,
        "language": language,
        "bins_per_decade": 10,
        "book": {
            "total_tokens": total_tokens,
            "unique_lemmas": 8,
            "top_lemmas": ZIPF_TOP_LEMMAS,
            "series": ZIPF_SERIES,
        },
    }


@pytest.fixture
def browser_page():
    chromium = shutil.which("chromium")
    if not chromium:
        pytest.skip("Chromium is available in the x86_64 Nix dev shell")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=chromium)
        context = browser.new_context(viewport={"width": 1100, "height": 800})
        page = context.new_page()
        yield page
        context.close()
        browser.close()


@pytest.fixture
def ui_origin():
    """Serve fixture content for a new tab's initial, unintercepted request."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ("/", "/books", "/rankings", "/words", "/library-analysis", "/database") or path.startswith("/books/"):
                body = INDEX_HTML.encode()
                content_type = "text/html"
            elif path == "/api/books":
                body = json.dumps({"books": LIBRARY}).encode()
                content_type = "application/json"
            elif path == "/api/library-analysis":
                body = b'{"batch": null}'
                content_type = "application/json"
            elif path.endswith("/analysis/latest"):
                book_id = int(path.split("/")[3])
                book = next(book for book in LIBRARY if book["id"] == book_id)
                body = json.dumps({
                    "persisted": True,
                    "book": {"title": book["title"]},
                    "analysis": {"statistics": {"total_words": book_id * 100}, "frequencies": []},
                }).encode()
                content_type = "application/json"
            elif path.endswith("/distinctive-lemmas"):
                body = b'{"available": false, "reason": "Not enough books"}'
                content_type = "application/json"
            elif path.endswith("/dictionary-coverage"):
                body = b'{"available": false, "reason": "No definition data is imported for this language."}'
                content_type = "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()


def mock_app(page, *, comparisons=None, fail_first=False, path="/", library=None,
             origin="http://book-analysis.test", public_url=None, author_ids=None,
             distinctive=None, word_results=None, word_profile=None, languages=None,
             dictionary_languages=None, diversity=None, latest_total_words=None,
             lemma_frequencies=None, dictionary_coverage=None, fail_dictionary=False,
             rarity=None):
    comparison_requests = 0
    requests = []
    library = LIBRARY if library is None else library

    def handle(route):
        nonlocal comparison_requests
        path = urlsplit(route.request.url).path
        requests.append((route.request.method, path))
        if path in ("/", "/books", "/rankings", "/words", "/library-analysis", "/database") or (
            path.startswith("/books/") and path.removeprefix("/books/").isdigit()
        ):
            route.fulfill(status=200, content_type="text/html", body=INDEX_HTML)
            return
        if path == "/api/books":
            payload = {"books": library}
            if public_url is not None:
                payload["grimmory_public_url"] = public_url
            if author_ids is not None:
                payload["grimmory_author_ids"] = author_ids
        elif path == "/api/library-analysis":
            payload = {"batch": None}
        elif path == "/api/words/search":
            payload = {"results": WORDS_RESULTS if word_results is None else word_results}
        elif path == "/api/dictionary/languages":
            payload = {
                "languages": [] if dictionary_languages is None else dictionary_languages
            }
        elif path == "/api/words/profile":
            if word_profile is None:
                requested = parse_qs(urlsplit(route.request.url).query)
                payload = {
                    **WORD_PROFILE,
                    "lemma": requested.get("lemma", [WORD_PROFILE["lemma"]])[0],
                    "language": requested.get("language", [WORD_PROFILE["language"]])[0],
                }
            else:
                payload = word_profile
        elif path == "/api/analysis/books":
            comparison_requests += 1
            if fail_first and comparison_requests == 1:
                route.fulfill(status=503, content_type="application/json", body='{"detail":"Storage unavailable"}')
                return
            payload = {"books": COMPARISONS if comparisons is None else comparisons}
        elif path.endswith("/analysis/latest"):
            book_id = int(path.split("/")[3])
            book = next(book for book in library if book["id"] == book_id)
            statistics = {
                "total_words": latest_total_words if latest_total_words is not None else book_id * 100
            }
            if diversity is not None:
                statistics["vocabulary_diversity"] = diversity
            if rarity is not None:
                statistics["word_rarity"] = rarity
            payload = {
                "persisted": True,
                "book": {"title": book["title"], "language": book["language"]},
                "analysis": {
                    "statistics": statistics,
                    "frequencies": [],
                    "lemma_frequencies": [] if lemma_frequencies is None else lemma_frequencies,
                    "lemmatizer": {"language": book["language"]},
                },
            }
        elif path == "/api/database/overview":
            payload = {
                "refreshed_at": "2026-12-05T12:00:00+00:00",
                "summary": {
                    "data_bytes": 0, "index_bytes": 0, "total_bytes": 0,
                    "analyzed_books": 0, "lemmas": 0, "word_forms": 0,
                    "total_words": 0, "last_analysis": None,
                },
                "languages": [],
                "tables": [],
            }
        elif path == "/api/library/zipf":
            requested = parse_qs(urlsplit(route.request.url).query).get("language", [None])[0]
            if requested is None:
                payload = {"languages": ZIPF_LANGUAGES if languages is None else languages}
            elif requested == "fi":
                payload = zipf_library("fi", books=1, total_tokens=500)
            else:
                payload = zipf_library(requested)
        elif path.endswith("/zipf"):
            book_id = int(path.split("/")[3])
            book = next(book for book in library if book["id"] == book_id)
            payload = zipf_book(book_id, book["title"], book["language"], book_id * 100)
        elif path.endswith("/distinctive-lemmas"):
            payload = distinctive if distinctive is not None else {
                "available": False, "reason": "Not enough books",
            }
        elif path.endswith("/dictionary-coverage"):
            if fail_dictionary:
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body='{"detail":"Unavailable"}',
                )
                return
            payload = dictionary_coverage if dictionary_coverage is not None else {
                "available": False,
                "reason": "No definition data is imported for this language.",
            }
        else:
            route.fulfill(status=404, body="Not found")
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    page.context.route("**/*", handle)
    page.goto(f"{origin}{path}", wait_until="domcontentloaded")
    expect(page.locator("#book-picker-trigger")).to_be_enabled()
    return requests


def hold_distinctive_comparisons(page):
    page.add_init_script("""(() => {
      const originalFetch = window.fetch.bind(window);
      const pending = {};
      window.finishDistinctive = (id, payload, status = 200) => {
        pending[id](new Response(JSON.stringify(payload), {
          status, headers: { 'Content-Type': 'application/json' },
        }));
      };
      window.fetch = (url, options) => {
        if (typeof url !== 'string') return originalFetch(url, options);
        const match = /^\\/api\\/books\\/(\\d+)\\/(analysis\\/latest|distinctive-lemmas)$/.exec(url);
        if (!match) return originalFetch(url, options);
        const [, id, endpoint] = match;
        if (endpoint === 'distinctive-lemmas') {
          return new Promise(resolve => { pending[id] = resolve; });
        }
        const lemma = id === '1' ? 'alpha' : 'beta';
        return Promise.resolve(new Response(JSON.stringify({
          persisted: true,
          book: { title: lemma, language: 'en' },
          analysis: {
            statistics: { total_words: 100 },
            lemma_frequencies: [{
              lemma, word: lemma, count: 10, forms: [{ word: lemma, count: 10 }],
            }],
            lemmatizer: { language: 'en' },
          },
        }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      };
    })();""")


def distinctive_result(lemma):
    stats = {"distinctive": True, "peer_rate_per_10000": 5.0, "lift": 3.0}
    return {
        "available": True,
        "peer_books": 208,
        "minimum_occurrences": 5,
        "minimum_lift": 2,
        "lemmas": {lemma: stats},
        "distinctive_lemmas": [{"lemma": lemma, "word": lemma, "count": 10, **stats}],
    }


def test_distinctive_loading_bar_tracks_the_selected_book(browser_page):
    page = browser_page
    hold_distinctive_comparisons(page)
    mock_app(page, path="/books/1")
    progress = page.get_by_role("progressbar", name="Finding distinctive words")
    toggle = page.get_by_role("switch", name="Distinctive to this book")
    expect(page.locator("#word-cloud")).to_contain_text("alpha")
    expect(progress).to_be_visible()
    assert progress.get_attribute("aria-valuenow") is None
    expect(toggle).to_be_disabled()
    expect(page.locator("#word-cloud-filter-note")).to_have_text("Finding distinctive words…")

    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Beta — Bea").click()
    expect(page.locator("#word-cloud")).to_contain_text("beta")
    expect(progress).to_be_visible()
    page.evaluate("""async ([id, result]) => {
      window.finishDistinctive(id, result);
      await new Promise(requestAnimationFrame);
    }""", ["1", distinctive_result("alpha")])
    expect(progress).to_be_visible()
    expect(toggle).to_be_disabled()

    page.evaluate("([id, result]) => window.finishDistinctive(id, result)",
                  ["2", distinctive_result("beta")])
    expect(progress).to_be_hidden()
    expect(toggle).to_be_enabled()
    expect(toggle).to_have_attribute("aria-checked", "true")
    expect(page.locator("#word-cloud-filter-note")).to_have_text(
        "Used 5+ times here and at least 2× as often as in 208 other books, on average."
    )
    expect(page.locator("#word-cloud-caption")).to_have_count(0)
    expect(page.locator("#word-cloud")).to_contain_text("beta")

    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "false")
    expect(page.locator("#word-cloud-filter-note")).to_be_hidden()


def test_old_distinctive_result_does_not_restore_cloud_during_reanalysis(browser_page):
    page = browser_page
    hold_distinctive_comparisons(page)
    mock_app(page, path="/books/1")
    expect(page.locator("#distinctive-progress")).to_be_visible()
    page.evaluate("""() => {
      const originalFetch = window.fetch;
      window.fetch = (url, options) => {
        if (typeof url === 'string' && url.endsWith('/analyze')) {
          return new Promise(resolve => {
            window.finishReanalysis = () => resolve(new Response(JSON.stringify({
              book: { title: 'Alpha' },
              analysis: {
                statistics: { total_words: 100 },
                lemma_frequencies: [{ lemma: 'alpha', word: 'alpha', count: 10 }],
              },
            }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
          });
        }
        if (typeof url === 'string' && url.startsWith('/api/analysis/progress/')) {
          return Promise.resolve(new Response('{"stage":"complete"}', {
            status: 200, headers: { 'Content-Type': 'application/json' },
          }));
        }
        return originalFetch(url, options);
      };
    }""")
    page.get_by_role("button", name="Analyze book", exact=True).click()
    expect(page.locator("#analysis-progress")).to_be_visible()
    expect(page.locator("#word-cloud-section")).to_be_hidden()
    page.evaluate("""async result => {
      window.finishDistinctive('1', result);
      await new Promise(requestAnimationFrame);
    }""", distinctive_result("alpha"))
    expect(page.locator("#word-cloud-section")).to_be_hidden()

    page.evaluate("window.finishReanalysis()")
    expect(page.locator("#distinctive-progress")).to_be_visible()
    page.evaluate("result => window.finishDistinctive('1', result)", distinctive_result("alpha"))
    expect(page.locator("#distinctive-progress")).to_be_hidden()


@pytest.mark.parametrize(("status", "payload", "message"), [
    (503, {"detail": "Unavailable"}, "Could not load the distinctive comparison for this book."),
    (200, {"available": False, "reason": "Not enough books"}, "Not enough books"),
])
def test_distinctive_loading_bar_clears_on_failure_or_unavailability(
    browser_page, status, payload, message
):
    page = browser_page
    hold_distinctive_comparisons(page)
    mock_app(page, path="/books/1")
    progress = page.get_by_role("progressbar", name="Finding distinctive words")
    expect(progress).to_be_visible()
    page.evaluate("([status, payload]) => window.finishDistinctive('1', payload, status)",
                  [status, payload])
    expect(progress).to_be_hidden()
    expect(page.locator("#word-cloud-filter-note")).to_have_text(message)
    expect(page.get_by_role("switch", name="Distinctive to this book")).to_be_disabled()
    expect(page.locator("#word-cloud")).to_contain_text("alpha")


WORDNET_COVERAGE = {
    "available": True,
    "language": "en",
    "source": {"name": "wordnet", "label": "WordNet", "version": "3.0"},
    "checked": 3,
    "matched": 2,
    "lemmas": ["alpha", "beta"],
}


def dictionary_lemma_rows():
    return [
        {"lemma": "alpha", "word": "alpha", "count": 10, "zipf": 5.2,
         "forms": [{"word": "alpha", "count": 10}]},
        {"lemma": "beta", "word": "beta", "count": 8, "zipf": 2.0,
         "forms": [{"word": "beta", "count": 8}]},
        {"lemma": "gamma", "word": "gamma", "count": 6, "zipf": 0.0,
         "forms": [{"word": "gamma", "count": 6}]},
    ]


def test_top_words_show_wordfreq_zipf_scores(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", lemma_frequencies=dictionary_lemma_rows())

    expect(page.locator("#frequencies")).to_contain_text("Wordfreq Zipf score")
    expect(page.locator("#frequency-section .footnote a")).to_have_attribute(
        "href", "https://github.com/rspeer/wordfreq"
    )
    alpha_row = page.locator("#frequencies tr", has_text="alpha")
    beta_row = page.locator("#frequencies tr", has_text="beta")
    gamma_row = page.locator("#frequencies tr", has_text="gamma")
    expect(alpha_row.locator(".lemma-zipf")).to_have_text("5.20")
    expect(beta_row.locator(".lemma-zipf")).to_have_text("2.00")
    expect(gamma_row.locator(".lemma-zipf")).to_have_text("0.00")
    expect(alpha_row.locator(".lemma-zipf-rare")).to_have_count(0)
    expect(beta_row.locator(".lemma-zipf-rare")).to_have_count(1)
    expect(gamma_row.locator(".lemma-zipf-rare")).to_have_count(1)


def test_rare_words_toggle_filters_the_word_cloud(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", lemma_frequencies=dictionary_lemma_rows())
    toggle = page.get_by_role("switch", name="Rare words only")

    expect(toggle).to_be_enabled()
    expect(page.locator("#word-cloud")).to_contain_text("alpha")
    expect(page.locator("#word-cloud")).to_contain_text("gamma")

    toggle.click()

    expect(toggle).to_have_attribute("aria-checked", "true")
    expect(page.locator("#word-cloud")).not_to_contain_text("alpha")
    expect(page.locator("#word-cloud")).to_contain_text("beta")
    expect(page.locator("#word-cloud")).to_contain_text("gamma")
    expect(page.locator("#word-cloud-rarity-note")).to_have_text(
        "Showing 2 words from the top 100 with a Wordfreq Zipf score at or below 4."
    )

    toggle.click()

    expect(toggle).to_have_attribute("aria-checked", "false")
    expect(page.locator("#word-cloud")).to_contain_text("alpha")
    expect(page.locator("#word-cloud-rarity-note")).to_be_hidden()


def test_rare_words_toggle_is_disabled_without_reference_scores(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/books/1",
        lemma_frequencies=[{
            "lemma": "alpha", "word": "alpha", "count": 10,
            "forms": [{"word": "alpha", "count": 10}],
        }],
    )
    toggle = page.get_by_role("switch", name="Rare words only")

    expect(toggle).to_be_disabled()
    assert "Reanalyze" in toggle.get_attribute("title")


def test_dictionary_toggle_filters_word_cloud_and_marks_table(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/books/1",
        lemma_frequencies=dictionary_lemma_rows(),
        dictionary_coverage=WORDNET_COVERAGE,
    )
    toggle = page.get_by_role("switch", name="In dictionary")

    expect(toggle).to_be_enabled()
    expect(page.locator("#word-cloud")).to_contain_text("gamma")
    expect(page.locator("#word-cloud-dictionary-note")).to_be_hidden()
    expect(page.locator("#frequency-dictionary-legend")).to_be_visible()
    gamma_row = page.locator("#frequencies tr", has_text="gamma")
    expect(gamma_row.locator(".dictionary-missing")).to_have_attribute(
        "aria-label", "Not found in WordNet"
    )
    alpha_row = page.locator("#frequencies tr", has_text="alpha")
    expect(alpha_row.locator(".dictionary-missing")).to_have_count(0)

    toggle.click()

    expect(toggle).to_have_attribute("aria-checked", "true")
    expect(page.locator("#word-cloud")).to_contain_text("alpha")
    expect(page.locator("#word-cloud")).not_to_contain_text("gamma")
    expect(page.locator("#word-cloud-dictionary-note")).to_have_text(
        "Showing 2 words found in WordNet."
    )
    expect(gamma_row.locator(".dictionary-missing")).to_have_count(1)

    toggle.click()

    expect(toggle).to_have_attribute("aria-checked", "false")
    expect(page.locator("#word-cloud")).to_contain_text("gamma")
    expect(page.locator("#word-cloud-dictionary-note")).to_be_hidden()


def test_dictionary_toggle_is_disabled_when_coverage_is_unavailable(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/books/1",
        lemma_frequencies=dictionary_lemma_rows(),
        dictionary_coverage={
            "available": False,
            "reason": "No definition data is imported for this language.",
        },
    )
    toggle = page.get_by_role("switch", name="In dictionary")

    expect(toggle).to_be_disabled()
    expect(page.locator("#word-cloud-dictionary-note")).to_have_text(
        "No definition data is imported for this language."
    )
    expect(page.locator("#frequency-dictionary-legend")).to_be_hidden()
    expect(page.locator("#frequencies .dictionary-missing")).to_have_count(0)


def test_dictionary_coverage_failure_disables_the_filter(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/books/1",
        lemma_frequencies=dictionary_lemma_rows(),
        fail_dictionary=True,
    )
    toggle = page.get_by_role("switch", name="In dictionary")

    expect(toggle).to_be_disabled()
    expect(page.locator("#word-cloud-dictionary-note")).to_have_text(
        "Could not load dictionary coverage for this book."
    )
    expect(page.locator("#frequencies .dictionary-missing")).to_have_count(0)


def test_dictionary_filter_composes_with_distinctive_filter(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/books/1",
        lemma_frequencies=dictionary_lemma_rows(),
        dictionary_coverage=WORDNET_COVERAGE,
        distinctive={
            "available": True,
            "peer_books": 3,
            "minimum_occurrences": 5,
            "minimum_lift": 2,
            "lemmas": {},
            "distinctive_lemmas": [
                {"lemma": "alpha", "word": "alpha", "count": 10, "in_dictionary": True},
                {"lemma": "gamma", "word": "gamma", "count": 6, "in_dictionary": False},
            ],
        },
    )
    distinctive_toggle = page.get_by_role("switch", name="Distinctive to this book")
    dictionary_toggle = page.get_by_role("switch", name="In dictionary")
    expect(distinctive_toggle).to_be_enabled()
    expect(distinctive_toggle).to_have_attribute("aria-checked", "true")
    expect(dictionary_toggle).to_be_enabled()

    expect(page.locator("#word-cloud")).to_contain_text("alpha")
    expect(page.locator("#word-cloud")).to_contain_text("gamma")
    expect(page.locator("#word-cloud")).not_to_contain_text("beta")

    dictionary_toggle.click()
    expect(page.locator("#word-cloud")).to_contain_text("alpha")
    expect(page.locator("#word-cloud")).not_to_contain_text("gamma")
    expect(page.locator("#word-cloud-dictionary-note")).to_have_text(
        "Showing 1 word that is both distinctive to this book and found in WordNet."
    )
    expect(page.locator("#frequencies tr", has_text="gamma").locator(
        ".dictionary-missing"
    )).to_have_count(1)


def test_comparison_tab_keyboard_filters_rankings_and_preserves_selection(browser_page):
    page = browser_page
    mock_app(page)
    analysis_tab = page.get_by_role("tab", name="Book details")
    comparison_tab = page.get_by_role("tab", name="Book rankings")
    analysis_tab.focus()
    page.keyboard.press("ArrowRight")
    expect(comparison_tab).to_be_focused()
    expect(comparison_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#panel-analysis")).to_be_hidden()
    expect(page.locator("#ranking-section")).to_be_visible()

    rows = page.locator("#ranking-table tbody tr")
    expect(rows).to_have_count(3)
    sort_header = page.locator("#ranking-table th[aria-sort]")
    sort_button = page.locator("#ranking-sort")
    expect(sort_header).to_have_attribute("aria-sort", "descending")
    expect(sort_button).to_have_text("↓")
    expect(sort_button).to_have_attribute(
        "aria-label", "Sort by Words: highest first; switch to lowest first"
    )
    assert rows.locator("td:first-child").all_text_contents() == ["1", "1", "3"]
    assert "Beta" in rows.nth(0).inner_text()
    expect(rows.nth(0).locator(".ranking-author")).to_have_text("Bea")
    assert "Former book" in rows.nth(1).inner_text()
    expect(page.locator("#comparison-chart-section")).to_have_count(0)
    expect(rows.locator(".bar-fill")).to_have_count(3)
    assert rows.locator(".bar-fill").evaluate_all("bars => bars.map(bar => bar.style.width)") == [
        "100%", "100%", "50%"
    ]

    page.locator('label[for="comparison-metric-unique_words"]').click()
    expect(rows).to_have_count(2)
    expect(page.locator("#comparison-status")).to_contain_text("1 book has no saved value")
    expect(page.locator("#ranking-note")).to_contain_text("Distinct word count")
    sort_button.focus()
    page.keyboard.press("Enter")
    expect(sort_button).to_be_focused()
    expect(sort_header).to_have_attribute("aria-sort", "ascending")
    expect(sort_button).to_have_text("↑")
    expect(sort_button).to_have_attribute(
        "aria-label", "Sort by Unique words: lowest first; switch to highest first"
    )
    assert page.evaluate("new URLSearchParams(location.search).get('order')") == "ascending"
    assert "Alpha" in rows.nth(0).inner_text()
    widths = rows.locator(".bar-fill").evaluate_all(
        "bars => bars.map(bar => parseFloat(bar.style.width))"
    )
    assert widths == pytest.approx([35 / 60 * 100, 100])
    sort_button.click()
    expect(sort_header).to_have_attribute("aria-sort", "descending")
    assert page.evaluate("new URLSearchParams(location.search).get('order')") is None
    assert "Beta" in rows.nth(0).inner_text()
    sort_button.click()
    page.locator('label[for="comparison-language-fi"]').click()
    page.locator("#comparison-search").fill("bea")
    expect(rows).to_have_count(1)
    page.get_by_role("link", name="Beta", exact=True).click()
    expect(analysis_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#book-title")).to_have_text("Beta")

    comparison_tab.click()
    expect(page.locator("#comparison-search")).to_have_value("bea")
    expect(page.get_by_role("radio", name="Finnish")).to_be_checked()
    expect(rows).to_have_count(1)
    page.keyboard.press("Home")
    expect(analysis_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#book-title")).to_have_text("Beta")


def test_comparison_empty_error_retry_and_mobile_layout(browser_page):
    page = browser_page
    page.set_viewport_size({"width": 360, "height": 800})
    mock_app(page, comparisons=[], fail_first=True)
    page.get_by_role("tab", name="Book rankings").click()
    expect(page.locator("#comparison-status")).to_contain_text("Storage unavailable")
    expect(page.locator("#comparison-retry")).to_be_visible()
    page.locator("#comparison-retry").click()
    expect(page.locator("#comparison-status")).to_contain_text("No saved analyses yet")
    expect(page.locator("#ranking-section")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_comparison_mobile_ranking_shows_values_without_horizontal_scroll(browser_page):
    page = browser_page
    page.set_viewport_size({"width": 360, "height": 800})
    mock_app(page)
    page.get_by_role("tab", name="Book rankings").click()
    expect(page.locator("#ranking-table tbody tr")).to_have_count(3)
    expect(page.locator("#ranking-table tbody tr").first.locator("td:last-child")).to_be_visible()
    expect(page.locator("#ranking-table .ranking-author").first).to_be_visible()
    expect(page.locator("#ranking-table .bar-track").first).to_be_visible()
    expect(page.locator("#ranking-sort")).to_be_visible()
    assert page.locator("#ranking-table").evaluate("element => element.scrollWidth <= element.clientWidth")

    page.locator('label[for="comparison-metric-mattr"]').click()
    expect(page.locator("#ranking-table tbody tr")).to_have_count(2)
    assert page.locator("#ranking-table").evaluate("element => element.scrollWidth <= element.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_comparison_bars_handle_all_zero_values(browser_page):
    page = browser_page
    comparisons = [
        {"book_id": str(book["id"]), "title": book["title"], "author": book["author"],
         "language": book["language"], "statistics": {"total_words": 0}}
        for book in LIBRARY
    ]
    mock_app(page, comparisons=comparisons)
    page.get_by_role("tab", name="Book rankings").click()
    bars = page.locator("#ranking-table .bar-fill")
    expect(bars).to_have_count(2)
    assert bars.evaluate_all("items => items.map(item => item.style.width)") == ["0%", "0%"]


def test_comparison_mattr_metric_ranks_saved_scores_and_explains_them(browser_page):
    page = browser_page
    mock_app(page)
    page.get_by_role("tab", name="Book rankings").click()
    mattr_radio = page.get_by_role("radio", name="Vocabulary diversity (MATTR)")
    expect(mattr_radio).to_be_enabled()
    page.locator('label[for="comparison-metric-mattr"]').click()
    expect(mattr_radio).to_be_checked()

    rows = page.locator("#ranking-table tbody tr")
    expect(rows).to_have_count(2)
    expect(page.locator("#comparison-status")).to_contain_text("1 book has no saved value")
    assert "Beta" in rows.nth(0).inner_text()
    assert "Alpha" in rows.nth(1).inner_text()
    assert rows.locator(".ranking-value").all_text_contents() == ["55%", "42.5%"]
    note = page.locator("#ranking-note")
    expect(note).to_be_visible()
    expect(note).to_contain_text("Moving-Average Type–Token Ratio")
    expect(note).to_contain_text("500-lemma windows")
    assert page.evaluate("new URLSearchParams(location.search).get('metric')") == "mattr"
    assert page.evaluate("location.pathname") == "/rankings"
    mattr_option = page.locator('label[for="comparison-metric-mattr"]')
    assert "Vocabulary diversity (MATTR)" in mattr_option.get_attribute("title")
    assert "Moving-Average Type–Token Ratio" in mattr_option.get_attribute("title")


def test_comparison_rarity_metric_ranks_saved_shares_and_explains_them(browser_page):
    page = browser_page
    mock_app(page)
    page.get_by_role("tab", name="Book rankings").click()
    rarity_radio = page.get_by_role("radio", name="Word rarity (rare share)")
    expect(rarity_radio).to_be_enabled()
    page.locator('label[for="comparison-metric-rarity"]').click()
    expect(rarity_radio).to_be_checked()

    rows = page.locator("#ranking-table tbody tr")
    expect(rows).to_have_count(2)
    expect(page.locator("#comparison-status")).to_contain_text("1 book has no saved value")
    assert "Beta" in rows.nth(0).inner_text()
    assert "Alpha" in rows.nth(1).inner_text()
    assert rows.locator(".ranking-value").all_text_contents() == ["31.5%", "12.4%"]
    note = page.locator("#ranking-note")
    expect(note).to_be_visible()
    expect(note).to_contain_text("Zipf score at or below 4")
    expect(note).to_contain_text("Stopwords are excluded")
    assert page.evaluate("new URLSearchParams(location.search).get('metric')") == "rarity"
    assert page.evaluate("location.pathname") == "/rankings"


def test_book_stats_show_word_rarity_and_unknown_share(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", rarity={
        "metric": "wordfreq_rare_share", "version": 1,
        "reference": "wordfreq", "reference_version": "3.1.1",
        "wordlist": "large", "threshold": 4.0, "available": True,
        "tokens": 400, "known_tokens": 380, "unknown_tokens": 20,
        "rare_tokens": 50, "rare_share": 12.4, "unknown_share": 5.0,
        "mean_zipf": 5.2,
    })

    expect(page.locator("#stats")).to_contain_text("Rare words")
    expect(page.locator("#stats")).to_contain_text("12.4%")
    expect(page.locator("#rarity-note")).to_have_text(
        "5% of content words are not in the reference list and count as rare."
    )


def test_old_analysis_asks_for_reanalysis_to_add_word_rarity(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", latest_total_words=1000)

    expect(page.locator("#stats")).not_to_contain_text("Rare words")
    expect(page.locator("#rarity-note")).to_have_text(
        "Reanalyze this book to calculate word rarity."
    )


def test_unsupported_language_stats_explain_missing_word_rarity(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", rarity={
        "metric": "wordfreq_rare_share", "version": 1,
        "reference": "wordfreq", "reference_version": "3.1.1",
        "wordlist": "large", "threshold": 4.0, "available": False,
        "reason": "unsupported_language", "tokens": 300,
    })

    expect(page.locator("#stats")).to_contain_text("Not scored")
    expect(page.locator("#rarity-note")).to_have_text(
        "Word rarity is scored only for English, Swedish, and Finnish analyses."
    )


def test_book_stats_show_lemma_mattr_score(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", diversity={
        "metric": "lemma_mattr", "version": 1, "available": True,
        "mattr": 47.83, "window": 500, "tokens": 1000, "windows": 501,
    })

    expect(page.locator("#stats")).to_contain_text("Lemma MATTR")
    expect(page.locator("#stats")).to_contain_text("47.83%")
    expect(page.locator("#diversity-note")).to_be_hidden()


def test_short_book_stats_explain_missing_vocabulary_diversity(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", diversity={
        "metric": "lemma_mattr", "version": 1, "available": False,
        "reason": "book_shorter_than_window", "window": 500, "tokens": 300,
    })

    expect(page.locator("#stats")).to_contain_text("Needs 500+ words")
    expect(page.locator("#diversity-note")).to_have_text(
        "Vocabulary diversity needs at least 500 words."
    )


def test_old_analysis_asks_for_reanalysis_to_add_vocabulary_diversity(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", latest_total_words=1000)

    expect(page.locator("#stats")).not_to_contain_text("Lemma MATTR")
    expect(page.locator("#diversity-note")).to_have_text(
        "Reanalyze this book to calculate vocabulary diversity."
    )


def test_old_short_analysis_explains_vocabulary_diversity_floor(browser_page):
    page = browser_page
    mock_app(page, path="/books/1", latest_total_words=100)

    expect(page.locator("#stats")).not_to_contain_text("Lemma MATTR")
    expect(page.locator("#diversity-note")).to_have_text(
        "Vocabulary diversity needs at least 500 words."
    )


def test_zipf_charts_render_book_overlay_and_library_language_split(browser_page):
    page = browser_page
    requests = mock_app(page, path="/books/1", distinctive=ZIPF_DISTINCTIVE)

    expect(page.locator("#zipf-section")).to_be_visible()
    expect(page.locator("#zipf-chart svg")).to_be_visible()
    expect(page.locator("#zipf-chart path.zipf-series")).to_have_count(2)
    expect(page.locator("#zipf-chart line.zipf-ideal")).to_have_count(1)
    expect(page.locator("#zipf-legend .zipf-legend-item")).to_have_count(3)
    expect(page.locator("#zipf-legend")).to_contain_text("Ideal Zipf (1/rank)")
    expect(page.locator("#zipf-status")).to_contain_text("100 tokens")
    expect(page.locator("#zipf-status")).to_contain_text("8 unique lemmas")
    expect(page.locator("#zipf-fit")).to_contain_text("Selected book: α 1.07, R² 0.99")
    expect(page.locator("#zipf-fit")).to_contain_text("Library: α 1.07, R² 0.99")
    expect(page.locator("#zipf-distinctive-note")).to_contain_text(
        "Rose labels mark"
    )
    labels = page.locator("#zipf-chart text.zipf-lemma-label").all_text_contents()
    assert labels
    assert any("the" in label for label in labels)
    assert "word" not in labels
    assert page.locator("#zipf-chart text.zipf-distinctive-label").count() > 0
    expect(page.locator("#zipf-chart text.zipf-sample-label")).to_have_count(0)
    expect(page.locator("#zipf-top-lemmas")).to_contain_text("Top lemmas (selected book): the (1)")
    expect(page.locator("#zipf-top-lemmas")).to_contain_text("and (2)")

    page.locator("#zipf-show-library").uncheck()
    expect(page.locator("#zipf-chart path.zipf-series")).to_have_count(1)
    expect(page.locator("#zipf-chart line.zipf-ideal")).to_have_count(1)
    expect(page.locator("#zipf-legend .zipf-legend-item")).to_have_count(2)
    expect(page.locator("#zipf-fit")).not_to_contain_text("Library: α")
    page.locator("#zipf-show-library").check()
    expect(page.locator("#zipf-chart path.zipf-series")).to_have_count(2)

    page.get_by_role("tab", name="Library").click()
    expect(page.locator('#library-zipf-language-options input[value="en"]')).to_be_checked()
    expect(page.locator("#library-zipf-chart path.zipf-series")).to_have_count(1)
    expect(page.locator("#library-zipf-chart line.zipf-ideal")).to_have_count(1)
    expect(page.locator("#library-zipf-status")).to_contain_text("2 books")
    expect(page.locator("#library-zipf-status")).to_contain_text("1,000 tokens")
    expect(page.locator("#library-zipf-fit")).to_contain_text("Library: α 1.07, R² 0.99")
    assert page.locator("#library-zipf-chart text.zipf-lemma-label").count() > 0
    assert page.locator("#library-zipf-chart text.zipf-sample-label").count() > 0
    expect(page.locator("#library-zipf-chart text.zipf-distinctive-label")).to_have_count(0)
    expect(page.locator("#library-zipf-top-lemmas")).to_contain_text(
        "Top lemmas (English): the (1)"
    )

    page.locator('label[for="library-zipf-language-fi"]').click()
    expect(page.locator("#library-zipf-status")).to_contain_text("1 book")
    expect(page.locator("#library-zipf-status")).to_contain_text("500 tokens")

    assert any(path == "/api/books/1/zipf" for _method, path in requests)
    assert any(path == "/api/library/zipf" for _method, path in requests)
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_library_language_filter_uses_chips(browser_page):
    page = browser_page
    mock_app(page, path="/")
    expect(page.locator('#language-filter-options input[value="fi"]')).to_be_enabled()

    page.locator('label[for="language-filter-fi"]').click()
    expect(page.locator('#language-filter-options input[value="fi"]')).to_be_checked()
    options = page.locator("#book-picker-menu .book-option")
    expect(options).to_have_count(1)
    expect(options.first).to_have_text("Beta — Bea")

    page.locator('label[for="language-filter-all"]').click()
    expect(page.locator('#language-filter-options input[value=""]')).to_be_checked()
    expect(options).to_have_count(2)


def test_searching_highlights_first_result_without_selecting_it(browser_page):
    page = browser_page
    requests = mock_app(page, path="/")
    expect(page.locator("#selected-book-label")).to_have_text("Select a book")

    page.locator("#book-search").fill("Beta")
    expect(page).to_have_url("http://book-analysis.test/")
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page.locator("#selected-book-label")).to_have_text("Select a book")
    expect(page.locator("#book-search")).to_be_focused()
    expect(page.locator("#book-picker-menu")).to_be_visible()
    hint = page.locator("#book-picker-hint")
    expect(hint).to_be_visible()
    expect(hint).to_have_text("1 match · Press Enter")
    expect(hint).to_have_attribute("title", "Press Enter to open Beta — Bea")

    highlighted = page.locator(".book-option.is-highlighted")
    expect(highlighted).to_have_count(1)
    expect(highlighted).to_have_text("Beta — Bea")
    expect(highlighted).to_have_attribute("aria-current", "true")
    expect(highlighted).to_have_attribute("aria-pressed", "false")
    expect(page.get_by_role("button", name="Analyze book")).to_be_disabled()
    assert not any(url.endswith("/analysis/latest") for _method, url in requests)

    page.locator("#book-search").press("Enter")
    expect(page).to_have_url("http://book-analysis.test/books/2")
    expect(page.locator("#book-title")).to_have_text("Beta")
    expect(page.locator("#results-section")).to_be_visible()
    expect(page.locator("#book-picker-menu")).to_be_hidden()
    expect(page.locator("#book-picker-hint")).to_be_hidden()


def test_search_highlights_alphabetically_first_result(browser_page):
    page = browser_page
    library = [
        {"id": 1, "title": "Zebra", "author": "Zed", "language": "en", "supported": True},
        {"id": 2, "title": "Almanac", "author": "Ann", "language": "en", "supported": True},
    ]
    mock_app(page, path="/", library=library)

    page.locator("#book-search").fill("a")
    expect(page.locator("#book-picker-menu")).to_be_visible()
    highlighted = page.locator(".book-option.is-highlighted")
    expect(highlighted).to_have_count(1)
    expect(highlighted).to_have_text("Almanac — Ann")

    highlighted.click()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    expect(page.locator("#book-title")).to_have_text("Almanac")

    page.locator("#book-search").fill("")
    expect(page.locator("#book-picker-menu")).to_be_hidden()
    page.locator("#book-picker-trigger").click()
    expect(page.locator(".book-option.is-highlighted")).to_have_count(0)


@pytest.mark.parametrize("path", ["/", "/books"])
def test_entry_points_do_not_select_a_book(browser_page, path):
    page = browser_page
    requests = mock_app(page, path=path)
    expect(page).to_have_url(f"http://book-analysis.test{path}")
    expect(page.locator("#selected-book-label")).to_have_text("Select a book")
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page.locator("#results-section")).to_be_hidden()
    expect(page.get_by_role("button", name="Analyze book")).to_be_disabled()
    assert not any(url.endswith(("/analysis/latest", "/cover")) for _method, url in requests)

    page.locator("#book-search").fill("No match")
    expect(page.locator("#status")).to_have_text("No books match the current filters.")
    page.locator("#book-search").fill("Alpha")
    expect(page.locator("#status")).to_have_text("Select a book to view its details.")
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page).to_have_url(f"http://book-analysis.test{path}")

    page.get_by_role("button", name="Alpha — Ada").click()
    expect(page).to_have_url("http://book-analysis.test/books/1")
    expect(page.locator("#book-title")).to_have_text("Alpha")
    expect(page.locator("#results-section")).to_be_visible()

    page.go_back()
    expect(page).to_have_url(f"http://book-analysis.test{path}")
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page.locator("#results-section")).to_be_hidden()
    expect(page.locator("#selected-book-label")).to_have_text("Select a book")
    page.reload()
    expect(page.locator("#book-picker-trigger")).to_be_enabled()
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page).to_have_url(f"http://book-analysis.test{path}")


def test_filtering_out_selected_book_does_not_select_another(browser_page):
    page = browser_page
    mock_app(page, path="/books/1")
    expect(page.locator("#book-title")).to_have_text("Alpha")
    page.locator("#book-search").fill("Beta")
    expect(page).to_have_url("http://book-analysis.test/books")
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page.locator("#results-section")).to_be_hidden()
    expect(page.locator("#selected-book-label")).to_have_text("Select a book")
    page.get_by_role("button", name="Beta — Bea").click()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    expect(page.locator("#book-title")).to_have_text("Beta")


def test_book_url_survives_reload_and_browser_history(browser_page):
    page = browser_page
    requests = mock_app(page, path="/books/2")
    expect(page.locator("#book-title")).to_have_text("Beta")
    expect(page.locator("#results-section")).to_be_visible()
    expect(page).to_have_url("http://book-analysis.test/books/2")

    page.reload()
    expect(page.locator("#book-title")).to_have_text("Beta")
    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Alpha — Ada").click()
    expect(page).to_have_url("http://book-analysis.test/books/1")
    expect(page.locator("#book-title")).to_have_text("Alpha")
    page.go_back()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    expect(page.locator("#book-title")).to_have_text("Beta")
    page.go_forward()
    expect(page.locator("#book-title")).to_have_text("Alpha")
    assert not any(method == "POST" for method, _path in requests)


def test_book_title_links_to_grimmory_and_tracks_selection(browser_page):
    page = browser_page
    requests = mock_app(page, path="/books/2", public_url="https://grimmory.example.com/")
    title_link = page.locator("#book-title a")
    expect(title_link).to_have_text("Beta")
    expect(title_link).to_have_attribute("href", "https://grimmory.example.com/book/2?tab=view")
    expect(title_link).to_have_attribute("target", "_blank")
    expect(title_link).to_have_attribute("rel", "noopener noreferrer")
    expect(title_link).to_have_attribute("aria-label", "Open Beta in Grimmory (opens in a new tab)")

    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Alpha — Ada").click()
    expect(title_link).to_have_text("Alpha")
    expect(title_link).to_have_attribute("href", "https://grimmory.example.com/book/1?tab=view")
    page.go_back()
    expect(title_link).to_have_text("Beta")
    expect(title_link).to_have_attribute("href", "https://grimmory.example.com/book/2?tab=view")
    page.reload()
    expect(title_link).to_have_attribute("href", "https://grimmory.example.com/book/2?tab=view")
    assert not any(method == "POST" for method, _path in requests)


def test_book_title_link_supports_public_base_path_for_unsupported_book(browser_page):
    page = browser_page
    library = LIBRARY + [
        {"id": 3, "title": "Gamma", "author": "Gia", "language": "en", "supported": False},
    ]
    mock_app(page, path="/books/3", library=library, public_url="https://grimmory.example/base/")
    expect(page.locator("#book-title a")).to_have_attribute(
        "href", "https://grimmory.example/base/book/3?tab=view"
    )
    expect(page.get_by_role("button", name="Analyze book", exact=True)).to_be_disabled()


def test_author_links_resolve_each_name_and_track_book_selection(browser_page):
    page = browser_page
    library = [
        {"id": 1, "title": "Alpha", "author": "Ada, Bea, Cee", "language": "en", "supported": True,
         "author_records": [{"id": None, "name": "Ada"}, {"id": "22", "name": "Bea"},
                            {"id": None, "name": "Cee"}]},
        {"id": 2, "title": "Beta", "author": "Dee", "language": "fi", "supported": True,
         "author_records": [{"id": None, "name": "Dee"}]},
    ]
    requests = mock_app(page, path="/books/1", library=library, public_url="https://grimmory.example/base/",
                        author_ids={"Ada": "11", "Bea": "99", "Dee": "33"})
    authors = page.locator("#book-author")
    links = authors.locator("a")
    expect(authors).to_have_text("Ada, Bea, Cee")
    expect(links).to_have_count(2)
    expect(links.nth(0)).to_have_attribute("href", "https://grimmory.example/base/author/11")
    expect(links.nth(1)).to_have_attribute("href", "https://grimmory.example/base/author/22")
    expect(links.nth(0)).to_have_attribute("target", "_blank")
    expect(links.nth(0)).to_have_attribute("rel", "noopener noreferrer")
    expect(links.nth(0)).to_have_attribute("aria-label", "Open Ada in Grimmory (opens in a new tab)")

    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Beta — Dee").click()
    expect(authors).to_have_text("Dee")
    expect(links).to_have_count(1)
    expect(links.first).to_have_attribute("href", "https://grimmory.example/base/author/33")
    page.go_back()
    expect(authors).to_have_text("Ada, Bea, Cee")
    page.reload()
    expect(links.first).to_have_attribute("href", "https://grimmory.example/base/author/11")
    assert not any(method == "POST" for method, _path in requests)


@pytest.mark.parametrize("public_url", [None, "javascript:alert(1)", "https://user:secret@grimmory.example"])
def test_author_names_are_plain_text_without_safe_public_url(browser_page, public_url):
    library = [{"id": 1, "title": "Alpha", "author": "Ada", "language": "en", "supported": True,
                "author_records": [{"id": None, "name": "Ada"}]}]
    mock_app(browser_page, path="/books/1", library=library, public_url=public_url, author_ids={"Ada": "11"})
    expect(browser_page.locator("#book-author")).to_have_text("Ada")
    expect(browser_page.locator("#book-author a")).to_have_count(0)


def test_author_names_are_plain_text_for_missing_or_invalid_ids(browser_page):
    library = [{"id": 1, "title": "Alpha", "author": "Ada, Bea, Cee", "language": "en", "supported": True,
                "author_records": [{"id": None, "name": "Ada"}, {"id": "../wrong", "name": "Bea"},
                                   {"id": None, "name": "Cee"}]}]
    mock_app(browser_page, path="/books/1", library=library, public_url="https://grimmory.example",
             author_ids={"Ada": "javascript:alert(1)"})
    expect(browser_page.locator("#book-author")).to_have_text("Ada, Bea, Cee")
    expect(browser_page.locator("#book-author a")).to_have_count(0)


@pytest.mark.parametrize(
    "public_url",
    [None, "", "javascript:alert(1)", "ftp://grimmory.example", "https://user:secret@grimmory.example",
     "https://grimmory.example/?token=secret", "https://grimmory.example/#fragment"],
)
def test_book_title_is_plain_text_without_safe_public_url(browser_page, public_url):
    page = browser_page
    mock_app(page, path="/books/1", public_url=public_url)
    expect(page.locator("#book-title")).to_have_text("Alpha")
    expect(page.locator("#book-title a")).to_have_count(0)
    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Beta — Bea").click()
    expect(page.locator("#book-title")).to_have_text("Beta")
    expect(page.locator("#book-title a")).to_have_count(0)


def test_comparison_filter_url_round_trips_and_book_links_open_in_new_tabs(browser_page, ui_origin):
    page = browser_page
    path = "/rankings?q=bea&language=fi&metric=unique_words&order=ascending"
    requests = mock_app(page, path=path, origin=ui_origin)
    expect(page.get_by_role("tab", name="Book rankings")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#comparison-search")).to_have_value("bea")
    expect(page.get_by_role("radio", name="Finnish")).to_be_checked()
    expect(page.get_by_role("radio", name="Unique words")).to_be_checked()
    expect(page.locator("#ranking-table th[aria-sort]")).to_have_attribute("aria-sort", "ascending")
    expect(page.locator("#ranking-table tbody tr")).to_have_count(1)

    page.reload()
    link = page.get_by_role("link", name="Beta", exact=True)
    expect(link).to_have_attribute("href", "/books/2")
    with page.context.expect_page(timeout=10000) as popup_info:
        link.click(modifiers=["Control"])
    popup = popup_info.value
    expect(popup).to_have_url(f"{ui_origin}/books/2")
    expect(popup.locator("#book-title")).to_have_text("Beta")
    expect(page).to_have_url(f"{ui_origin}{path}")
    popup.close()

    link.click()
    expect(page).to_have_url(f"{ui_origin}/books/2")
    page.go_back()
    expect(page).to_have_url(f"{ui_origin}{path}")
    expect(page.locator("#comparison-search")).to_have_value("bea")
    expect(page.get_by_role("radio", name="Finnish")).to_be_checked()
    expect(page.get_by_role("radio", name="Unique words")).to_be_checked()
    expect(page.locator("#ranking-table th[aria-sort]")).to_have_attribute("aria-sort", "ascending")
    expect(page.locator("#ranking-table tbody tr")).to_have_count(1)
    assert not any(method == "POST" for method, _path in requests)


def test_comparison_filter_changes_update_url_and_back_forward_restore_them(browser_page):
    page = browser_page
    mock_app(page)
    expect(page).to_have_url("http://book-analysis.test/")
    page.get_by_role("tab", name="Book rankings").click()
    expect(page).to_have_url("http://book-analysis.test/rankings")
    expect(page.get_by_role("radio", name="Unique words")).to_be_enabled()
    page.locator('label[for="comparison-metric-unique_words"]').click()
    page.locator("#ranking-sort").click()
    page.locator('label[for="comparison-language-fi"]').click()
    page.locator("#comparison-search").fill("Bea & co")
    expect(page).to_have_url("http://book-analysis.test/rankings?q=Bea+%26+co&language=fi&metric=unique_words&order=ascending")
    assert parse_qs(urlsplit(page.url).query) == {
        "q": ["Bea & co"], "language": ["fi"],
        "metric": ["unique_words"], "order": ["ascending"],
    }
    page.go_back()
    expect(page.locator("#comparison-search")).to_have_value("")
    expect(page.get_by_role("radio", name="All languages")).to_be_checked()
    expect(page.locator("#ranking-table th[aria-sort]")).to_have_attribute("aria-sort", "ascending")
    page.go_forward()
    expect(page.locator("#comparison-search")).to_have_value("Bea & co")
    expect(page.get_by_role("radio", name="Finnish")).to_be_checked()


def test_missing_book_url_shows_error_without_selecting_another_book(browser_page):
    page = browser_page
    requests = mock_app(page, path="/books/999")
    expect(page.locator("#status")).to_contain_text("Book 999 was not found")
    expect(page.locator("#book-section")).to_be_hidden()
    expect(page).to_have_url("http://book-analysis.test/books/999")
    assert not any(path.endswith("/analysis/latest") for _method, path in requests)

    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Alpha — Ada").click()
    expect(page).to_have_url("http://book-analysis.test/books/1")
    expect(page.locator("#book-title")).to_have_text("Alpha")


def test_book_url_can_display_unsupported_library_book_without_analyzing(browser_page):
    page = browser_page
    library = LIBRARY + [
        {"id": 3, "title": "Gamma", "author": "Gia", "language": "en", "supported": False},
    ]
    requests = mock_app(page, path="/books/3", library=library)
    expect(page.locator("#book-title")).to_have_text("Gamma")
    expect(page.get_by_role("button", name="Analyze book", exact=True)).to_be_disabled()
    expect(page).to_have_url("http://book-analysis.test/books/3")
    assert not any(method == "POST" for method, _path in requests)


def test_invalid_filters_use_safe_defaults_and_unavailable_language_stays_selected(browser_page):
    page = browser_page
    mock_app(page, path="/rankings?language=zz&metric=__proto__&order=invalid")
    expect(page.locator('input[name="comparison-language"][value="zz"]')).to_be_checked()
    expect(page.get_by_role("radio", name="Words", exact=True)).to_be_checked()
    expect(page.locator("#comparison-status")).to_contain_text("No books match")
    expect(page).to_have_url("http://book-analysis.test/rankings?language=zz")
    page.locator('label[for="comparison-language-all"]').click()
    expect(page.locator("#ranking-table th[aria-sort]")).to_have_attribute("aria-sort", "descending")


def test_history_navigation_during_analysis_does_not_replace_another_book(browser_page):
    page = browser_page
    mock_app(page, path="/books/1")
    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Beta — Bea").click()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    page.evaluate("""() => {
      const originalFetch = window.fetch.bind(window);
      window.fetch = (url, options) => {
        if (typeof url === 'string' && url.endsWith('/analyze')) {
          return new Promise(resolve => {
            window.finishTestAnalysis = () => resolve(new Response(JSON.stringify({
              book: { title: 'Beta' },
              analysis: { statistics: { total_words: 999 }, frequencies: [] },
            }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
          });
        }
        if (typeof url === 'string' && url.startsWith('/api/analysis/progress/')) {
          return Promise.resolve(new Response('{"stage":"analyzing"}', {
            status: 200, headers: { 'Content-Type': 'application/json' },
          }));
        }
        return originalFetch(url, options);
      };
    }""")
    page.get_by_role("button", name="Analyze book", exact=True).click()
    expect(page.locator("#analysis-progress")).to_be_visible()
    page.go_back()
    expect(page.locator("#book-title")).to_have_text("Alpha")
    expect(page.get_by_role("button", name="Analyze book", exact=True)).to_be_disabled()
    page.evaluate("window.finishTestAnalysis()")
    expect(page.locator("#analysis-progress")).to_be_hidden()
    expect(page.locator("#book-title")).to_have_text("Alpha")
    expect(page.locator("#stats")).to_contain_text("100")
    expect(page.locator("#stats")).not_to_contain_text("999")
