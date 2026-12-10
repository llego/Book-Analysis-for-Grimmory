"""Browser checks for saved-word search and lemma statistics."""

from playwright.sync_api import expect

from tests.test_comparison_ui import (
    DEFINITION_ONLY_PROFILE,
    DEFINITION_ONLY_RESULT,
    WORD_PROFILE,
    browser_page,
    hold_distinctive_comparisons,
    mock_app,
)


def test_words_tab_searches_selects_and_restores_url(browser_page):
    page = browser_page
    mock_app(page, path="/words")

    words_tab = page.get_by_role("tab", name="Words")
    expect(words_tab).to_have_attribute("aria-selected", "true")
    expect(page.locator("#panel-words")).to_be_visible()
    expect(page.locator("#words-heading")).to_have_count(0)
    expect(page.locator("#word-search")).to_be_enabled()

    page.locator("#word-search").fill("lem")
    expect(page.locator("#word-results")).to_contain_text("lemon")
    expect(page.locator(".word-result-match").first).to_contain_text("form: lemons")
    page.locator(".word-result").first.click()

    expect(page).to_have_url(
        "http://book-analysis.test/words?q=lem&lemma=lemon&language=en"
    )
    expect(page.locator("#word-results")).to_be_hidden()
    expect(page.locator("#word-search")).to_have_value("lem")
    expect(page.locator("#words-search-status")).to_be_hidden()
    expect(page.locator("#word-profile-section")).to_be_visible()
    expect(page.locator("#word-profile-title")).to_have_text("lemon")
    expect(page.locator("#word-profile-meta")).to_contain_text("English · NOUN")
    expect(page.locator("#word-profile-summary")).to_contain_text("3 of 4")
    expect(page.locator("#word-profile-summary")).to_contain_text("75")
    expect(page.locator("#word-profile-summary")).not_to_contain_text("all forms")
    expect(page.locator("#word-profile-summary")).to_contain_text("Library Zipf score")
    expect(page.locator("#word-profile-summary")).to_contain_text("7.18 (15,000 / 1M words)")
    expect(page.locator("#word-profile-summary")).to_contain_text("Wordfreq Zipf score")
    expect(page.locator("#word-profile-summary")).to_contain_text("3.60 (3.98 / 1M words)")
    expect(page.locator("#word-profile-summary .stat.stat-rare")).to_have_count(1)
    expect(page.locator("#word-profile-section .footnote a")).to_have_attribute(
        "href", "https://github.com/rspeer/wordfreq"
    )
    expect(page.locator("#word-profile-summary")).not_to_contain_text("Library Zipf frequency")
    expect(page.locator("#word-profile-summary")).not_to_contain_text(
        "Median book Zipf frequency"
    )
    expect(page.locator("#word-profile-summary")).not_to_contain_text("Top 3 share")
    expect(page.locator("#word-profile-summary")).not_to_contain_text("Library rate")
    distinctive_card = page.locator(".stat", has_text="Distinctive in")
    expect(distinctive_card).to_be_visible()
    distinctive_title = distinctive_card.get_attribute("title")
    assert "Distinctive in 1 of 2 comparable books" in distinctive_title
    assert "at least 5 occurrences" in distinctive_title
    assert "content" not in distinctive_title.lower()
    assert "stopword" not in distinctive_title.lower()
    assert "Strongest: Alpha (3.5×)" in distinctive_title
    assert page.locator("#word-profile-summary .stat").evaluate_all(
        "(cards) => cards.every((card) => Boolean(card.title))"
    )
    expect(page.locator("#word-distinctive-note")).to_be_hidden()
    expect(page.locator("#word-definitions")).to_be_visible()
    expect(page.locator("#word-definition-list")).to_contain_text(
        "A yellow citrus fruit"
    )
    expect(page.locator("#word-definition-list")).to_contain_text("Synonyms: lemon tree")
    expect(page.locator("#word-definitions-source")).to_contain_text("WordNet")
    expect(page.locator(".zipf-focus-label")).to_contain_text("lemon · #4")
    expect(page.locator("#word-zipf-legend")).to_contain_text("lemon (selected)")
    expect(page.locator("#word-books-table tbody tr")).to_have_count(3)
    expect(page.locator("#word-books-table tbody tr").first).to_contain_text("Alpha")
    expect(page.locator("#word-books-table")).to_contain_text("✦ 3.5×")
    expect(page.locator("#word-forms thead th")).to_have_text(
        ["Form", "Occurrences", "Books"]
    )
    expect(page.locator("#word-forms-heading")).to_have_text(
        "Word forms featured in library"
    )
    expect(page.locator("#word-forms")).not_to_contain_text("Filtered")

    page.go_back()
    expect(page).to_have_url("http://book-analysis.test/words?q=lem")
    expect(page.locator("#word-profile-section")).to_be_hidden()
    expect(page.locator("#word-search")).to_have_value("lem")
    expect(page.locator("#word-results")).to_contain_text("lemon")
    expect(page.locator("#words-search-status")).to_be_visible()
    expect(page.locator("#words-search-status")).to_contain_text("match")

    page.go_forward()
    expect(page.locator("#word-profile-section")).to_be_visible()
    expect(page.locator("#word-profile-title")).to_have_text("lemon")
    expect(page.locator("#word-results")).to_be_hidden()
    expect(page.locator("#words-search-status")).to_be_hidden()

    page.locator("#word-search").press("Enter")
    expect(page).to_have_url("http://book-analysis.test/words?q=lem&language=en")
    expect(page.locator("#word-profile-section")).to_be_hidden()
    expect(page.locator("#word-results")).to_be_visible()
    expect(page.locator("#word-results")).to_contain_text("lemon")


def test_words_keyboard_selection_returns_focus_to_search(browser_page):
    page = browser_page
    mock_app(page, path="/words")

    page.locator("#word-search").fill("lem")
    expect(page.locator("#word-results")).to_contain_text("lemon")
    page.locator(".word-result").first.focus()
    page.keyboard.press("Enter")

    expect(page.locator("#word-profile-title")).to_have_text("lemon")
    expect(page.locator("#word-results")).to_be_hidden()
    expect(page.locator("#words-search-status")).to_be_hidden()
    expect(page.locator("#word-search")).to_be_focused()


def test_words_profile_filters_sorts_and_handles_mobile(browser_page):
    page = browser_page
    page.set_viewport_size({"width": 360, "height": 800})
    mock_app(page, path="/words?lemma=lemon&language=en")

    expect(page.locator("#word-profile-title")).to_have_text("lemon")
    expect(page.locator("#word-zipf-chart .zipf-focus-point")).to_have_count(1)
    expect(page.locator("#panel-words > #word-profile-section")).to_have_count(1)
    expect(page.locator("#panel-words > #word-zipf-section")).to_have_count(1)
    expect(page.locator("#panel-words > #word-books-section")).to_have_count(1)
    expect(page.locator("#panel-words > #word-forms-section")).to_have_count(1)
    expect(page.locator("#word-profile-section section")).to_have_count(0)
    expect(page.locator("#word-pos-section")).to_have_count(0)
    expect(page.locator("#word-profile-summary")).to_contain_text("75")
    expect(page.locator("#word-profile-summary")).not_to_contain_text("all forms")
    expect(page.locator("#word-profile-summary")).not_to_contain_text("content")
    expect(page.locator("#word-books-table thead th")).to_have_text(
        ["Book", "Occurrences", "Book Zipf frequency", "Distinctive", "Forms"]
    )
    expect(page.locator("#word-books-table tbody tr")).to_have_count(3)
    expect(
        page.locator("#word-books-table tbody tr", has_text="Former").locator("td").nth(1)
    ).to_have_text("10")
    expect(
        page.locator("#word-books-table tbody tr", has_text="Alpha").locator("td").nth(1)
    ).to_have_text("50")
    expect(
        page.locator("#word-books-table tbody tr", has_text="Alpha").locator("td").nth(2)
    ).to_have_text("50,000")
    expect(
        page.locator("#word-books-table tbody tr", has_text="Former")
    ).to_contain_text("Filtered")

    page.locator("#word-books-distinctive").check()
    expect(page.locator("#word-books-status")).to_have_text("Showing 1 of 3 books.")
    expect(page.locator("#word-books-table tbody tr")).to_have_count(1)
    expect(page.locator("#word-books-table tbody tr")).to_contain_text("Alpha")
    expect(page.locator("#word-books-distinctive")).to_be_checked()

    page.locator("#word-books-distinctive").uncheck()
    page.locator("#word-books-sort").select_option("lift")
    expect(page.locator("#word-books-table tbody tr").first).to_contain_text("Alpha")
    expect(page.locator("#word-books-table tbody tr").last).to_contain_text("Former")
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_words_search_remains_available_without_saved_languages(browser_page):
    page = browser_page
    mock_app(page, path="/words", languages=[], word_results=[])

    expect(page.locator("#word-search")).to_be_enabled()
    expect(page.locator("#word-language-fieldset")).to_have_js_property("disabled", True)
    expect(page.locator("#words-search-status")).to_contain_text(
        "No saved analyses or definitions are available yet"
    )

    page.locator("#word-search").fill("lem")
    expect(page.locator("#words-search-status")).to_have_text(
        "No saved words or definitions match the search."
    )


def test_word_language_selector_uses_chips(browser_page):
    page = browser_page
    mock_app(page, path="/words")
    all_languages = page.locator('#word-language-options input[value=""]')
    expect(all_languages).to_be_checked()

    page.locator('label[for="word-language-fi"]').click()
    expect(page.locator('#word-language-options input[value="fi"]')).to_be_checked()
    expect(page.locator('label[for="word-language-fi"]')).to_have_attribute(
        "title", "Finnish · 1 book"
    )
    assert page.evaluate("new URLSearchParams(location.search).get('language')") == "fi"
    expect(page.locator("#words-search-status")).to_have_text(
        "Type at least two characters to search words and definitions."
    )


def test_words_profile_hides_definitions_when_unavailable(browser_page):
    page = browser_page
    profile = {
        **WORD_PROFILE,
        "definitions": {
            "available": False,
            "reason": "No definition data is imported for this language.",
            "source": None,
            "senses": [],
            "truncated": False,
        },
    }
    mock_app(page, path="/words?lemma=lemon&language=en", word_profile=profile)
    expect(page.locator("#word-profile-title")).to_have_text("lemon")
    expect(page.locator("#word-definitions")).to_be_hidden()


def test_definition_only_profile_loads_from_direct_url(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/words?q=lemur&lemma=lemur&language=en",
        word_profile=DEFINITION_ONLY_PROFILE,
        dictionary_languages=[
            {"language": "en", "name": "wordnet", "entry_count": 206918},
        ],
    )

    expect(page.locator("#word-profile-title")).to_have_text("lemur")
    expect(page.locator("#word-profile-meta")).to_contain_text("definition only")
    expect(page.locator("#word-profile-meta")).to_contain_text(
        "Wordfreq Zipf score 2.30"
    )
    expect(page.locator("#word-search")).to_have_value("lemur")
    expect(page.locator("#word-results")).to_be_hidden()
    expect(page.locator("#words-search-status")).to_be_hidden()
    expect(page.locator("#word-definitions")).to_be_visible()
    expect(page.locator("#word-definition-list")).to_contain_text(
        "A small primate with a pointed snout"
    )
    expect(page.locator("#word-profile-summary")).to_be_hidden()
    expect(page.locator("#word-zipf-section")).to_be_hidden()
    expect(page.locator("#word-books-section")).to_be_hidden()
    expect(page.locator("#word-forms-section")).to_be_hidden()


def test_words_search_uses_dictionary_languages_without_saved_analyses(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/words",
        languages=[],
        word_results=[DEFINITION_ONLY_RESULT],
        word_profile=DEFINITION_ONLY_PROFILE,
        dictionary_languages=[
            {"language": "en", "name": "wordnet", "entry_count": 206918},
        ],
    )

    expect(page.locator("#word-language-fieldset")).to_have_js_property(
        "disabled", False
    )
    expect(page.locator("#words-search-status")).to_have_text(
        "Type at least two characters to search definitions."
    )
    page.locator("#word-search").fill("lemur")
    expect(page.locator("#word-results")).to_contain_text(
        "A small primate with a pointed snout"
    )


def test_words_search_shows_definition_only_dictionary_entries(browser_page):
    page = browser_page
    mock_app(
        page,
        path="/words",
        word_results=[DEFINITION_ONLY_RESULT],
        word_profile=DEFINITION_ONLY_PROFILE,
        dictionary_languages=[
            {"language": "en", "name": "wordnet", "entry_count": 206918},
        ],
    )

    page.locator("#word-search").fill("lemur")
    expect(page.locator("#word-results")).to_contain_text(
        "A small primate with a pointed snout"
    )
    expect(page.locator(".word-result-match").first).to_have_text("definition")
    expect(page.locator("#words-search-status")).to_have_text("1 match")
    page.locator(".word-result").first.click()

    expect(page).to_have_url(
        "http://book-analysis.test/words?q=lemur&lemma=lemur&language=en"
    )
    expect(page.locator("#word-results")).to_be_hidden()
    expect(page.locator("#word-search")).to_have_value("lemur")
    expect(page.locator("#words-search-status")).to_be_hidden()
    expect(page.locator("#word-profile-title")).to_have_text("lemur")
    expect(page.locator("#word-profile-meta")).to_contain_text("definition only")
    expect(page.locator("#word-count-note")).to_be_hidden()
    expect(page.locator("#word-definitions")).to_be_visible()
    expect(page.locator("#word-definition-list")).to_contain_text(
        "A small primate with a pointed snout"
    )
    expect(page.locator("#word-definitions-source")).to_contain_text("WordNet")
    expect(page.locator("#word-profile-summary")).to_be_hidden()
    expect(page.locator("#word-zipf-section")).to_be_hidden()
    expect(page.locator("#word-books-section")).to_be_hidden()
    expect(page.locator("#word-forms-section")).to_be_hidden()


def test_book_word_links_open_word_statistics(browser_page):
    page = browser_page
    hold_distinctive_comparisons(page)
    mock_app(page, path="/books/1")

    expect(page.locator("#choose-heading")).to_have_count(0)
    expect(page.locator("#panel-analysis > section").first).to_have_attribute(
        "aria-label", "Library"
    )
    cloud_link = page.locator("#word-cloud a.word-cloud-term", has_text="alpha")
    expect(cloud_link).to_have_attribute("href", "/words?lemma=alpha&language=en")
    table_link = page.locator("#frequencies a.lemma-word-link", has_text="alpha")
    expect(table_link).to_have_attribute("href", "/words?lemma=alpha&language=en")

    cloud_link.click()
    expect(page).to_have_url(
        "http://book-analysis.test/words?lemma=alpha&language=en"
    )
    expect(page.get_by_role("tab", name="Words")).to_have_attribute(
        "aria-selected", "true"
    )
    expect(page.locator("#word-profile-title")).to_have_text("alpha")


def test_words_search_requires_two_characters_and_links_to_book(browser_page):
    page = browser_page
    mock_app(page, path="/words?lemma=lemon&language=en")

    page.locator("#word-search").fill("l")
    expect(page.locator("#words-search-status")).to_have_text(
        "Type at least two characters to search words and definitions."
    )
    expect(page.locator("#word-results")).to_be_hidden()

    page.locator("#word-search").fill("lem")
    expect(page.locator("#word-results")).to_contain_text("lemonade")
    page.locator("#word-results .word-result").first.click()
    expect(page.locator("#word-profile-title")).to_have_text("lemon")

    link = page.locator("#word-books-table a", has_text="Alpha")
    expect(link).to_have_attribute("href", "/books/1")
    link.click()
    expect(page).to_have_url("http://book-analysis.test/books/1")
    expect(page.get_by_role("tab", name="Book details")).to_have_attribute(
        "aria-selected", "true"
    )
