"""Read-only Grimmory API client and response normalization."""

import os
import math
import re
import threading
from pathlib import PurePath
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests


class GrimmoryError(Exception):
    """A safe-to-display integration error."""

    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def get_public_grimmory_url() -> str | None:
    """Return a safe browser-facing URL, independent of the internal API URL."""
    value = os.getenv("GRIMMORY_PUBLIC_URL", "").strip()
    if not value or "\\" in value or any(char.isspace() or ord(char) < 32 for char in value):
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            return None
        # Access validates the port, including invalid or out-of-range values.
        _ = parsed.port
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))
    except ValueError:
        return None


def _author_records(value: Any) -> list[dict[str, str | None]]:
    if value is None:
        return []
    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, list):
        return []

    records = []
    for author in value:
        if isinstance(author, str):
            name = author
            author_id = None
        elif isinstance(author, dict):
            name = author.get("name") or author.get("authorName") or author.get("displayName")
            author_id = author.get("id")
            if author_id is None:
                author_id = author.get("authorId")
        else:
            name = None
            author_id = None
        if name and str(name).strip():
            normalized_id = str(author_id).strip() if author_id is not None else None
            records.append({
                "id": normalized_id or None,
                "name": str(name).strip(),
            })
    return records


def _reading_status(value: Any) -> str | None:
    """Convert Grimmory's status enum into a concise, stable display label."""
    if not isinstance(value, str) or not value.strip():
        return None

    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value.strip())
    normalized = re.sub(r"[_-]+", " ", normalized).strip().lower()
    known = {
        "not read": "Not started",
        "unread": "Not started",
        "not started": "Not started",
        "to read": "Not started",
        "in progress": "In progress",
        "reading": "In progress",
        "read": "Finished",
        "finished": "Finished",
        "completed": "Finished",
    }
    return known.get(normalized, normalized.capitalize())


def _reading_progress(book: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize the available EPUB/PDF position without exposing reader locators."""
    for source_field, format_name in (("epubProgress", "EPUB"), ("pdfProgress", "PDF")):
        progress = book.get(source_field)
        if not isinstance(progress, dict) or not progress:
            continue

        percentage = progress.get("percentage")
        if isinstance(percentage, bool) or not isinstance(percentage, (int, float)):
            percentage = None
        elif not math.isfinite(percentage) or not 0 <= percentage <= 100:
            percentage = None

        page = progress.get("page") if format_name == "PDF" else None
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            page = None

        if percentage is not None or page is not None:
            return {"format": format_name, "percentage": percentage, "page": page}
    return None


def normalize_book(book: dict[str, Any]) -> dict[str, Any]:
    """Map a Grimmory book response to the companion's stable UI shape."""
    metadata = book.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}

    primary_file = book.get("primaryFile") or book.get("primary_file") or {}
    if not isinstance(primary_file, dict):
        primary_file = {}

    file_name = str(primary_file.get("fileName") or primary_file.get("name") or "")
    extension = str(primary_file.get("extension") or PurePath(file_name).suffix).lower().lstrip(".")
    book_type = str(primary_file.get("bookType") or "").lower()
    supported = extension == "epub" or book_type == "epub"

    author_records = _author_records(book.get("authors") or metadata.get("authors"))
    authors = [author["name"] for author in author_records]
    title = metadata.get("title") or book.get("title") or "Untitled"
    book_id = book.get("id")

    return {
        "id": book_id,
        "title": str(title),
        "subtitle": metadata.get("subtitle"),
        "authors": authors,
        "author_records": author_records,
        "author": ", ".join(authors) or "Unknown author",
        "series": metadata.get("seriesName"),
        "series_number": metadata.get("seriesNumber"),
        "publisher": metadata.get("publisher"),
        "published_date": metadata.get("publishedDate"),
        "language": metadata.get("language"),
        "description": metadata.get("description") or book.get("description"),
        "isbn13": metadata.get("isbn13"),
        "isbn10": metadata.get("isbn10"),
        "library_name": book.get("libraryName"),
        "primary_file": {
            "id": primary_file.get("id"),
            "name": file_name or None,
            "extension": extension or book_type or None,
            "book_type": book_type or None,
        },
        "supported": supported,
        "read_status": _reading_status(book.get("readStatus")),
        "reading_progress": _reading_progress(book),
    }


class GrimmoryClient:
    """Small server-side client for Grimmory's REST API.

    Credentials are read from the environment and are never included in errors
    or logs. API response details stay behind this adapter.
    """

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        timeout: float = 20,
        max_download_bytes: int = 200 * 1024 * 1024,
        max_cover_bytes: int = 20 * 1024 * 1024,
        session: requests.Session | None = None,
    ):
        parsed_url = urlsplit(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise GrimmoryError("GRIMMORY_BASE_URL must be an http(s) URL.", status_code=503)
        if parsed_url.username or parsed_url.password:
            raise GrimmoryError("Do not put credentials in GRIMMORY_BASE_URL.", status_code=503)

        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.max_download_bytes = max_download_bytes
        self.max_cover_bytes = max_cover_bytes
        self.session = session or requests.Session()
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._token_lock = threading.RLock()

    @classmethod
    def from_env(cls) -> "GrimmoryClient":
        required = {
            "GRIMMORY_BASE_URL": os.getenv("GRIMMORY_BASE_URL", "").strip(),
            "GRIMMORY_USERNAME": os.getenv("GRIMMORY_USERNAME", "").strip(),
            "GRIMMORY_PASSWORD": os.getenv("GRIMMORY_PASSWORD", ""),
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise GrimmoryError(
                "Grimmory integration is not configured. Set: " + ", ".join(missing) + ".",
                status_code=503,
            )
        return cls(**{
            "base_url": required["GRIMMORY_BASE_URL"],
            "username": required["GRIMMORY_USERNAME"],
            "password": required["GRIMMORY_PASSWORD"],
        })

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    @staticmethod
    def _response_json(response: requests.Response, context: str) -> dict[str, Any]:
        try:
            payload = response.json()
        except (ValueError, requests.exceptions.JSONDecodeError) as exc:
            raise GrimmoryError(f"Grimmory returned invalid JSON for {context}.") from exc
        if not isinstance(payload, dict):
            raise GrimmoryError(f"Grimmory returned an unexpected response for {context}.")
        return payload

    def _auth_post(self, path: str, payload: dict[str, str], context: str) -> dict[str, Any]:
        try:
            response = self.session.request(
                "POST", self._url(path), json=payload, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise GrimmoryError("Could not reach Grimmory's authentication endpoint.") from exc

        try:
            if response.status_code >= 400:
                if response.status_code == 401:
                    message = "Grimmory login failed; check the configured account credentials."
                else:
                    message = f"Grimmory authentication failed (HTTP {response.status_code})."
                raise GrimmoryError(message)
            return self._response_json(response, context)
        finally:
            response.close()

    def _save_tokens(self, payload: dict[str, Any]) -> None:
        access_token = payload.get("accessToken")
        if not isinstance(access_token, str) or not access_token:
            raise GrimmoryError("Grimmory authentication response did not contain an access token.")
        self._access_token = access_token
        refresh_token = payload.get("refreshToken")
        if isinstance(refresh_token, str) and refresh_token:
            self._refresh_token = refresh_token

    def _login_locked(self) -> None:
        payload = self._auth_post(
            "/api/v1/auth/login",
            {"username": self.username, "password": self.password},
            "login",
        )
        self._save_tokens(payload)

    def _refresh_locked(self) -> None:
        if not self._refresh_token:
            self._login_locked()
            return
        try:
            payload = self._auth_post(
                "/api/v1/auth/refresh", {"refreshToken": self._refresh_token}, "token refresh"
            )
            self._save_tokens(payload)
        except GrimmoryError:
            self._access_token = None
            self._refresh_token = None
            self._login_locked()

    def _get_access_token(self) -> str:
        with self._token_lock:
            if not self._access_token:
                self._login_locked()
            return self._access_token  # type: ignore[return-value]

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        for attempt in range(2):
            token = self._get_access_token()
            headers = dict(kwargs.pop("headers", {}) or {})
            headers["Authorization"] = f"Bearer {token}"
            try:
                response = self.session.request(
                    method,
                    self._url(path),
                    headers=headers,
                    timeout=self.timeout,
                    **kwargs,
                )
            except requests.RequestException as exc:
                raise GrimmoryError("Could not reach the Grimmory API.") from exc

            if response.status_code == 401 and attempt == 0:
                response.close()
                with self._token_lock:
                    self._refresh_locked()
                continue
            if response.status_code >= 400:
                status_code = response.status_code
                response.close()
                if status_code == 403:
                    message = "Grimmory denied this request; check the user's library and download permissions."
                elif status_code == 404:
                    message = "The book was not found in Grimmory."
                elif status_code == 401:
                    message = "Grimmory authentication failed. Check the configured account."
                else:
                    message = f"Grimmory API request failed (HTTP {status_code})."
                raise GrimmoryError(message)
            return response
        raise GrimmoryError("Grimmory authentication failed after refreshing the access token.")

    @staticmethod
    def _book_list(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, dict):
            wrapper = payload
            payload = wrapper.get("books")
            if payload is None:
                payload = wrapper.get("content")
            # The documented endpoint returns the whole library as an array.
            # If a changed API returns an explicitly paginated wrapper, never
            # silently treat one page as the complete library.
            total_pages = wrapper.get("totalPages")
            total_elements = wrapper.get("totalElements")
            page_number = wrapper.get("number")
            if (
                wrapper.get("last") is False
                or wrapper.get("first") is False
                or (isinstance(total_pages, int) and not isinstance(total_pages, bool) and total_pages > 1)
                or (isinstance(page_number, int) and not isinstance(page_number, bool) and page_number > 0)
                or (isinstance(payload, list) and isinstance(total_elements, int)
                    and not isinstance(total_elements, bool) and total_elements > len(payload))
            ):
                raise GrimmoryError("Grimmory returned an incomplete paginated book list.")
        if not isinstance(payload, list):
            raise GrimmoryError("Grimmory returned an unexpected book list.")
        if any(not isinstance(book, dict) or book.get("id") is None for book in payload):
            raise GrimmoryError("Grimmory returned a book without the required ID.")
        return [normalize_book(book) for book in payload]

    def list_books(self) -> list[dict[str, Any]]:
        response = self._request(
            "GET",
            "/api/v1/books",
            params={"withDescription": "true", "stripForListView": "false"},
        )
        try:
            return self._book_list(response.json())
        except ValueError as exc:
            raise GrimmoryError("Grimmory returned invalid JSON for the book list.") from exc
        finally:
            response.close()

    def list_author_link_targets(self) -> dict[str, str]:
        """Resolve unique exact names for links without assigning author identities."""
        response = self._request("GET", "/api/v1/authors")
        try:
            payload = response.json()
        except ValueError as exc:
            raise GrimmoryError("Grimmory returned invalid JSON for the author list.") from exc
        finally:
            response.close()
        if not isinstance(payload, list):
            raise GrimmoryError("Grimmory returned an unexpected author list.")

        targets = {}
        seen = set()
        for author in payload:
            if not isinstance(author, dict) or not isinstance(author.get("name"), str):
                continue
            name = author["name"].strip()
            if not name:
                continue
            if name in seen:
                targets.pop(name, None)
                continue
            seen.add(name)
            author_id = author.get("id")
            if isinstance(author_id, (int, str)) and not isinstance(author_id, bool):
                author_id = str(author_id)
                if re.fullmatch(r"[1-9][0-9]*", author_id):
                    targets[name] = author_id
        return targets

    def get_book(self, book_id: int) -> dict[str, Any]:
        response = self._request(
            "GET", f"/api/v1/books/{book_id}", params={"withDescription": "true"}
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise GrimmoryError("Grimmory returned invalid JSON for the book.") from exc
        finally:
            response.close()
        if isinstance(payload, dict) and isinstance(payload.get("book"), dict):
            payload = payload["book"]
        if not isinstance(payload, dict) or payload.get("id") is None:
            raise GrimmoryError("Grimmory returned an unexpected book response.")
        return normalize_book(payload)

    def get_book_cover(self, book_id: int) -> tuple[bytes, str]:
        """Fetch a bounded cover image without exposing Grimmory credentials."""
        try:
            response = self._request(
                "GET", f"/api/v1/media/book/{book_id}/cover", stream=True
            )
        except GrimmoryError as exc:
            if exc.detail == "The book was not found in Grimmory.":
                raise GrimmoryError("No cover image is available for this book.", status_code=404) from exc
            raise

        try:
            media_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if not media_type.startswith("image/"):
                raise GrimmoryError("Grimmory returned an invalid book cover image.")

            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError as exc:
                    raise GrimmoryError("Grimmory returned an invalid cover image size.") from exc
                if declared_size > self.max_cover_bytes:
                    raise GrimmoryError("The book cover exceeds the configured image size limit.", status_code=413)

            chunks = []
            total = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > self.max_cover_bytes:
                    raise GrimmoryError("The book cover exceeds the configured image size limit.", status_code=413)
                chunks.append(chunk)
            if not chunks:
                raise GrimmoryError("Grimmory returned an empty book cover image.")
            return b"".join(chunks), media_type
        except requests.RequestException as exc:
            raise GrimmoryError("The book cover download from Grimmory failed.") from exc
        finally:
            response.close()

    def download_book(self, book_id: int) -> bytes:
        response = self._request("GET", f"/api/v1/books/{book_id}/download", stream=True)
        try:
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError as exc:
                    raise GrimmoryError("Grimmory returned an invalid book file size.") from exc
                if declared_size > self.max_download_bytes:
                    raise GrimmoryError("The EPUB exceeds the configured download size limit.", status_code=413)

            chunks = []
            total = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > self.max_download_bytes:
                    raise GrimmoryError("The EPUB exceeds the configured download size limit.", status_code=413)
                chunks.append(chunk)
            if not chunks:
                raise GrimmoryError("Grimmory returned an empty book file.")
            return b"".join(chunks)
        except requests.RequestException as exc:
            raise GrimmoryError("The book download from Grimmory failed.") from exc
        finally:
            response.close()
