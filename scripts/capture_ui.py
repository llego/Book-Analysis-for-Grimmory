"""Capture the running Grimmory UI with headless Chromium for visual review."""

import argparse
import shutil
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


DEFAULT_OUTPUT = Path("/tmp/opencode/grimmory-ui.png")


def capture_ui(url: str, output: Path, book_id: str | None, timeout_ms: int) -> None:
    chromium = shutil.which("chromium")
    if not chromium:
        raise SystemExit("Chromium is unavailable; run this from the x86_64 Nix dev shell.")

    output.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=chromium,
        )
        try:
            page = browser.new_page(
                viewport={"width": 1440, "height": 1100},
                device_scale_factor=1,
            )
            page.set_default_timeout(timeout_ms)
            page.goto(url, wait_until="domcontentloaded")

            page.wait_for_function(
                """() => {
                  const picker = document.querySelector('#book-picker-trigger');
                  const status = document.querySelector('#status');
                  return (picker && !picker.disabled) ||
                    status?.classList.contains('error') ||
                    status?.textContent === 'The Grimmory API returned no books.';
                }""",
                timeout=timeout_ms,
            )
            status = page.locator("#status")
            if status.evaluate("element => element.classList.contains('error')"):
                raise SystemExit(f"The UI reported an error: {status.inner_text()}")

            if book_id:
                page.locator("#book-picker-trigger").click()
                option_index = page.locator(".book-option").evaluate_all(
                    "(options, id) => options.findIndex(option => option.dataset.bookId === id)",
                    book_id,
                )
                if option_index < 0:
                    raise SystemExit("The requested book ID is not in the visible Grimmory catalog.")
                page.locator(".book-option").nth(option_index).click()
                analyze_button = page.locator("#analyze-button")
                if not analyze_button.is_enabled():
                    raise SystemExit("The selected book is not a supported EPUB.")

                analyze_button.click()
                page.wait_for_function(
                    """() => {
                      const status = document.querySelector('#status');
                      return status?.textContent === 'Analysis complete.' ||
                        status?.classList.contains('error');
                    }""",
                    timeout=timeout_ms,
                )
                if status.evaluate("element => element.classList.contains('error')"):
                    raise SystemExit(f"Analysis failed: {status.inner_text()}")
                page.locator("#results-section:not([hidden])").wait_for()

            page.screenshot(path=str(output), full_page=True, animations="disabled")
        except PlaywrightTimeoutError as exc:
            raise SystemExit(
                "Timed out waiting for the UI or analysis. Check that the server is running "
                "with Grimmory credentials loaded."
            ) from exc
        finally:
            browser.close()

    print(f"Screenshot saved to {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8455/", help="Running UI URL")
    parser.add_argument(
        "--book-id",
        help="Optionally analyze this visible Grimmory EPUB before capturing results",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout-ms", type=int, default=180_000)
    args = parser.parse_args()
    capture_ui(args.url, args.output, args.book_id, args.timeout_ms)


if __name__ == "__main__":
    main()
