"""Load source documents from a folder, a PDF or a web page."""
from __future__ import annotations

import io
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlencode, urlparse

from .llm import _OPENER

MAX_BYTES = 5_000_000
MAX_ARTICLE = 60_000   # characters. Longer articles would use up a free AI key's limit per minute.
WIKIPEDIA = "https://en.wikipedia.org/w/api.php?"


class _Text(HTMLParser):
    _BLOCKS = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "section"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(markup: str) -> str:
    parser = _Text()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def pdf_text(data: bytes) -> str:
    """Text of a PDF. Needs the optional package pypdf. A scanned page has no text to read."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF files need one extra package. Run: py -3 -m pip install pypdf") from exc
    try:
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    except Exception as exc:   # pypdf raises many types for damaged or locked files
        raise ValueError(f"This PDF could not be read: {exc}") from exc
    if not text.strip():
        raise ValueError("This PDF has no text. It may be a scan.")
    return text


def _check_public(url: str) -> None:
    """Refuse addresses inside this computer or its network."""
    parts = urlparse(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        raise ValueError("Please use a normal web link that starts with https://")
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"The website {parts.hostname} was not found.") from exc
    if not all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found):
        raise ValueError("That link points to a private address, so it was not opened.")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str) -> tuple[str, str]:
    """Return (name, text) for one public web page, text file or PDF."""
    url = url.strip()
    _check_public(url)
    request = urllib.request.Request(url, headers={"User-Agent": "IntelliResearch/0.1"})
    try:
        with urllib.request.build_opener(_Redirects).open(request, timeout=20) as response:
            data = response.read(MAX_BYTES + 1)
            kind, charset = response.headers.get_content_type(), response.headers.get_content_charset() or "utf-8"
            final = urlparse(response.url)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"The website refused the request (HTTP {exc.code}).") from exc
    except (OSError, urllib.error.URLError) as exc:
        raise ValueError(f"The page could not be opened: {getattr(exc, 'reason', exc)}") from exc
    if len(data) > MAX_BYTES:
        raise ValueError(f"The page is larger than {MAX_BYTES // 1_000_000} MB.")
    if kind == "application/pdf":
        text = pdf_text(data)
    elif kind.startswith("text/") or kind == "application/xhtml+xml":
        try:
            text = data.decode(charset, errors="replace")
        except LookupError:
            text = data.decode("utf-8", errors="replace")
        text = html_text(text) if "html" in kind else text
    else:
        raise ValueError(f"This link is not a page, text or PDF ({kind}).")
    if not text.strip():
        raise ValueError("The page has no readable text. It may need a browser to load.")
    return unquote(final.netloc + final.path).rstrip("/"), text


def look_up(topic: str) -> tuple[str, str, bool]:
    """Return (name, text, shortened) for the English Wikipedia article that best matches a topic."""
    topic = topic.strip()
    if not topic:
        raise ValueError("Please type a topic.")
    if len(topic) > 200:
        raise ValueError("Please use a shorter topic, such as solar panels.")
    query = urlencode({"action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrsearch": topic,
                       "gsrlimit": 1, "prop": "extracts", "explaintext": 1})
    request = urllib.request.Request(WIKIPEDIA + query, headers={"User-Agent": "IntelliResearch/0.1"})
    try:
        with _OPENER.open(request, timeout=20) as response:
            data = json.loads(response.read(MAX_BYTES))
    except (OSError, ValueError) as exc:
        raise ValueError("Wikipedia could not be reached. Please try again in a minute.") from exc
    pages = (data.get("query") or {}).get("pages") or []
    text = pages[0].get("extract", "") if pages else ""
    text = re.split(r"\n== (?:See also|References|Notes|Further reading|External links) ==", text)[0].strip()
    if not text:
        raise ValueError(f"No Wikipedia article was found for {topic}. Try other words.")
    shortened = len(text) > MAX_ARTICLE
    if shortened:
        text = text[:MAX_ARTICLE].rpartition("\n")[0]
    return f"Wikipedia: {pages[0]['title']}", text, shortened


def load_folder(folder: Path) -> tuple[dict[str, str], list[str]]:
    """Return ({name: text}, [why a file was skipped])."""
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder.")
    documents, skipped = {}, []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        name = path.relative_to(folder).as_posix()
        if path.suffix.lower() not in {".txt", ".md", ".html", ".htm", ".pdf"}:
            skipped.append(f"{name}: unsupported file type")
        elif path.stat().st_size > MAX_BYTES:
            skipped.append(f"{name}: larger than {MAX_BYTES // 1_000_000} MB")
        else:
            try:
                text = pdf_text(path.read_bytes()) if path.suffix.lower() == ".pdf" else path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                skipped.append(f"{name}: not UTF-8 text")
                continue
            except ValueError as exc:
                skipped.append(f"{name}: {exc}")
                continue
            if path.suffix.lower() in {".html", ".htm"}:
                text = html_text(text)
            if text.strip():
                documents[name] = text
            else:
                skipped.append(f"{name}: empty")
    return documents, skipped
