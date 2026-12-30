"""Load source documents from a folder."""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

MAX_BYTES = 5_000_000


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


def load_folder(folder: Path) -> tuple[dict[str, str], list[str]]:
    """Return ({name: text}, [why a file was skipped])."""
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder.")
    documents, skipped = {}, []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        name = path.relative_to(folder).as_posix()
        if path.suffix.lower() not in {".txt", ".md", ".html", ".htm"}:
            skipped.append(f"{name}: unsupported file type")
        elif path.stat().st_size > MAX_BYTES:
            skipped.append(f"{name}: larger than {MAX_BYTES // 1_000_000} MB")
        else:
            try:
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                skipped.append(f"{name}: not UTF-8 text")
                continue
            if path.suffix.lower() in {".html", ".htm"}:
                text = html_text(text)
            if text.strip():
                documents[name] = text
            else:
                skipped.append(f"{name}: empty")
    return documents, skipped
