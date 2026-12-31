"""Render a research result as one self-contained HTML file."""
from __future__ import annotations

from html import escape

from .roles import ROLES
from .swarm import Result

CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#18204a;--mut:#565e84;--line:#c6cce0;--ok:#2b3fc4;--mark:#fff3b0;--bad:#b8222f;--sans:"Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;--head:Bahnschrift,"DIN Alternate","Segoe UI",system-ui,sans-serif}
@media(prefers-color-scheme:dark){:root{--bg:#1d2347;--fg:#e9ebf8;--mut:#a9b0d4;--line:#3a4270;--ok:#a9b6ff;--mark:#4a4526;--bad:#ff929a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.6 var(--sans)}
main{max-width:760px;margin:auto;padding:44px 20px}h1,h2{font-family:var(--head);font-weight:600;line-height:1.2}
h1{font-size:32px;margin:0 0 12px}h2{font-size:23px;margin:40px 0 8px}.mut,.src{color:var(--mut);font-size:14px}
.note{border:1px solid var(--line);border-radius:4px;padding:10px 14px;font-size:14px}
a{color:var(--ok)}.cite{font-size:13px;margin-left:3px}
.item{border-top:1px solid var(--line);padding:16px 0;overflow-wrap:anywhere}.item:target{outline:2px solid var(--ok);outline-offset:4px}
blockquote{margin:8px 0;padding:8px 12px;background:var(--mark);font:18px/1.5 Cambria,Charter,"Iowan Old Style",serif}
.why{color:var(--bad);font-size:14px}
"""


def _source(name: str, links: dict[str, str]) -> str:
    url = links.get(name, "")
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(name)}</a>' if url.startswith(("https://", "http://")) else escape(name)


def _entry(entry, why: str = "", second: str = "", links: dict[str, str] = {}) -> str:
    note = f'<div class="why">{escape(why)}</div>' if why else ""
    if second:
        note += f'<div class="src">Passed on a second try: <a href="#{escape(second)}">{escape(second)}</a></div>'
    if entry.repairs:
        note += f'<div class="src">Second try for <a href="#{escape(entry.repairs)}">{escape(entry.repairs)}</a></div>'
    return (f'<div class="item" id="{escape(entry.id)}"><strong>{escape(entry.id)}</strong> {escape(entry.content)}'
            f'<blockquote>{escape(entry.evidence) or "(no quote)"}</blockquote>'
            f'<div class="src">{_source(entry.document or "", links)}</div>{note}</div>')


def render(result: Result, notice: str = "", links: dict[str, str] | None = None) -> str:
    links = links or {}
    board = result.board
    admitted, rejected = board.admitted(), board.rejected()
    second = {e.repairs: e.id for e in admitted if e.repairs}
    out = [f'<!doctype html><html lang="en"><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>{escape(board.question)}</title><style>{CSS}</style><main>'
           f'<h1>{escape(board.question)}</h1>'
           f'<p class="mut">{len(admitted)} claims passed checking, {len(rejected)} were rejected'
           f'{f" ({len(second)} of them passed on a second try)" if second else ""}, '
           f'{len(result.dropped)} drafted sentences were removed. {len(board.documents)} source{"" if len(board.documents) == 1 else "s"}.'
           f'{" Written for: " + ROLES[result.role]["label"] + "." if result.role else ""}</p>']
    if notice:
        out.append(f'<p class="note">{escape(notice)}</p>')
    if not result.sections:
        out.append(f"<p>No answer: {len(admitted)} claims passed checking, but no drafted sentence did.</p>" if admitted
                   else "<p>No answer: no claim passed checking. See the reasons under Rejected.</p>" if rejected
                   else "<p>No answer: the sources gave no relevant claims.</p>")
    for section in result.sections:
        out.append(f"<h2>{escape(section['heading'])}</h2><p>")
        for s in section["sentences"]:
            cites = "".join(f'<a class="cite" href="#{escape(c)}">[{escape(c)}]</a>' for c in s["cites"])
            out.append(f"{escape(s['text'])}{cites} ")
        out.append("</p>")
    disputed = [e for e in admitted if e.contradicts]
    if disputed:
        out.append("<h2>Sources disagree</h2>")
        for e in disputed:
            for other in (o for o in admitted if o.id in e.contradicts and e.id < o.id):
                out.append(f'<div class="item">{escape(e.content)} <span class="src">({escape(e.document)})</span><br>'
                           f'{escape(other.content)} <span class="src">({escape(other.document)})</span></div>')
    unanswered = [s["content"] for s in board.signals if s["status"] == "open"]
    if unanswered or board.gaps():
        out.append("<h2>Still unanswered</h2><ul>")
        out += [f"<li>{escape(t)}</li>" for t in unanswered + [g.content for g in board.gaps()]]
        out.append("</ul>")
    out.append("<h2>Evidence</h2>")
    out += [_entry(e, links=links) for e in admitted]
    if rejected or result.dropped:
        out.append("<h2>Rejected before publication</h2>")
        out += [_entry(e, e.reason, second.get(e.id, ""), links) for e in rejected]
        out += [f'<div class="item">{escape(d["text"])}<div class="why">Removed: {escape(d["reason"])}</div></div>'
                for d in result.dropped]
    out.append("</main></html>")
    return "".join(out)
