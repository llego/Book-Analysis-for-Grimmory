"""Validate and parse unencrypted EPUBs downloaded from Grimmory."""
import io
import re
import posixpath
import zipfile
from pathlib import PurePosixPath
from typing import Dict, List, Any, Optional
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
import ebooklib
from ebooklib import epub

_CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
_OPF_NS = "http://www.idpf.org/2007/opf"
_XMLENC_NS = "http://www.w3.org/2001/04/xmlenc#"
_FONT_OBFUSCATION_ALGORITHMS = frozenset({
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
})
_FONT_MEDIA_TYPES = frozenset({
    "application/font-sfnt",
    "application/font-woff",
    "application/vnd.ms-fontobject",
    "application/vnd.ms-opentype",
    "application/x-font-opentype",
    "application/x-font-otf",
    "application/x-font-truetype",
    "application/x-font-ttf",
    "application/x-font-woff",
    "application/x-font-woff2",
    "font/collection",
    "font/otf",
    "font/sfnt",
    "font/ttf",
    "font/woff",
    "font/woff2",
})
_FONT_EXTENSIONS = frozenset({".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2"})
_MAX_ENCRYPTION_MANIFEST_BYTES = 1024 * 1024


def _resolve_epub_path(base: PurePosixPath, reference: str) -> PurePosixPath | None:
    """Resolve a package-relative reference without allowing it outside the archive."""
    try:
        path = unquote(urlsplit(reference).path).lstrip("/")
        normalized = posixpath.normpath(str(base / path))
        if normalized in {"", ".", ".."} or normalized.startswith("../"):
            return None
        return PurePosixPath(normalized)
    except ValueError:
        return None


def _epub_font_resources(
    archive: zipfile.ZipFile,
) -> tuple[PurePosixPath, set[PurePosixPath]] | None:
    """Return the OPF directory and declared font resources, or None if unreadable."""
    names = {name.casefold(): name for name in archive.namelist()}
    container_name = names.get("meta-inf/container.xml")
    if container_name is None:
        return None
    try:
        container = ET.fromstring(archive.read(container_name))
        rootfile = container.find(f".//{{{_CONTAINER_NS}}}rootfile")
        if rootfile is None:
            return None
        opf_path = rootfile.get("full-path", "").strip()
        opf_name = names.get(opf_path.casefold())
        if not opf_name:
            return None
        package = ET.fromstring(archive.read(opf_name))
    except (ET.ParseError, DefusedXmlException):
        return None

    opf_dir = PurePosixPath(opf_name).parent
    fonts = set()
    for item in package.findall(f".//{{{_OPF_NS}}}item"):
        media_type = item.get("media-type", "").strip().casefold()
        href = item.get("href", "").strip()
        if href and media_type in _FONT_MEDIA_TYPES:
            resolved = _resolve_epub_path(opf_dir, href)
            if resolved is not None:
                fonts.add(resolved)
    return opf_dir, fonts


def _encryption_manifest_only_obfuscates_fonts(
    archive: zipfile.ZipFile, manifest_name: str
) -> bool:
    """Return True when an EPUB encryption manifest contains no content encryption.

    EPUBs may list font obfuscation in META-INF/encryption.xml. That is not DRM
    and does not affect the readable text, so it must not be rejected as an
    encrypted book. Any other EncryptedData entry, unknown algorithm, or
    non-font target is treated as encrypted content.
    """
    manifest = archive.read(manifest_name)
    if len(manifest) > _MAX_ENCRYPTION_MANIFEST_BYTES:
        return False
    try:
        root = ET.fromstring(manifest)
    except (ET.ParseError, DefusedXmlException):
        return False
    if root.tag != f"{{{_CONTAINER_NS}}}encryption":
        return False

    entries = list(root)
    if not entries:
        return False

    font_resources = _epub_font_resources(archive)
    for entry in entries:
        if entry.tag != f"{{{_XMLENC_NS}}}EncryptedData":
            return False
        methods = entry.findall(f"{{{_XMLENC_NS}}}EncryptionMethod")
        references = entry.findall(
            f"{{{_XMLENC_NS}}}CipherData/{{{_XMLENC_NS}}}CipherReference"
        )
        if len(methods) != 1 or len(references) != 1:
            return False
        if methods[0].get("Algorithm", "").strip() not in _FONT_OBFUSCATION_ALGORITHMS:
            return False
        uri = references[0].get("URI", "").strip()
        if not uri:
            return False

        if font_resources is not None:
            opf_dir, fonts = font_resources
            candidates = {
                resolved
                for resolved in (
                    _resolve_epub_path(PurePosixPath("."), uri),
                    _resolve_epub_path(opf_dir, uri),
                )
                if resolved is not None
            }
            if not candidates.intersection(fonts):
                return False
        else:
            target = _resolve_epub_path(PurePosixPath("."), uri)
            if target is None or target.suffix.casefold() not in _FONT_EXTENSIONS:
                return False
    return True


class BookParser:
    def _parse_epub(self, source: io.BytesIO, book_id: Optional[str] = None) -> Dict[str, Any]:
        book = epub.read_epub(source)
        title_meta = book.get_metadata("DC", "title")
        title_str = title_meta[0][0] if title_meta else "book"
        creator_meta = book.get_metadata("DC", "creator")
        author_str = creator_meta[0][0] if creator_meta else "Unknown"

        full_text: List[str] = []
        chapters: List[Dict[str, Any]] = []
        chap_num = 1

        for item in book.get_items():
            if item.get_type() == ebooklib.ITEM_DOCUMENT:
                soup = BeautifulSoup(item.get_content().decode("utf-8", errors="replace"), "html.parser")
                text = soup.get_text()
                clean = re.sub(r"\s+", " ", text).strip()
                if len(clean) > 80:
                    full_text.append(clean)
                    chapters.append({"id": chap_num, "title": f"Chapter {chap_num}", "text": clean})
                    chap_num += 1

        raw_text = "\n\n".join(full_text)
        return self._build_book_structure(
            raw_text=raw_text,
            clean_text=raw_text,
            title=title_str,
            author=author_str,
            book_id=book_id or "epub",
            chapters=chapters,
        )

    def parse_unencrypted_epub_bytes(
        self, content: bytes, book_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Validate and parse an unencrypted EPUB downloaded from Grimmory."""
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = {name.casefold() for name in archive.namelist()}
                if "mimetype" not in names or "meta-inf/container.xml" not in names:
                    raise ValueError("The downloaded file is not a valid EPUB package.")
                mimetype_name = next(name for name in archive.namelist() if name.casefold() == "mimetype")
                if archive.read(mimetype_name).strip() != b"application/epub+zip":
                    raise ValueError("The downloaded file is not an EPUB.")
                encryption_name = next(
                    (name for name in archive.namelist() if name.casefold() == "meta-inf/encryption.xml"),
                    None,
                )
                if encryption_name is not None:
                    if not _encryption_manifest_only_obfuscates_fonts(archive, encryption_name):
                        raise ValueError("Encrypted EPUBs are not supported.")
        except zipfile.BadZipFile as exc:
            raise ValueError("The downloaded file is not a valid EPUB package.") from exc

        # A terminated analysis process must not leave the downloaded book on
        # disk. EbookLib accepts the already validated ZIP as an in-memory file.
        return self._parse_epub(io.BytesIO(content), book_id=book_id)

    def _build_book_structure(
        self,
        raw_text: str,
        clean_text: str,
        title: str,
        author: str,
        book_id: str,
        chapters: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        verses: List[Dict[str, Any]] = []
        verse_idx = 1

        for chap in chapters:
            chap_id = chap["id"]
            chap_title = chap["title"]
            paras = [p.strip() for p in re.split(r"(?:\r?\n\s*){2,}", chap["text"]) if p.strip()]
            if len(paras) <= 1:
                from analyzer.nltk_helper import tokenize_sentences
                paras = tokenize_sentences(chap["text"])

            for p_num, para in enumerate(paras, 1):
                clean_para = re.sub(r"\s+", " ", para)
                if len(clean_para) > 10:
                    verses.append({
                        "id": verse_idx,
                        "chapter_id": chap_id,
                        "chapter_title": chap_title,
                        "verse_num": p_num,
                        "text": clean_para,
                        "word_count": len(clean_para.split()),
                    })
                    verse_idx += 1

        return {
            "id": book_id,
            "title": title,
            "author": author,
            "raw_text": raw_text,
            "clean_text": clean_text,
            "total_characters": len(clean_text),
            "chapters": chapters,
            "verses": verses,
            "total_chapters": len(chapters),
            "total_verses": len(verses),
        }
