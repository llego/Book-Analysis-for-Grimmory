"""Browser checks for the library-analysis controls and durable status."""

import json
from urllib.parse import urlsplit

from playwright.sync_api import expect

from tests.test_comparison_ui import browser_page, mock_app


def batch(status="running", *, failed=0):
    return {
        "id": "00000000-0000-0000-0000-000000000001", "mode": "new", "status": status,
        "scan_completed": True, "total": 3, "processed": 1, "succeeded": 1, "failed": failed,
        "skipped": 0, "cancelled": 0, "unsupported": 1, "already_analyzed": 2,
        "current": {"book_id": "2", "title": "Beta"} if status == "running" else None,
        "message": None,
    }


def mock_library_jobs(page, state, requests):
    def handle(route):
        request = route.request
        path = urlsplit(request.url).path
        requests.append((request.method, path, request.post_data_json if request.post_data else None,
                         request.headers.get("x-requested-with")))
        if path.endswith("/failures"):
            payload = {"failures": [{"book_id": "2", "title": "<img src=x>",
                                     "error": "Encrypted EPUBs are not supported."}]}
        elif path.endswith("/cancel"):
            state["batch"] = {**state["batch"], "status": "cancelled", "cancelled": 2, "current": None}
            payload = {"batch": state["batch"]}
        elif request.method == "POST":
            state["batch"] = {**batch(), "mode": request.post_data_json["mode"]}
            payload = {"batch": state["batch"]}
        else:
            payload = {"batch": state["batch"]}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    page.context.route("**/api/library-analysis**", handle)
    page.reload()


def test_new_action_progress_survives_reload_and_cancel(browser_page):
    page = browser_page
    page.set_viewport_size({"width": 360, "height": 800})
    mock_app(page)
    state = {"batch": None}
    requests = []
    mock_library_jobs(page, state, requests)
    assert page.locator(".tabs").evaluate("element => element.scrollWidth <= element.clientWidth")
    new = page.get_by_role("button", name="Analyze new books")
    expect(page.get_by_text("Explore and compare text analyses from your Grimmory library.")).to_have_count(0)
    page.locator("#book-search").fill("Alpha")
    page.get_by_role("tab", name="Database").click()
    expect(new).to_be_enabled()
    new.click()
    expect(page.locator("#library-job-current")).to_have_text("Analyzing: Beta")
    expect(page.locator("#library-job-counts")).to_contain_text("1 of 3 processed")
    expect(page.locator("#library-actions")).to_be_hidden()
    expect(page.locator("#analyze-new-books")).to_be_hidden()
    expect(page.locator("#reanalyze-all-books")).to_be_hidden()
    expect(page.get_by_role("button", name="Rebuild distinctive word data")).to_be_disabled()
    assert ("POST", "/api/library-analysis", {"mode": "new"}, "XMLHttpRequest") in requests
    page.get_by_role("tab", name="Book details").click()
    expect(page.locator("#library-job")).to_be_hidden()
    page.get_by_role("tab", name="Database").click()
    expect(page.locator("#library-job-current")).to_have_text("Analyzing: Beta")
    page.reload()
    expect(page.locator("#library-job-current")).to_have_text("Analyzing: Beta")
    page.get_by_role("button", name="Cancel remaining").click()
    expect(page.locator("#library-job-status")).to_contain_text("Library analysis cancelled")
    expect(new).to_be_visible()
    assert any(method == "POST" and path.endswith("/cancel") and marker == "XMLHttpRequest"
               for method, path, _body, marker in requests)
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_reanalysis_requires_confirmation_and_failure_details_are_safe(browser_page):
    page = browser_page
    mock_app(page)
    state = {"batch": None}
    requests = []
    mock_library_jobs(page, state, requests)
    page.get_by_role("tab", name="Database").click()
    page.locator("#reanalyze-all-books").click()
    dialog = page.get_by_role("dialog", name="Reanalyze all books?")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("Previous results are replaced only after a successful analysis")
    dialog.get_by_role("button", name="Cancel").click()
    assert not any(method == "POST" for method, _path, _body, _marker in requests)

    page.locator("#reanalyze-all-books").click()
    dialog.get_by_role("button", name="Reanalyze all books").click()
    expect(page.locator("#library-job")).to_be_visible()
    assert ("POST", "/api/library-analysis", {"mode": "all"}, "XMLHttpRequest") in requests

    state["batch"] = {**batch("completed", failed=1), "processed": 3, "succeeded": 2}
    page.reload()
    expect(page.locator("#library-job-status")).to_contain_text("2 analyzed · 1 failed")
    page.get_by_text("View failures").click()
    expect(page.locator("#library-job-failure-list")).to_contain_text("<img src=x>")
    expect(page.locator("#library-job-failure-list img")).to_have_count(0)


def test_library_tab_navigation_restores_selection_and_browser_history(browser_page):
    page = browser_page
    requests = mock_app(page)
    details_tab = page.get_by_role("tab", name="Book details")
    library = page.get_by_role("tab", name="Library")
    database_tab = page.get_by_role("tab", name="Database")
    expect(details_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#panel-library-analysis")).to_be_hidden()

    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Beta — Bea").click()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    library.click()
    expect(page).to_have_url("http://book-analysis.test/library-analysis")
    expect(library).to_have_attribute("aria-selected", "true")
    expect(page.locator("#panel-analysis")).to_be_hidden()
    expect(page.locator("#library-language-heading")).to_be_visible()
    expect(page.get_by_role("button", name="Analyze new books")).to_be_hidden()

    page.reload()
    expect(library).to_have_attribute("aria-selected", "true")
    expect(page.locator("#library-language-heading")).to_be_visible()
    expect(page.get_by_role("button", name="Analyze new books")).to_be_hidden()
    page.go_back()
    expect(details_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#book-title")).to_have_text("Beta")
    page.go_forward()
    expect(library).to_have_attribute("aria-selected", "true")
    library.focus()
    page.keyboard.press("ArrowRight")
    expect(database_tab).to_be_focused()
    expect(database_tab).to_have_attribute("aria-selected", "true")
    expect(page).to_have_url("http://book-analysis.test/database")
    expect(page.get_by_role("heading", name="Controls")).to_be_visible()
    expect(page.get_by_role("button", name="Analyze new books")).to_be_visible()
    page.keyboard.press("ArrowRight")
    expect(details_tab).to_be_focused()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    assert not any(method == "POST" for method, _path in requests)


def test_distinctive_rebuild_button_reports_progress_and_completion(browser_page):
    page = browser_page
    mock_app(page)
    state = {
        "status": "idle", "processed": 0, "total": None,
        "started_at": None, "finished_at": None, "error": None, "result": None,
    }
    requests = []
    polls = 0

    def rebuild_api(route):
        nonlocal polls
        request = route.request
        requests.append((request.method, request.headers.get("x-requested-with")))
        if request.method == "POST":
            state.update({"status": "running", "processed": 0, "total": 3})
        elif state["status"] == "running":
            polls += 1
            if polls == 1:
                state.update({"processed": 1, "total": 3})
            else:
                state.update({
                    "status": "completed", "processed": 3, "total": 3,
                    "result": {"books": 3, "baselines": 1, "lemmas": 12},
                })
        route.fulfill(status=200, content_type="application/json", body=json.dumps(state))

    page.context.route("**/api/distinctive/rebuild", rebuild_api)
    page.get_by_role("tab", name="Database").click()
    button = page.get_by_role("button", name="Rebuild distinctive word data")
    expect(button).to_be_enabled()
    button.click()
    expect(page.locator("#distinctive-rebuild-status")).to_contain_text("1 of 3 books")
    progress = page.get_by_role("progressbar", name="Distinctive word data rebuild progress")
    expect(progress).to_be_visible()
    expect(page.locator("#distinctive-rebuild-status")).to_contain_text("rebuilt from 3 saved books")
    expect(button).to_be_enabled()
    expect(progress).to_be_hidden()
    assert page.locator("#distinctive-rebuild-progress").get_attribute("value") is None
    assert ("POST", "XMLHttpRequest") in requests
    assert polls >= 2
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_distinctive_rebuild_error_is_visible_and_leaves_button_usable(browser_page):
    page = browser_page
    mock_app(page)

    def rebuild_api(route):
        if route.request.method == "POST":
            route.fulfill(
                status=409, content_type="application/json",
                body=json.dumps({"detail": "A book analysis is running. Try again when it finishes."}),
            )
        else:
            route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({
                    "status": "idle", "processed": 0, "total": None,
                    "started_at": None, "finished_at": None, "error": None, "result": None,
                }),
            )

    page.context.route("**/api/distinctive/rebuild", rebuild_api)
    page.get_by_role("tab", name="Database").click()
    button = page.get_by_role("button", name="Rebuild distinctive word data")
    expect(button).to_be_enabled()
    button.click()
    expect(page.locator("#distinctive-rebuild-status")).to_have_text(
        "A book analysis is running. Try again when it finishes."
    )
    expect(button).to_be_enabled()


def test_database_overview_previews_sorting_and_private_content(browser_page):
    page = browser_page
    mock_app(page)
    requests = []
    preview_text = "<img src=x onerror=alert(1)>" + "private content " * 20
    overview = {
        "refreshed_at": "2026-12-05T12:00:00+00:00",
        "summary": {"data_bytes": 3145728, "index_bytes": 1048576, "total_bytes": 4194304,
                    "analyzed_books": 2, "lemmas": 42, "word_forms": 50,
                    "total_words": 500, "last_analysis": "2026-12-05T11:00:00Z"},
        "languages": [
            {"language": "fi", "analyzed_books": 1, "lemmas": 22, "word_forms": 20, "total_words": 300},
            {"language": "en", "analyzed_books": 1, "lemmas": 20, "word_forms": 30, "total_words": 200},
        ],
        "tables": [
            {"name": "word", "estimated_rows": 42, "data_bytes": 524288,
             "index_bytes": 524288, "total_bytes": 1048576},
            {"name": "book_word", "estimated_rows": 200, "data_bytes": 2621440,
             "index_bytes": 524288, "total_bytes": 3145728},
        ],
    }

    def database_api(route):
        path = urlsplit(route.request.url).path
        requests.append(path)
        payload = overview if path.endswith("/overview") else {
            "table": "book_word", "columns": ["id", "payload"], "order": ["id"],
            "no_primary_key": False,
            "rows": [[{"value": 1, "truncated": False}, {"value": preview_text, "truncated": False}]],
        }
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    page.context.route("**/api/database/**", database_api)
    page.set_viewport_size({"width": 360, "height": 800})
    page.get_by_role("tab", name="Database").click()
    expect(page.locator("#database-summary")).to_contain_text("4.00 MiB")
    expect(page.locator("#database-tables tbody tr").first).to_contain_text("book_word")
    assert not any(path.endswith("/sample") for path in requests)

    page.get_by_role("button", name="Preview book_word rows").click()
    expect(page.locator(".database-sample")).to_contain_text("First 1 row, ordered by id")
    expect(page.locator(".database-sample")).to_contain_text("<img src=x")
    expect(page.locator(".database-sample img")).to_have_count(0)
    more = page.get_by_role("button", name="Show more")
    more.click()
    expect(page.get_by_role("button", name="Show less")).to_be_visible()
    expect(page.locator(".database-sample")).to_contain_text(preview_text)
    assert sum(path.endswith("/sample") for path in requests) == 1

    page.get_by_role("button", name="Table", exact=True).click()
    expect(page.locator("#database-tables tbody tr").first).to_contain_text("book_word")
    expect(page.locator("#database-model-heading")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    page.get_by_role("button", name="Refresh", exact=True).click()
    expect(page.locator("#database-summary")).to_contain_text("4.00 MiB")
    assert sum(path.endswith("/overview") for path in requests) == 2

    page.get_by_role("tab", name="Library").click()
    expect(page.locator("#library-language-heading")).to_have_text("Summary")
    expect(page.locator("#library-language-status")).to_have_text("Language totals loaded.")
    language_cards = page.locator("#database-language-summary .stat")
    expect(language_cards).to_have_count(4)
    for index, (label, total, counts) in enumerate([
        ("Analyzed books", "2", ["1", "1"]),
        ("Lemmas", "42", ["20", "22"]),
        ("Word forms", "50", ["30", "20"]),
        ("Words in saved books", "500", ["200", "300"]),
    ]):
        card = language_cards.nth(index)
        expect(card.locator(".stat-label")).to_have_text(label)
        expect(card.locator(".stat-value")).to_have_text(total)
        assert card.locator("dt").all_text_contents() == ["English", "Finnish"]
        assert card.locator("dd").all_text_contents() == counts
    expect(page.locator("#panel-database")).to_be_hidden()
