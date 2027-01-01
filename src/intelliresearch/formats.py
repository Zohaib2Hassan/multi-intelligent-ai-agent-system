"""Read uploaded files. The real content decides the type, never the file name alone.

Every piece of text keeps its place (page, slide, sheet and cells, section or lines). Nothing in a file is ever run.
read_safely() works in a separate process with a time limit, so a broken or hostile file cannot stop the app.
"""
from __future__ import annotations

import ast
import csv
import gzip
import io
import json
import re
import subprocess
import sys
import tarfile
import zipfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from .sources import html_text

MAX_FILE = 50_000_000
MAX_TEXT, MAX_ROWS, MAX_COLUMNS = 2_000_000, 50_000, 200
MAX_ENTRIES, MAX_UNPACKED, MAX_ENTRY, MAX_RATIO = 1000, 200_000_000, 50_000_000, 200
CHUNK = 1500
SECONDS = 60

CODE = {"py", "js", "ts", "jsx", "tsx", "css", "sql", "java", "cpp", "cc", "h", "hpp", "c", "cs", "go", "rs", "rb", "php", "r", "sh", "ps1",
        "bat", "yaml", "yml", "toml", "ini"}
IMAGES = {"png", "jpeg", "webp"}   # Gemini can read these
# format: (name for people, status when all is well, note). The page shows this list, so it must stay true.
REGISTRY = {
    "pdf": ("PDF", "supported", "Needs the free package pypdf. Scanned pages, pictures and some protected PDFs are not read."),
    "docx": ("Word (docx)", "supported", "Text, headings, tables, notes, page headers and footers. Pictures and comments are not read."),
    "odt": ("OpenDocument text", "supported", "Text, headings and tables."),
    "rtf": ("Rich text (rtf)", "partial", "Plain text only."),
    "txt": ("Text", "supported", ""), "md": ("Markdown", "supported", ""), "log": ("Log file", "supported", ""),
    "html": ("Web page (html)", "supported", "The text. Scripts are never run."),
    "xlsx": ("Excel (xlsx)", "supported", "Values, dates and saved formula results. Charts are not read."),
    "ods": ("OpenDocument sheet", "supported", "Values."), "csv": ("CSV", "supported", ""), "tsv": ("TSV", "supported", ""),
    "json": ("JSON", "supported", ""), "xml": ("XML", "supported", ""),
    "pptx": ("PowerPoint (pptx)", "supported", "Slide text, tables and notes. Pictures are not read."),
    "odp": ("OpenDocument slides", "supported", "Slide text."),
    "ipynb": ("Notebook (ipynb)", "supported", "Cells and saved text results. Never run."),
    "code": ("Program code", "supported", "Read by lines. Never run."),
    "image": ("Picture (png, jpg, webp)", "partial", "Google Gemini reads the text, only when you ask for it."),
    "zip": ("ZIP", "partial", "Files inside are read, but not archives inside archives."), "tar": ("TAR and GZ", "partial", "Same as ZIP."),
    "oldoffice": ("Old Office (doc, xls, ppt)", "unsupported", "Save it as docx, xlsx or pptx first."),
    "otherimage": ("Picture (gif, bmp, tiff)", "unsupported", "Save it as png first."),
    "parquet": ("Parquet", "unsupported", "Save it as csv first."), "media": ("Sound and video", "unsupported", ""),
    "unknown": ("Unknown", "unsupported", ""),
}
# Text that tries to command an AI. It is only a warning: the real protection is that code checks every quote.
ORDERS = re.compile(r"(?:ignore|disregard|forget|override)\s+(?:\w+\s+){0,4}(?:instructions?|rules|prompts?)|system\s*prompt|you are now\b|"
                    r"\b(?:AI|assistant|language model)s?\b[^.\n]{0,40}\bmust\b", re.IGNORECASE)


class Refused(ValueError):
    """The file cannot be read. status says why: unsupported, encrypted or failed."""
    def __init__(self, status: str, text: str):
        super().__init__(text)
        self.status = status


class Reading:
    def __init__(self, format: str):
        self.format, self.parts, self.tables, self.warnings, self.meta = format, [], [], [], {}
        self.size, self.partial = 0, False

    def warn(self, text: str, partial: bool = True) -> None:
        if text not in self.warnings:
            self.warnings.append(text)
        self.partial |= partial

    def add(self, kind: str, loc: dict, label: str, text: str) -> None:
        text = text.replace("\x00", "").strip("\n")
        if not text.strip():
            return
        if self.size + len(text) > MAX_TEXT:
            return self.warn(f"Only the first {MAX_TEXT // 1_000_000} million characters were read.")
        self.size += len(text)
        self.parts.append({"kind": kind, "loc": loc, "label": label, "text": text})

    def lines(self, text: str, kind: str = "text", starts: dict[int, str] | None = None, what: str = "Lines") -> None:
        """Cut text into parts at headings, symbols or empty lines, and remember the line numbers."""
        starts, block, first, size, section = starts or {}, [], 1, 0, ""

        def flush(last):
            nonlocal block, size
            place = f"{what} {first}-{last}" if last > first else f"{what.removesuffix('s')} {first}"
            self.add(kind, {"line_start": first, "line_end": last, **({"section": section} if section else {})},
                     f"{section}, {place.lower()}" if section else place, "\n".join(block))
            block, size = [], 0
        rows = text.splitlines()
        for number, line in enumerate(rows, 1):
            full = size + len(line) > CHUNK or (size > CHUNK * .6 and not line.strip())
            if block and (full or number in starts):
                flush(number - 1)
            if not block:
                first = number
            section = starts.get(number, section)
            while len(line) > CHUNK * 2:   # one endless line
                block.append(line[:CHUNK])
                flush(number)
                first, line = number, line[CHUNK:]
            block.append(line)
            size += len(line) + 1
        if block:
            flush(len(rows))

    def table(self, name: str, rows: list[list], first_row: int = 1, sheet: str = "") -> None:
        """Rows as text with their column names, 20 rows or 1500 characters in one part."""
        rows = [r[:MAX_COLUMNS] for r in rows]
        while rows and not any(c not in (None, "") for c in rows[-1]):
            rows.pop()
        if len(rows) > MAX_ROWS:
            rows = rows[:MAX_ROWS]
            self.warn(f"{name}: only the first {MAX_ROWS:,} rows were read.")
        top = next((i for i, r in enumerate(rows[:10]) if sum(c not in (None, "") for c in r) >= min(2, max(map(len, rows)))), 0) if rows else 0
        for i in range(top):   # a title above the real header
            self.add("sheet", {**({"sheet": sheet} if sheet else {}), "cell_range": f"A{first_row + i}"}, f"{name}, row {first_row + i}",
                     " | ".join(show(c) for c in rows[i] if c not in (None, "")))
        if not rows:
            return
        width = max(map(len, rows))
        head = [show(c).strip() or f"Column {letters(i)}" for i, c in enumerate(rows[top] + [""] * (width - len(rows[top])))]
        for i, h in enumerate(head):   # two columns must not share a name
            if h.lower() in {x.lower() for x in head[:i]}:
                head[i] = f"{h} ({letters(i)})"
        body = [r + [None] * (width - len(r)) for r in rows[top + 1:]]
        self.tables.append({"name": name, "columns": head, "rows": body, "first_row": first_row + top + 1})
        block, begin, size = [], 0, 0

        def flush(end):
            a, b = first_row + top + 1 + begin, first_row + top + end
            where = f"A{a}:{letters(width - 1)}{b}"
            self.add("sheet", {**({"sheet": sheet} if sheet else {}), "cell_range": where, "row_start": a, "row_end": b}, f"{name}, rows {a}-{b}", "\n".join(block))
        for i, r in enumerate(body):
            line = f"Row {first_row + top + 1 + i}: " + "; ".join(f"{h}: {show(c)}" for h, c in zip(head, r) if c not in (None, ""))
            if block and (len(block) == 20 or size + len(line) > CHUNK):
                flush(i)
                block, begin, size = [], i, 0
            block.append(line[:CHUNK * 2])
            size += len(line)
        if block:
            flush(len(body))
        else:
            self.add("sheet", {**({"sheet": sheet} if sheet else {}), "cell_range": f"A{first_row + top}"}, f"{name}, header", "; ".join(head))


def show(value) -> str:
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        value = int(value)
    return "" if value is None else str(value)


def letters(index: int) -> str:
    text = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        text = chr(65 + rest) + text
    return text


# Containers ---------------------------------------------------------------------------------------------------------

def unsafe_name(name: str) -> bool:
    return name.startswith(("/", "\\")) or ":" in name.split("/")[0] or ".." in re.split(r"[\\/]", name) or "\x00" in name


class Zip:
    """A ZIP that is checked before anything is unpacked, and unpacked only in memory."""
    def __init__(self, data: bytes):
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
            self.infos = [i for i in self.zip.infolist() if not i.is_dir()]
        except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError) as exc:
            raise Refused("failed", "This file is damaged and could not be opened.") from exc
        if any(i.flag_bits & 1 for i in self.infos):
            raise Refused("encrypted", "This file is protected with a password. Remove the password and add it again.")
        if len(self.infos) > MAX_ENTRIES:
            raise Refused("failed", f"Refused: more than {MAX_ENTRIES} files are packed inside.")
        if any(unsafe_name(i.filename) or unsafe_name(i.orig_filename) for i in self.infos):
            raise Refused("failed", "Refused: this archive tries to write outside its own folder.")
        if (sum(i.file_size for i in self.infos) > MAX_UNPACKED or any(i.file_size > MAX_ENTRY for i in self.infos)
                or any(i.file_size > 1_000_000 and i.file_size / max(i.compress_size, 1) > MAX_RATIO for i in self.infos)):
            raise Refused("failed", "Refused: this file unpacks to a dangerous size.")
        self.names = {i.filename for i in self.infos}

    def read(self, name: str) -> bytes:
        try:
            with self.zip.open(name) as f:
                data = f.read(MAX_ENTRY + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError) as exc:
            raise Refused("failed", "This file is damaged and could not be read completely.") from exc
        if len(data) > MAX_ENTRY:
            raise Refused("failed", "Refused: this file unpacks to a dangerous size.")
        return data

    def xml(self, name: str):
        return xml(self.read(name)) if name in self.names else None


def xml(data: bytes):
    plain = data.replace(b"\x00", b"")   # also finds them in UTF-16
    if b"<!ENTITY" in plain:
        raise Refused("failed", "Refused: this XML defines its own entities, which can be used for attacks.")
    try:
        return ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError) as exc:
        raise Refused("failed", "The XML in this file is damaged.") from exc


tag = lambda e: e.tag.rpartition("}")[2] if isinstance(e.tag, str) else ""
def attr(e, name: str, default=None):
    return next((v for k, v in e.attrib.items() if k.rpartition("}")[2] == name), default)


def inside(e):
    """Everything inside, without the second copy of a text box that Office keeps for old programs."""
    for c in e:
        if tag(c) != "Fallback":
            yield c
            yield from inside(c)


def rels(z: Zip, name: str) -> dict[str, str]:
    p = PurePosixPath(name)
    root, found = z.xml(str(p.parent / "_rels" / (p.name + ".rels"))), {}
    for r in root if root is not None else ():
        target = r.get("Target", "")
        parts: list[str] = [] if target.startswith("/") else list(p.parent.parts)
        for piece in target.strip("/").split("/"):
            parts = parts[:-1] if piece == ".." else parts + [piece]
        found[r.get("Id", "")] = "/".join(parts)
    return found


# Office -------------------------------------------------------------------------------------------------------------

class Sections:
    """Collects paragraphs under their heading."""
    def __init__(self, out: Reading):
        self.out, self.section, self.block, self.first, self.number = out, "", [], 1, 0

    def flush(self):
        if self.block:
            last = self.number
            where = f"paragraphs {self.first}-{last}" if last > self.first else f"paragraph {last}"
            self.out.add("text", {"section": self.section, "paragraph_start": self.first, "paragraph_end": last},
                         f"{self.section}, {where}" if self.section else where.capitalize(), "\n".join(self.block))
        self.block, self.first = [], self.number + 1

    def paragraph(self, text: str, heading: bool = False):
        if not text.strip():
            return
        if heading or sum(map(len, self.block)) + len(text) > CHUNK:
            self.flush()
        if heading:
            self.section = " ".join(text.split())[:120]
        self.number += 1
        while len(text) > CHUNK * 2:
            self.block.append(text[:CHUNK])
            self.flush()
            self.first, text = self.number, text[CHUNK:]
        self.block.append(text)

    def table(self, rows: list[list[str]]):
        self.flush()
        n = len(self.out.tables) + 1
        before = len(self.out.parts)
        self.out.table(f"Table {n}", rows)
        for part in self.out.parts[before:]:
            part["kind"], part["loc"] = "table", {**part["loc"], "table": n, "section": self.section}
            part["label"] = f"{self.section}, {part['label'].lower()}" if self.section else part["label"]


def word(z: Zip, out: Reading) -> None:
    body, styles = z.xml("word/document.xml"), {}
    root = z.xml("word/styles.xml")
    for s in root if root is not None else ():
        name = next((attr(c, "val", "") for c in s if tag(c) == "name"), "")
        styles[attr(s, "styleId")] = name.lower()
    s = Sections(out)

    def text(p) -> str:
        got = []
        for r in inside(p):
            if tag(r) != "r":
                continue
            if any(tag(c) == "rPr" and any(tag(x) in {"vanish", "webHidden"} and attr(x, "val", "1") not in {"0", "false"} for x in c) for c in r):
                if any(tag(c) == "t" and (c.text or "").strip() for c in r):
                    out.warn("Hidden text was found and left out.", False)
                continue
            got += [(c.text or "") if tag(c) == "t" else "\t" if tag(c) == "tab" else "\n" if tag(c) in {"br", "cr"} else "" for c in r]
        return "".join(got)

    def walk(node):
        for e in node:
            if tag(e) == "p":
                style = next((styles.get(attr(x, "val"), str(attr(x, "val"))).lower() for x in e.iter() if tag(x) == "pStyle"), "")
                s.paragraph(text(e), style.startswith(("heading", "title")))
            elif tag(e) == "tbl":
                s.table([[" ".join(text(p) for p in inside(c) if tag(p) == "p").strip() for c in r if tag(c) == "tc"] for r in e if tag(r) == "tr"])
            elif tag(e) in {"sdt", "sdtContent", "body", "ins", "customXml"}:
                walk(e)
    walk(body)
    s.flush()
    if pictures := sum(n.startswith("word/media/") for n in z.names):
        out.warn(f"{pictures} pictures were not read.")
    if "word/comments.xml" in z.names:
        out.warn("Comments were not read.", False)
    edges = {}
    for name in sorted(n for n in z.names if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n)):
        if t := "\n".join(x for p in inside(z.xml(name)) if tag(p) == "p" and (x := text(p)).strip()):
            edges.setdefault(t, "Page header" if "header" in name else "Page footer")
    for t, label in edges.items():
        out.add("text", {"section": label}, label, t)
    for note in ("word/footnotes.xml", "word/endnotes.xml"):
        root = z.xml(note)
        for i, n in enumerate(root if root is not None else ()):
            if (t := text(n)).strip():
                out.add("text", {"section": "Notes", "note": i}, f"Note {i}", t)


_DATE_IDS = {*range(14, 23), *range(45, 48)}


def excel(z: Zip, out: Reading) -> None:
    book, links = z.xml("xl/workbook.xml"), rels(z, "xl/workbook.xml")
    shared, dates = [], set()
    root = z.xml("xl/sharedStrings.xml")
    for si in root if root is not None else ():
        shared.append("".join(t.text or "" for r in si for t in ([r] if tag(r) == "t" else [x for x in r if tag(x) == "t"] if tag(r) == "r" else [])))
    style = z.xml("xl/styles.xml")
    if style is not None:
        custom = {f.get("numFmtId"): re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", f.get("formatCode", "")) for f in style.iter() if tag(f) == "numFmt"}
        for x in style:
            if tag(x) == "cellXfs":
                for i, xf in enumerate(x):
                    f = xf.get("numFmtId", "0")
                    if int(f) in _DATE_IDS or re.search(r"[ydhs]", custom.get(f, ""), re.IGNORECASE):
                        dates.add(i)
    old_mac = any(attr(e, "date1904") in {"1", "true"} for e in book.iter() if tag(e) == "workbookPr")
    epoch = datetime(1904, 1, 1) if old_mac else datetime(1899, 12, 30)
    empty_formulas = 0

    def value(c):
        nonlocal empty_formulas
        kind, v = c.get("t", "n"), next((x.text for x in c if tag(x) == "v"), None)
        if kind == "inlineStr":
            return "".join(t.text or "" for t in c.iter() if tag(t) == "t")
        if v is None:
            empty_formulas += any(tag(x) == "f" for x in c)
            return None
        if kind == "s":
            return shared[int(v)] if v.isdecimal() and int(v) < len(shared) else None
        if kind == "b":
            return "TRUE" if v == "1" else "FALSE"
        if kind in {"str", "e", "d"}:
            return v
        try:
            number = float(v)
        except ValueError:
            return v
        if int(c.get("s", 0)) in dates and 0 < number < 2_958_466:
            moment = epoch + timedelta(days=number)
            return moment.strftime("%Y-%m-%d" if number.is_integer() else "%Y-%m-%d %H:%M")
        return int(number) if number.is_integer() and abs(number) < 1e15 else number
    for s in (e for e in book.iter() if tag(e) == "sheet"):
        name, sheet = s.get("name", "Sheet"), z.xml(links.get(attr(s, "id", ""), ""))
        if sheet is None:
            out.warn(f"The sheet {name} has no cells that can be read.")
            continue
        if s.get("state") in {"hidden", "veryHidden"}:
            out.warn(f"The sheet {name} is hidden in Excel, but it was read.", False)
        grid: dict[int, dict[int, object]] = {}
        for r in (e for e in sheet.iter() if tag(e) == "row"):
            row = int(r.get("r") or max(grid, default=0) + 1)
            if len(grid) > MAX_ROWS or row > 2_000_000:
                break
            cells = grid.setdefault(row, {})
            for c in r:
                m = re.match(r"([A-Z]{1,3})\d+$", c.get("r") or "")
                column = sum((ord(ch) - 64) * 26 ** i for i, ch in enumerate(reversed(m[1]))) - 1 if m else max(cells, default=-1) + 1
                if column < MAX_COLUMNS:
                    cells[column] = value(c)
                else:
                    out.warn(f"{name}: only the first {MAX_COLUMNS} columns were read.")
        grid = {r: c for r, c in grid.items() if any(v not in (None, "") for v in c.values())}
        if merged := sum(tag(e) == "mergeCell" for e in sheet.iter()):
            out.warn(f"{name}: {merged} merged cell areas. Only their first cell has a value.", False)
        if grid:
            low, high = min(grid), max(grid)
            if high - low > MAX_ROWS:
                high = low + MAX_ROWS
                out.warn(f"{name}: only the first {MAX_ROWS:,} rows were read.")
            width = max(max(c) for c in grid.values() if c) + 1
            out.table(name, [[grid.get(r, {}).get(i) for i in range(width)] for r in range(low, high + 1)], low, name)
    if empty_formulas:
        out.warn(f"{empty_formulas} formulas have no saved result. Open the file in Excel, save it, and add it again.")


def slides(z: Zip, out: Reading) -> None:
    show_, links = z.xml("ppt/presentation.xml"), rels(z, "ppt/presentation.xml")
    paragraphs = lambda root: "\n".join(t for p in inside(root) if tag(p) == "p" for t in ["".join(x.text or "" for x in inside(p) if tag(x) == "t")] if t.strip())
    n = 0
    for n, s in enumerate((e for e in show_.iter() if tag(e) == "sldId"), 1):
        name = links.get(next((v for k, v in s.attrib.items() if k.endswith("}id")), ""), "")
        root = z.xml(name)
        if root is None:
            out.warn(f"Slide {n} could not be read.")
            continue
        text = paragraphs(root)
        note = next((v for v in rels(z, name).values() if "notesSlide" in v), "")
        notes = z.xml(note)
        out.add("slide", {"slide": n}, f"Slide {n}", text)
        if notes is not None and paragraphs(notes).strip(" \n0123456789"):
            out.add("slide", {"slide": n, "notes": True}, f"Slide {n}, notes", paragraphs(notes))
        if not text.strip():
            out.warn(f"Slide {n} has no text. It may be a picture.")
    out.meta["slides"] = n
    if pictures := sum(n.startswith("ppt/media/") for n in z.names):
        out.warn(f"{pictures} pictures were not read.")


def open_document(z: Zip, out: Reading) -> None:
    if b"encryption-data" in (z.read("META-INF/manifest.xml") if "META-INF/manifest.xml" in z.names else b""):
        raise Refused("encrypted", "This file is protected with a password. Remove the password and add it again.")
    root = z.xml("content.xml")
    if root is None:
        raise Refused("failed", "This file is damaged and could not be opened.")

    def text(e) -> str:
        return (e.text or "") + "".join((" " * int(attr(c, "c", 1)) if tag(c) == "s" else "" if tag(c) == "annotation" else text(c)) + (c.tail or "") for c in e)

    def rows(t):
        grid = []
        for r in (x for x in t.iter() if tag(x) == "table-row"):
            cells = []
            for c in r:
                if tag(c) not in {"table-cell", "covered-table-cell"}:
                    continue
                v = "\n".join(text(p) for p in c if tag(p) == "p") or None
                if attr(c, "value-type") in {"float", "percentage", "currency"}:
                    v = float(attr(c, "value", 0))
                    v = int(v) if v.is_integer() else v
                elif attr(c, "value-type") == "date":
                    v = attr(c, "date-value")
                cells += [v] * min(int(attr(c, "number-columns-repeated", 1)), MAX_COLUMNS - len(cells) if v is not None else 1)
            grid += [cells] * (min(int(attr(r, "number-rows-repeated", 1)), 1000) if any(c is not None for c in cells) else 1)
        return grid
    if out.format == "ods":
        for t in (e for e in root.iter() if tag(e) == "table"):
            out.table(attr(t, "name", "Sheet"), rows(t), 1, attr(t, "name", "Sheet"))
    elif out.format == "odp":
        for n, page in enumerate((e for e in root.iter() if tag(e) == "page"), 1):
            out.add("slide", {"slide": n}, f"Slide {n}", "\n".join(text(p) for p in page.iter() if tag(p) in {"p", "h"}))
    else:
        s = Sections(out)

        def walk(node):
            for e in node:
                if tag(e) in {"p", "h"}:
                    s.paragraph(text(e), tag(e) == "h")
                elif tag(e) == "table":
                    s.table(rows(e))
                else:
                    walk(e)
        walk(root)
        s.flush()
    if any(n.startswith("Pictures/") for n in z.names):
        out.warn("Pictures were not read.")


def _has_picture(page) -> bool:
    try:
        found = page["/Resources"]["/XObject"]
        return any(found[name].get("/Subtype") == "/Image" for name in found)
    except Exception:   # no resources, or damaged ones
        return False


def pdf(data: bytes, out: Reading) -> None:
    try:
        import pypdf
    except ImportError as exc:
        raise Refused("unsupported", "PDF files need one free package. Run: py -3 -m pip install pypdf") from exc
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Refused("encrypted", "This PDF is protected with a password. Remove the password and add it again.")
        pages, empty, pictures = len(reader.pages), [], 0
        for n in range(1, min(pages, 2000) + 1):
            try:
                text = reader.pages[n - 1].extract_text() or ""
            except Exception:   # pypdf raises many types for one damaged page
                text = ""
            if len(text.strip()) < 10:
                empty.append(n)
                continue
            pictures += _has_picture(reader.pages[n - 1])
            block: list[str] = []
            for line in text.splitlines() + [None]:
                if line is None or sum(map(len, block)) + len(line) > CHUNK:
                    out.add("text", {"page": n}, f"Page {n}", "\n".join(block))
                    block = []
                if line is not None:
                    block.append(line)
    except Refused:
        raise
    except Exception as exc:
        if type(exc).__name__ == "DependencyError":   # AES needs one more package, which is not worth it for every user
            raise Refused("encrypted", "This PDF is protected in a way this app cannot open. Save a copy without protection, for example with Print and Save as PDF, and add that.") from exc
        raise Refused("failed", "This PDF is damaged and could not be opened.") from exc
    out.meta["pages"] = pages
    if pages > 2000:
        out.warn("Only the first 2,000 pages were read.")
    if pictures:
        out.warn(f"{pictures} pages may also have pictures. Pictures were not read.", False)
    if empty:
        out.warn(f"No text on {len(empty)} of {pages} pages ({', '.join(map(str, empty[:10]))}). They may be scans or pictures.")


# Text ---------------------------------------------------------------------------------------------------------------

def decode(data: bytes, out: Reading | None = None) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if out:
            out.warn("The letters are not saved as UTF-8. Some of them may be wrong.")
        return data.decode("cp1252", "replace")


def rows_of(text: str, format: str, out: Reading) -> list[list]:
    if format == "tsv":
        mark = "\t"
    else:
        try:
            mark = csv.Sniffer().sniff(text[:20_000], ",;\t|").delimiter
        except csv.Error:
            mark = ","
    csv.field_size_limit(1_000_000)
    rows = []
    try:
        for r in csv.reader(io.StringIO(text), delimiter=mark):
            rows.append(r)
            if len(rows) > MAX_ROWS + 1:
                break
    except csv.Error as exc:
        out.warn(f"Reading stopped at row {len(rows) + 1}, because it is damaged.")
    if len({len(r) for r in rows if r}) > 1:
        out.warn("Some rows have more or fewer columns than others.", False)
    return rows


def number(value):
    """12, 3.5, 1,200 and $5 as numbers. Codes such as 007 stay text."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if re.fullmatch(r"[-+]?[$€£₹]?\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?", text) and not re.match(r"[-+]?0\d", text):
        number_ = float(re.sub(r"[$€£₹,\s]", "", text))
        return int(number_) if number_.is_integer() and "." not in text and abs(number_) < 1e15 else number_
    return value


_SYMBOL = re.compile(r"^\s{0,4}(?:export\s+|default\s+|public\s+|private\s+|protected\s+|static\s+|async\s+|abstract\s+|final\s+|pub\s+)*"
                     r"(?:(?:function|class|interface|struct|enum|trait|impl|def|fn|func|type|namespace|module)\s+(\w+)"
                     r"|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\(|function)|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE|INDEX)\s+([\w.\"]+))",
                     re.MULTILINE | re.IGNORECASE)


def symbols(text: str, extension: str) -> dict[int, str]:
    """{line: name} of functions and classes. The code is only read."""
    if extension == "py":
        try:
            return {min([n.lineno, *(d.lineno for d in n.decorator_list)]): n.name for n in ast.walk(ast.parse(text))
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.col_offset <= 4}
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            pass
    return {text.count("\n", 0, m.start(m.lastindex)) + 1: m[m.lastindex] for m in _SYMBOL.finditer(text)}


def plain(data: bytes, extension: str, out: Reading) -> None:
    text = decode(data, out)
    f = out.format
    if f in {"csv", "tsv"}:
        rows = rows_of(text, f, out)
        out.table("Table", [[number(c) if i else c for c in r] for i, r in enumerate(rows)])
    elif f == "json":
        try:
            value = json.loads(text)
            if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
                keys = list(dict.fromkeys(k for v in value[:MAX_ROWS] for k in v))[:MAX_COLUMNS]
                out.tables.append({"name": "List", "columns": keys, "first_row": 1, "rows": [
                    [c if isinstance(c := v.get(k), (int, float, str)) and not isinstance(c, bool) or c is None else json.dumps(c, ensure_ascii=False) for k in keys] for v in value[:MAX_ROWS]]})
            if text.count("\n") < 2 and len(text) > 200:
                text = json.dumps(value, indent=1, ensure_ascii=False)
                out.warn("Line numbers refer to the file after adding line breaks.", False)
        except (ValueError, RecursionError):
            out.warn("This is not valid JSON, so it was read as plain text.")
        out.lines(text, "code")
    elif f == "ipynb":
        try:
            cells = json.loads(text)["cells"]
            for n, c in enumerate(cells, 1):
                source = c["source"] if isinstance(c["source"], str) else "".join(c["source"])
                for i in range(0, max(len(source), 1), CHUNK * 2):
                    out.add("code" if c.get("cell_type") == "code" else "text", {"cell": n}, f"Cell {n}", source[i:i + CHUNK * 2])
                for o in c.get("outputs", []):
                    t = o.get("text") or (o.get("data") or {}).get("text/plain") or ""
                    out.add("text", {"cell": n, "output": True}, f"Cell {n}, result", (t if isinstance(t, str) else "".join(t))[:CHUNK * 2])
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise Refused("failed", "This notebook is damaged and could not be opened.") from exc
    elif f == "html":
        out.lines("\n".join(line.strip() for line in html_text(text).splitlines() if line.strip()), what="Text lines")
    elif f == "xml":
        xml(data)
        out.lines(text, "code")
    elif f == "rtf":
        out.warn("Only the plain text was read.")
        text = re.sub(r"\{\\(?:fonttbl|colortbl|stylesheet|info|pict|\*)(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}", "", text)
        text = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m[1]) % 65536), text)
        text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m[1]).decode("cp1252", "replace"), text)
        text = re.sub(r"\\(?:par|line)\b ?", "\n", text)
        out.lines(re.sub(r"\\[a-zA-Z]+-?\d* ?|[{}]|\\[~_*]", "", text).strip(), what="Text lines")
    elif f == "code":
        found = symbols(text, extension)
        out.meta["symbols"] = [{"line": n, "name": s} for n, s in sorted(found.items())][:300]
        out.lines(text, "code", found)
    else:
        heads = {n: line.lstrip("#").strip()[:120] for n, line in enumerate(text.splitlines(), 1) if re.match(r"#{1,6} \S", line)} if f == "md" else {}
        out.lines(text, "text", heads)


# Which format ---------------------------------------------------------------------------------------------------------

def sniff(data: bytes, name: str) -> str:
    """The format of the content. The name only helps to tell kinds of text apart."""
    extension = name.rpartition(".")[2].lower() if "." in name else ""
    head = data[:16]
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        if "EncryptedPackage".encode("utf-16-le") in data:
            raise Refused("encrypted", "This Office file is protected with a password. Remove the password and add it again.")
        return "oldoffice"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        z = Zip(data)
        for part, format in (("word/document.xml", "docx"), ("xl/workbook.xml", "xlsx"), ("ppt/presentation.xml", "pptx")):
            if part in z.names:
                return format
        if "mimetype" in z.names:
            kind = z.read("mimetype")[:100].decode("ascii", "replace")
            return next((f for word_, f in (("opendocument.text", "odt"), ("spreadsheet", "ods"), ("presentation", "odp")) if word_ in kind), "zip")
        return "zip"
    if head.startswith(b"\x1f\x8b") or data[257:262] == b"ustar":
        return "tar"
    if head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff") or (head[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return "image"
    if head.startswith((b"GIF8", b"BM", b"II*\x00", b"MM\x00*")) and b"\x00" in data[:200]:
        return "otherimage"
    if head.startswith(b"PAR1"):
        return "parquet"
    if head[4:8] == b"ftyp" or head.startswith((b"ID3", b"OggS", b"fLaC", b"\x1aE\xdf\xa3", b"RIFF", b"\xff\xfb")):
        return "media"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if head[:2] not in (b"\xff\xfe", b"\xfe\xff") and b"\x00" in data[:8000]:
        return "unknown"
    known = {"htm": "html", "markdown": "md", "text": "txt"}.get(extension, extension)
    if known in {"html", "md", "txt", "log", "csv", "tsv", "json", "xml", "ipynb"}:
        return known
    if extension in CODE:
        return "code"
    start = data[:500].lstrip().lower()
    return "html" if start.startswith((b"<!doctype html", b"<html")) else "xml" if start.startswith(b"<?xml") else "txt"


def archive(data: bytes, format: str, name: str, out: Reading) -> None:
    entries: list[tuple[str, int, object]] = []
    if format == "zip":
        z = Zip(data)
        entries = [(i.filename, i.file_size, lambda i=i: z.read(i.filename)) for i in z.infos]
    else:
        if data[:2] == b"\x1f\x8b":
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
                    unpacked = g.read(MAX_UNPACKED + 1)
            except (OSError, EOFError, zlib.error) as exc:
                raise Refused("failed", "This archive is damaged and could not be opened.") from exc
            if len(unpacked) > MAX_UNPACKED or (len(unpacked) > 1_000_000 and len(unpacked) / len(data) > MAX_RATIO):
                raise Refused("failed", "Refused: this file unpacks to a dangerous size.")
            if unpacked[257:262] != b"ustar":
                entries = [(PurePosixPath(name).name.removesuffix(".gz") or "file", len(unpacked), lambda: unpacked)]
            data = unpacked
        if not entries:
            try:
                t = tarfile.open(fileobj=io.BytesIO(data), mode="r:")
                for m in t:
                    if len(entries) >= MAX_ENTRIES:
                        raise Refused("failed", f"Refused: more than {MAX_ENTRIES} files are packed inside.")
                    if unsafe_name(m.name) or ((m.issym() or m.islnk()) and unsafe_name(m.linkname)):
                        raise Refused("failed", "Refused: this archive tries to write outside its own folder.")
                    if m.isfile():
                        entries.append((m.name, m.size, lambda m=m: t.extractfile(m).read(MAX_ENTRY)))
                    elif not m.isdir():
                        out.warn("Links inside the archive were skipped.", False)
            except (tarfile.TarError, EOFError, OSError) as exc:
                raise Refused("failed", "This archive is damaged and could not be opened.") from exc
    out.meta["entries"] = len(entries)
    out.lines("Files in this archive:\n" + "\n".join(f"{n} ({s:,} bytes)" for n, s, _ in entries), what="List lines")
    skipped = 0
    for inner, size, get in entries:
        if size > 5_000_000 or out.size > MAX_TEXT * .9:
            skipped += 1
            continue
        try:
            got = read(get(), inner, inside=True)
        except Refused:
            skipped += 1
            continue
        for p in got.parts:
            out.add(p["kind"], {"file": inner, **p["loc"]}, f"{inner}, {p['label'][:1].lower()}{p['label'][1:]}", p["text"])
        out.tables += [{**t, "name": f"{inner}: {t['name']}"} for t in got.tables]
        out.meta.setdefault("symbols", []).extend({"line": s["line"], "name": f"{inner}: {s['name']}"} for s in got.meta.get("symbols", []))
        for w in got.warnings:
            out.warn(f"{inner}: {w}", False)
    if skipped:
        out.warn(f"{skipped} of {len(entries)} files inside were not read, because of their type or size.")


def read(data: bytes, name: str, inside: bool = False) -> Reading:
    if not data:
        raise Refused("failed", "This file is empty.")
    format = sniff(data, name)
    extension = name.rpartition(".")[2].lower() if "." in name else ""
    out = Reading(format)
    if REGISTRY[format][1] == "unsupported":
        raise Refused("unsupported", f"{REGISTRY[format][0]} files cannot be read. {REGISTRY[format][2]}".strip())
    if format in {"zip", "tar"}:
        if inside:
            raise Refused("unsupported", "Archives inside archives are not opened.")
        archive(data, format, name, out)
    elif format == "image":
        if inside:
            raise Refused("unsupported", "Pictures inside archives are not read.")
        out.warn("The text in this picture has not been read yet.")
    elif format == "pdf":
        pdf(data, out)
    elif format in {"docx", "xlsx", "pptx", "odt", "ods", "odp"}:
        {"docx": word, "xlsx": excel, "pptx": slides}.get(format, open_document)(Zip(data), out)
    else:
        plain(data, extension, out)
    binary = {"pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp", "zip", "ipynb"}
    same = {"dotx": "docx", "docm": "docx", "xltx": "xlsx", "xlsm": "xlsx", "potx": "pptx", "pptm": "pptx", "ppsx": "pptx"}.get(extension) == format
    if extension != format and (extension in binary or format in binary) and extension and not same:
        out.warn(f"The name ends in .{extension}, but the content is {REGISTRY[format][0]}.", False)
    if not out.parts and format != "image":
        raise Refused("failed", " ".join(["No text was found in this file.", *out.warnings]))
    if any(ORDERS.search(p["text"]) for p in out.parts):
        out.warn("Some text in this file looks like orders for an AI. The agents treat it only as text.", False)
    return out


def result(data: bytes, name: str) -> dict:
    try:
        out = read(data, name)
    except Refused as exc:
        return {"status": exc.status, "format": "", "warnings": [str(exc)], "parts": [], "tables": [], "meta": {}}
    except (RecursionError, MemoryError, KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        return {"status": "failed", "format": "", "warnings": [f"This file is damaged and could not be read ({type(exc).__name__})."], "parts": [], "tables": [], "meta": {}}
    partial = out.partial or REGISTRY[out.format][1] == "partial"
    return {"status": "partial" if partial else "supported", "format": out.format, "warnings": out.warnings, "parts": out.parts,
            "tables": out.tables, "meta": out.meta}


def read_safely(path: Path, name: str, seconds: int = SECONDS) -> dict:
    """result() in another process, which is stopped when it takes too long."""
    failed = {"status": "failed", "format": "", "parts": [], "tables": [], "meta": {}}
    try:
        done = subprocess.run([sys.executable, "-m", "intelliresearch.formats", str(path.resolve()), name], capture_output=True, timeout=seconds,
                              cwd=Path(__file__).parents[1], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(done.stdout.decode("utf-8"))
    except subprocess.TimeoutExpired:
        return failed | {"warnings": [f"Reading took longer than {seconds} seconds and was stopped."]}
    except (OSError, ValueError):
        return failed | {"warnings": ["This file could not be read. It may be damaged or too large."]}


if __name__ == "__main__":
    sys.stdout.buffer.write(json.dumps(result(Path(sys.argv[1]).read_bytes(), sys.argv[2]), ensure_ascii=False, default=str).encode("utf-8", "replace"))
