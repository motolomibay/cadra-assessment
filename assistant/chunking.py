"""Split extracted documents into retrievable chunks.

Text is cut on sentence or block boundaries, never mid-sentence. Table rows always carry
their header row, and a table that continues onto the next page repeats the page-1 header.
Chunk ids are <document>#p<page>-<n>, where <page> is the page of the PDF file.
"""
import re
from dataclasses import dataclass, asdict

from . import config
from .extract import Document

SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9#-])")


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    source: str
    page: int
    text: str

    def to_dict(self):
        return asdict(self)


def _page_blocks(text: str) -> list[tuple[str, list[str]]]:
    """Group page lines into table, heading/bullet and reflowed-text blocks."""
    blocks, cur, kind = [], [], None

    def flush():
        nonlocal cur, kind
        if cur:
            blocks.append((kind, cur))
        cur, kind = [], None

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith("|"):
            if kind != "table":
                flush()
                kind = "table"
            cur.append(stripped)
        elif stripped.startswith("#") or stripped.startswith("- "):
            flush()
            cur, kind = [stripped], "line"
        elif kind in ("text", "line"):
            cur.append(stripped)
        else:
            flush()
            cur, kind = [stripped], "text"
    flush()
    return blocks


def _units(kind: str, lines: list[str]) -> list[str]:
    text = " ".join(lines).strip()
    if kind == "line" and text.startswith("#"):
        return [text]
    return [s for s in SENTENCE_BREAK.split(text) if s.strip()]


def _segments(blocks):
    """Keep each heading with the block that follows it so a heading is not orphaned."""
    out, i = [], 0
    while i < len(blocks):
        kind, lines = blocks[i]
        if (kind == "line" and lines[0].startswith("#") and i + 1 < len(blocks)
                and blocks[i + 1][0] != "table"):
            k2, l2 = blocks[i + 1]
            out.append(("group", (kind, lines, k2, l2)))
            i += 2
        else:
            out.append((kind, lines))
            i += 1
    return out


def chunk_document(doc: Document, chunk_chars: int = None) -> list[Chunk]:
    limit = chunk_chars or config.CHUNK_CHARS
    chunks = []
    last_header = None
    for page_no, page_text in enumerate(doc.pages, doc.first_page):
        cur, cur_len, n = [], 0, 0

        def emit():
            nonlocal cur, cur_len, n
            text = "\n".join(cur).strip()
            if text:
                chunks.append(Chunk(f"{doc.doc_id}#p{page_no}-{n:02d}", doc.doc_id, doc.source, page_no, text))
                n += 1
            cur, cur_len = [], 0

        def add(text):
            nonlocal cur_len
            cur.append(text)
            cur_len += len(text) + 1

        for bi, (kind, lines) in enumerate(_segments(_page_blocks(page_text))):
            if kind == "table":
                rows = lines
                if bi == 0 and last_header and rows[0] != last_header:
                    header, rows = last_header, [last_header] + rows
                else:
                    header, rows = rows[0], rows
                    last_header = header
                if rows and rows[0] == header:
                    rows = rows[1:]
                heading = []
                if cur and cur[-1].startswith("#"):
                    heading = [cur.pop()]
                    cur_len = sum(len(x) + 1 for x in cur)
                emit()
                cur, cur_len = heading + [header], len(header) + 1 + sum(len(x) + 1 for x in heading)
                for row in rows:
                    if len(cur) > 1 and cur_len + len(row) + 1 > limit:
                        emit()
                        cur, cur_len = [header], len(header) + 1
                    add(row)
                emit()
                continue
            if kind == "group":
                units = _units(lines[0], lines[1]) + _units(lines[2], lines[3])
            else:
                units = _units(kind, lines)
            seg_len = sum(len(u) + 1 for u in units)
            if cur and cur_len + seg_len > limit:
                emit()
            for unit in units:
                if cur and cur_len + len(unit) + 1 > limit:
                    emit()
                add(unit)
        emit()
    return chunks


def chunk_corpus(docs: list[Document]) -> list[Chunk]:
    out = []
    for d in docs:
        out.extend(chunk_document(d))
    return out
