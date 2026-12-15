"""Split extracted documents into retrievable chunks.

Each page is chunked on its own: lines are accumulated until a chunk reaches CHUNK_CHARS
characters, then a new chunk starts. Simple and predictable, and it keeps chunk sizes even.
Chunk ids are <document>#p<page>-<n>, where <page> is the page of the PDF file.
"""
from dataclasses import dataclass, asdict

from . import config
from .extract import Document


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    source: str
    page: int
    text: str

    def to_dict(self):
        return asdict(self)


def chunk_document(doc: Document, chunk_chars: int = None) -> list[Chunk]:
    limit = chunk_chars or config.CHUNK_CHARS
    chunks = []
    for page_no, page_text in enumerate(doc.pages, doc.first_page):
        cur, n = [], 0

        def emit():
            nonlocal cur, n
            text = "\n".join(cur).strip()
            if text:
                chunks.append(Chunk(f"{doc.doc_id}#p{page_no}-{n:02d}", doc.doc_id, doc.source, page_no, text))
                n += 1
            cur = []

        for line in page_text.splitlines():
            cur.append(line)
            if sum(len(l) + 1 for l in cur) >= limit:
                emit()
        emit()
    return chunks


def chunk_corpus(docs: list[Document]) -> list[Chunk]:
    out = []
    for d in docs:
        out.extend(chunk_document(d))
    return out
