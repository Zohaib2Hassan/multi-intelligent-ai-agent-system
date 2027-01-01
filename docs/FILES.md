# Files

Open the app and choose **Files**. Add files, choose the ones you need, and ask. Each sentence links to its exact place, such as a page, slide, line or range of cells.

## What happens to a file

`upload → check size → look at the real content → fingerprint (SHA-256) → read in a separate process → cut at headings, slides, rows or functions → search index → ready`

- States: `queued`, `reading`, `indexing`, then `supported`, `partial`, `unsupported`, `encrypted` or `failed`. A partly read file says what is missing.
- The same content is stored once, whatever its name is. Reading again gives the same result. After a crash, waiting files are read again at the next start.
- The original is never changed. Read text, tables, search index and downloads are stored apart from it, in `results/files/`.
- **Delete** removes the original, its text, index and tables, and every answer and download made from it. Deleted text is overwritten in the database. This folder is not in the app's
  daily backup. Copies that Windows, an SSD or your own backup made cannot be removed by the app.

## What happens to a question

1. The app chooses passages: all of them for short files, otherwise by words (BM25) and, if you switch it on, by meaning. See [ADR-001](adr/001-hybrid-retrieval-and-citations.md).
2. The **File answerer** (AI) writes sentences, each with an exact quote. It may also choose a calculation.
3. Code checks each sentence: the quote is in that passage, numbers and links are in the quote, the file was chosen by you. Code does all arithmetic.
4. The **File checker** (a second AI request) sees only sentences and quotes. A sentence without a clear yes is removed. You can read the removed ones and the reason.
5. If nothing is left, the app says that the files do not answer this, and shows the closest places.

"Worked out" marks a conclusion of the AI. General knowledge is never mixed in. For that, use **Quick** on the Ask page.

Tasks: question, summary, simple explanation, side-by-side comparison, study guide, assignment checklist, code review (the code is never run), and calculations over tables: sum, average, median,
lowest, highest, count, different values, standard deviation, correlation, conditions and groups.

Downloads: Word, Excel, CSV, web page, Markdown, text, JSON, and a cleaned copy of a table. Each is opened again and compared before you get it.

## File types

| Type | Read | Notes |
|---|---|---|
| Word (docx), OpenDocument text | yes | Text, tables, notes, page headers. Not pictures or comments |
| Excel (xlsx), OpenDocument sheet, CSV, TSV | yes | Values and saved formula results. Not charts |
| PowerPoint (pptx), OpenDocument slides | yes | Text and speaker notes. Not pictures |
| Text, Markdown, log, web page, JSON, XML, notebooks, program code | yes | Never run |
| PDF with text | needs `py -3 -m pip install pypdf` | Tried with real manuals of up to 1,200 pages. Very long books are cut at 2 million characters. Pictures are not read. Some protected PDFs (AES) cannot be opened |
| ZIP, TAR, GZ | partly | Files inside are read, archives inside archives are not |
| RTF | partly | Plain text only |
| Pictures (png, jpg, webp) | partly | The chosen AI copies the text, only when you ask |
| Scanned PDF, old Office (doc, xls, ppt), Parquet, sound, video, gif, bmp, tiff | no | The app says so |

Limits: 50 MB a file, 200 files, 10 files in one question, 50,000 rows a table, 2 million characters a file, 60 seconds to read.

## Safety

- File text, file names and metadata are data. They stand between random marks that a file cannot know or close. No agent has tools, so text in a file has nothing to command.
- Archives are read in memory, never unpacked to disk. Paths that leave the folder, more than 1,000 files, 200 MB in total or 200 times compression are refused.
- XML with its own entities is refused. Formulas are made harmless in CSV downloads.
- The work log (at the bottom of the page) has ids, steps, seconds and tokens, never names or text. The id of an answer is its correlation id.
- **Not included:** a virus scan, encryption on disk, a memory limit for reading (only size and time limits), logins. The app is for one person on one computer.

## Web addresses

| Request | Does |
|---|---|
| `POST /api/files/upload` (raw bytes, name in `X-File-Name`) | Returns `id`, `job`, `deduplicated` |
| `GET /api/files`, `GET /api/files/{id}?from=1` | List; status, warnings, outline, tables and 40 passages |
| `DELETE /api/files/{id}` | Deletes everything made from it |
| `POST /api/files/{id}/rename`, `/retry`, `/read-picture`, `/clean-table` | |
| `POST /api/query` `{question, files, mode}` | One checked answer with citations and statistics |
| `POST /api/exports` `{answer, format}`, `GET /api/exports/{id}` | Makes a checked download, gives it to you |

## Scores

```powershell
$env:PYTHONPATH = "src"
python -m unittest tests/test_files.py   # no key, about 10 seconds
python -m unittest tests/test_browser.py # the page in real Chrome, no key; skipped without playwright
python evals/run_eval.py --offline       # needs pypdf, no key, about 20 seconds
python evals/run_eval.py                 # needs pypdf and GEMINI_API_KEY, about 5 minutes on a free key
```

The scorer runs the real app on invented files (`evals/make_files.py`) and writes `evals/reports/<run>.json` and `.md`. A gate that was not measured counts as not passed.
A different model judges whether each sentence is proven. A judge can be wrong, and nobody has checked its decisions by hand yet: read `cases` in the report before you trust a score.

## Table of answers and projects

For a table, the code and not the AI decides the cell: the row is the file that the quotes come from, and a sentence with quotes from two files,
or without a known question, is removed. An empty cell says "Not found in this file". That means the AI gave no proven answer. It is not proof
that the file says nothing about it.

Projects are in the files' database. Deleting a file also removes it, and the answers made from it, from every project. Deleting a project
removes its notes and tasks, but keeps the files, answers and reports. Notes are stored as plain text on this computer.
