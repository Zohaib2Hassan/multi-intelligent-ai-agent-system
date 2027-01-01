"""Download files. Each one is read back and compared before it is offered."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
import time
import zipfile
from html import escape

from . import formats, tables
from .files import MODES, Files
from .verify import tokens

TYPES = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv", "md": "text/markdown", "txt": "text/plain",
         "html": "text/html", "json": "application/json"}
NOTE = "Made by an AI from your files. Every sentence was checked against its quotes, but the files and the AI can be wrong."
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/package/2006"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _x(text) -> str:
    """Safe for XML: no control characters, no markup."""
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]", "", str(text)))


def harmless(cell):
    """Excel runs text that starts with these signs as a formula, so it gets a ' in front."""
    return "'" + cell if isinstance(cell, str) and re.match(r"\s*[=+\-@\t\r]", cell) and formats.number(cell) == cell else cell


def lines(answer: dict) -> list[tuple[str, str]]:
    """The answer as (style, text): title, heading, text, source."""
    out = [("title", answer["question"]), ("small", MODES[answer["mode"]][0])]
    names, heading = {f["id"]: f["name"] for f in answer["files"]}, ""
    if not answer["items"]:
        out.append(("text", "The files do not answer this."))
    for item in answer["items"]:
        if item["heading"] and item["heading"] != heading:
            out.append(("heading", heading := item["heading"]))
        cites = " " + "".join(f"[{n}]" for n in item["cites"])
        start = f"{names[item['file']]}: " if item.get("file") in names else ""
        if item["type"] == "calculation" and "groups" in item:
            out.append(("text", f"{item['label']}{cites}"))
            out += [("text", f"{name}: {value}") for name, value in item["groups"]] + [("text", f"{name}: no numbers") for name in item["without"]]
        elif item["type"] == "text":
            out.append(("text", start + item["text"] + (" (inferred)" if item["kind"] == "inferred" else "") + cites))
        else:
            how = f" ({item['expression']})" if item["type"] == "maths" else f" ({item['rows']} rows)"
            out.append(("text", f"{item['label']}: {item['value']}{how}{cites}"))
    out.append(("heading", "Sources"))
    out += [("text", f"[{c['number']}] {c['name']}, {c['label']}: \"{c['quote']}\"") for c in answer["citations"]]
    if answer["warnings"]:
        out.append(("heading", "Warnings"))
        out += [("text", w) for w in answer["warnings"]]
    return out + [("small", NOTE)]


def grid(answer: dict) -> list[list]:
    sources = {c["number"]: c for c in answer["citations"]}
    names = {f["id"]: f["name"] for f in answer["files"]}
    if columns := answer.get("columns"):   # one row for each file, one column for each question
        cell = lambda f, q: "\n".join(f"{i['text']} ({'; '.join(sources[n]['label'] for n in i['cites'])})" for i in answer["items"] if (i["file"], i["heading"]) == (f, q))
        return [["File"] + columns] + [[name] + [cell(f, q) or "Not found in this file" for q in columns] for f, name in names.items()]
    rows: list[list] = [["Heading", "File", "Statement", "Value", "Type", "Sources"]]
    for i in answer["items"]:
        where = "; ".join(f"{sources[n]['name']}, {sources[n]['label']}" for n in i["cites"])
        kind = i.get("kind") or i["type"]
        if "groups" in i:
            rows += [["", name, i["label"], value, kind, where] for name, value in i["groups"] + [(name, "no numbers") for name in i["without"]]]
        else:
            rows.append([i["heading"], names.get(i["file"], ""), i["text"], i.get("value"), kind, where])
    return rows


def _zip(parts: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, _HEAD + text)
    return data.getvalue()


def _package(main: str, kind: str, more: str = "") -> dict[str, str]:
    return {"[Content_Types].xml": f'<Types xmlns="{_P}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/{main}" ContentType="{kind}"/>{more}</Types>',
            "_rels/.rels": f'<Relationships xmlns="{_P}/relationships"><Relationship Id="rId1" Type="{_R}/officeDocument" Target="{main}"/></Relationships>'}


def docx(parts: list[tuple[str, str]]) -> bytes:
    style = {"title": "Title", "heading": "Heading1", "text": "Normal", "small": "Small"}
    body = "".join(f'<w:p><w:pPr><w:pStyle w:val="{style[s]}"/></w:pPr><w:r><w:t xml:space="preserve">{_x(t)}</w:t></w:r></w:p>' for s, t in parts)
    look = "".join(f'<w:style w:type="paragraph" {"w:default=\"1\" " if i == "Normal" else ""}w:styleId="{i}"><w:name w:val="{n}"/><w:pPr><w:spacing w:before="{b}" w:after="120"/></w:pPr>'
                   f'<w:rPr>{"<w:b/>" if bold else ""}<w:sz w:val="{size}"/></w:rPr></w:style>' for i, n, b, bold, size in
                   (("Normal", "Normal", 0, 0, 22), ("Title", "Title", 0, 1, 36), ("Heading1", "heading 1", 240, 1, 28), ("Small", "Small", 0, 0, 18)))
    word = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    files = _package("word/document.xml", f"{word}.document.main+xml", f'<Override PartName="/word/styles.xml" ContentType="{word}.styles+xml"/>')
    return _zip(files | {"word/document.xml": f'<w:document xmlns:w="{_W}"><w:body>{body}<w:sectPr/></w:body></w:document>', "word/styles.xml": f'<w:styles xmlns:w="{_W}">{look}</w:styles>',
                         "word/_rels/document.xml.rels": f'<Relationships xmlns="{_P}/relationships"><Relationship Id="rId1" Type="{_R}/styles" Target="styles.xml"/></Relationships>'})


def xlsx(rows: list[list], name: str = "Answer") -> bytes:
    def cell(row, i, v):
        at = f"{formats.letters(i)}{row}"
        if tables.is_number(v):
            return f'<c r="{at}"><v>{v}</v></c>'
        return f'<c r="{at}" t="inlineStr"><is><t xml:space="preserve">{_x(v)}</t></is></c>' if v not in (None, "") else ""   # text cells are never formulas
    data = "".join(f'<row r="{n}">{"".join(cell(n, i, v) for i, v in enumerate(r))}</row>' for n, r in enumerate(rows, 1))
    sheet = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    files = _package("xl/workbook.xml", f"{sheet}.sheet.main+xml", f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{sheet}.worksheet+xml"/>')
    title = re.sub(r"[\[\]:*?/\\]", " ", name)[:31].strip("' ") or "Sheet"
    return _zip(files | {"xl/workbook.xml": f'<workbook xmlns="{_S}" xmlns:r="{_R}"><sheets><sheet name="{_x(title)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
                         "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{_P}/relationships"><Relationship Id="rId1" Type="{_R}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
                         "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{_S}"><sheetData>{data}</sheetData></worksheet>'})


def _csv(rows: list[list]) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows([["" if c is None else harmless(c) for c in r] for r in rows])
    return out.getvalue().encode("utf-8-sig", "replace")


def build(answer: dict, format: str) -> bytes:
    parts = lines(answer)
    if format == "docx":
        return docx(parts)
    if format == "xlsx":
        return xlsx(grid(answer))
    if format == "csv":
        return _csv(grid(answer))
    if format == "json":
        return json.dumps({k: answer[k] for k in ("question", "mode", "state", "items", "citations", "warnings", "files")} | {"note": NOTE}, ensure_ascii=False, indent=1).encode("utf-8", "replace")
    if format == "html":
        body = "".join(f"<{t}>{_x(text)}</{t}>" for s, text in parts for t in [{"title": "h1", "heading": "h2", "text": "p", "small": "small"}[s]])
        return (f'<!doctype html><html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Answer</title>'
                f"<style>body{{font:17px/1.6 system-ui;max-width:46rem;margin:3rem auto;padding:0 1rem}}</style><body>{body}</body></html>").encode("utf-8", "replace")
    md = lambda text: re.sub(r"([\\`*_{}\[\]<>#|])", r"\\\1", text)
    mark = {"title": "# ", "heading": "## "} if format == "md" else {}
    return "\n\n".join(mark.get(s, "") + (md(t) if format == "md" else t) for s, t in parts).encode("utf-8", "replace")


def problem(data: bytes, format: str, wanted: list[str]) -> str:
    """Open the finished file again and look for every sentence. Returns what is wrong, or nothing."""
    if not data:
        return "it is empty"
    got = formats.result(data, f"check.{format}")
    if got["status"] == "failed" or got["format"] != format:
        return "it cannot be opened"
    text = "\n".join(p["text"] for p in got["parts"]) if format != "json" else json.dumps(json.loads(data), ensure_ascii=False)
    if format == "md":
        text = re.sub(r"\\(.)", r"\1", text)
    have = " ".join(tokens(text))
    return "" if all(" ".join(tokens(w)) in have for w in wanted) else "a part is missing"


def _save(files: Files, answer: str, file: str, name: str, format: str, data: bytes, wanted: list[str]) -> dict:
    if wrong := problem(data, format, wanted):
        raise ValueError(f"The download was not made, because {wrong}.")
    out = secrets.token_hex(8)
    path = files.folder / "outputs" / out
    try:
        path.write_bytes(data)
        hash_ = hashlib.sha256(path.read_bytes()).hexdigest()
        if hash_ != hashlib.sha256(data).hexdigest():
            raise ValueError("The download could not be saved correctly.")
        files.run("insert into outputs values(?,?,?,?,?,?,?)", out, answer, file, name, len(data), hash_, time.time())
    except BaseException:
        path.unlink(missing_ok=True)   # no half files
        raise
    files.log(out, "output", format)
    return {"id": out, "name": name, "size": len(data), "url": f"/api/exports/{out}"}


def export_answer(files: Files, answer: str, format) -> dict:
    if not isinstance(format, str) or format not in TYPES:
        raise ValueError("Choose one of the listed formats.")
    saved = files.saved(answer)
    if files.invalid(saved):
        raise ValueError("A file has changed since this answer was made. Please ask again.")
    stem = re.sub(r"[^\w-]+", "-", saved["question"], flags=re.UNICODE).strip("-")[:50] or "answer"
    return _save(files, saved["id"], "", f"{stem}.{format}", format, build(saved, format), [i["text"] for i in saved["items"]])


def export_table(files: Files, file: str, number, format) -> dict:
    """A cleaned copy of one table. The original stays as it is."""
    if format not in ("csv", "xlsx") or type(number) is not int:
        raise ValueError("Choose csv or xlsx.")
    f = files.get(file)
    found = files.rows("select data from tables where file=? and n=?", file, number)
    if not found:
        raise ValueError("That table was not found.")
    table = json.loads(found[0]["data"])
    kept, text = tables.cleaned(table)
    rows = [table["columns"]] + kept
    data = _csv(rows) if format == "csv" else xlsx(rows, table["name"])
    back = formats.result(data, f"check.{format}")
    if not back["tables"] and kept or back["tables"] and len(back["tables"][0]["rows"]) != len(kept):
        raise ValueError("The download was not made, because rows are missing.")
    stem = f["name"].rpartition(".")[0] or f["name"]
    return _save(files, "", file, f"{stem}-cleaned.{format}", format, data, []) | {"text": text}


def fetch(files: Files, out: str) -> tuple[bytes, str, str]:
    """(data, name, type) of a download that is still exactly as it was checked."""
    found = files.rows("select * from outputs where id=?", out)
    path = files.folder / "outputs" / out
    if not found or not path.is_file() or hashlib.sha256(data := path.read_bytes()).hexdigest() != found[0]["hash"]:
        raise ValueError("That download was not found.")
    return data, found[0]["name"], TYPES[found[0]["name"].rpartition(".")[2]]
