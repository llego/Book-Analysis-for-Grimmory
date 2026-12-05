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
    page.get_by_role("tab", name="Library analysis").click()
    expect(new).to_be_enabled()
    new.click()
    expect(page.locator("#library-job-current")).to_have_text("Analyzing: Beta")
    expect(page.locator("#library-job-counts")).to_contain_text("1 of 3 processed")
    expect(page.locator("#library-actions")).to_be_hidden()
    expect(page.locator("#analyze-new-books")).to_be_hidden()
    expect(page.locator("#reanalyze-all-books")).to_be_hidden()
    assert ("POST", "/api/library-analysis", {"mode": "new"}, "XMLHttpRequest") in requests
    page.get_by_role("tab", name="Book details").click()
    expect(page.locator("#library-job")).to_be_hidden()
    page.get_by_role("tab", name="Library analysis").click()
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
    page.get_by_role("tab", name="Library analysis").click()
    page.locator("#reanalyze-all-books").click()
    dialog = page.get_by_role("dialog", name="Reanalyze all books?")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("Previous results stay saved")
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
    library = page.get_by_role("tab", name="Library analysis")
    expect(details_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#panel-library-analysis")).to_be_hidden()

    page.locator("#book-picker-trigger").click()
    page.get_by_role("button", name="Beta — Bea").click()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    library.click()
    expect(page).to_have_url("http://book-analysis.test/library-analysis")
    expect(library).to_have_attribute("aria-selected", "true")
    expect(page.locator("#panel-analysis")).to_be_hidden()
    expect(page.get_by_role("button", name="Analyze new books")).to_be_visible()

    page.reload()
    expect(library).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("button", name="Analyze new books")).to_be_visible()
    page.go_back()
    expect(details_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#book-title")).to_have_text("Beta")
    page.go_forward()
    expect(library).to_have_attribute("aria-selected", "true")
    library.focus()
    page.keyboard.press("ArrowRight")
    expect(details_tab).to_be_focused()
    expect(page).to_have_url("http://book-analysis.test/books/2")
    assert not any(method == "POST" for method, _path in requests)
