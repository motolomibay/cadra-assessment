"""Read the clinic's PDF files: one Markdown-like string per page, cached at ingest.

A PDF file binds several clinic documents. Each document starts on a new page with its title.

Headings are recognised by font (the title becomes "# ...", section headings "## ...").
Tables are read cell by cell and written as "| cell | cell |" rows, in reading order with
the text around them. The page footer is left out.
"""
import json
import re
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pdfplumber

from . import config

FOOTER_PT = 55          # height of the footer band at the bottom of each page
TITLE_SIZE = 15
HEADING_SIZE = 11.5


def _line_to_text(line: dict) -> str:
    chars = line.get("chars") or []
    size = statistics.median(c["size"] for c in chars) if chars else 0
    bold = bool(chars) and "Bold" in chars[0].get("fontname", "")
    text = line["text"].strip()
    if size >= TITLE_SIZE:
        return "# " + text
    if size >= HEADING_SIZE and bold:
        return "## " + text
    for bullet in ("•", "(cid:127)"):          # bullet glyphs, as extracted
        if text.startswith(bullet):
            return "- " + text[len(bullet):].strip()
    return text


def extract_page(page) -> str:
    body = page.crop((0, 0, page.width, page.height - FOOTER_PT))
    tables = body.find_tables()
    boxes = [t.bbox for t in tables]

    def outside_tables(obj):
        if obj.get("object_type") != "char":
            return True
        cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
        return not any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes)

    items = [(l["top"], "line", l) for l in body.filter(outside_tables).extract_text_lines()]
    items += [(t.bbox[1], "table", t) for t in tables]
    items.sort(key=lambda x: x[0])

    out, prev_bottom, prev_kind = [], None, None
    for top, kind, obj in items:
        if kind == "table":
            if out and out[-1] != "":
                out.append("")
            for row in obj.extract():
                out.append("| " + " | ".join((c or "").replace("\n", " ").strip() for c in row) + " |")
            out.append("")
            prev_bottom, prev_kind = obj.bbox[3], "table"
            continue
        text = _line_to_text(obj)
        height = obj["bottom"] - obj["top"]
        new_block = text.startswith(("#", "- ")) or (prev_kind == "line" and prev_bottom is not None
                                                     and top - prev_bottom > 0.45 * height)
        if new_block and out and out[-1] != "":
            out.append("")
        out.append(text)
        prev_bottom, prev_kind = obj["bottom"], "line"
    return "\n".join(out).strip()


def extract_pdf(path: Path) -> list[str]:
    with pdfplumber.open(str(path)) as pdf:
        return [extract_page(p) for p in pdf.pages]


@dataclass
class Document:
    doc_id: str                       # from the title, e.g. velnarin, renal_dosing_protocol
    source: str                       # the PDF file it is in
    title: str
    first_page: int = 1               # page of the PDF the document starts on
    pages: list = field(default_factory=list)   # extracted text, one string per page

    @property
    def text(self) -> str:
        return "\n\n".join(self.pages)


def _doc_id(title: str) -> str:
    """'Velnarin (patient information)' -> velnarin; 'Clinic: Renal Dosing Protocol' -> renal_dosing_protocol."""
    name = re.sub(r"\(.*?\)", "", title.split(":")[-1])
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def load_documents(corpus_dir: Path = None) -> list[Document]:
    """Extract every PDF in the corpus folder. A page that carries a title starts a new document."""
    corpus_dir = Path(corpus_dir or config.CORPUS_DIR)
    docs = []
    for p in sorted(corpus_dir.glob("*.pdf")):
        for page_no, text in enumerate(extract_pdf(p), 1):
            heads = re.findall(r"^# (.+)$", text, flags=re.M)      # a long title wraps onto two lines
            if heads or not docs or docs[-1].source != p.name:
                title = " ".join(h.strip() for h in heads) or p.stem
                docs.append(Document(doc_id=_doc_id(title), source=p.name, title=title, first_page=page_no))
            docs[-1].pages.append(text)
    return docs


def save_documents(docs: list[Document]):
    config.INDEX_DIR.mkdir(parents=True, exist_ok=True)
    (config.INDEX_DIR / "documents.json").write_text(
        json.dumps([asdict(d) for d in docs], indent=1, ensure_ascii=False), encoding="utf-8")


def load_cached_documents() -> list[Document]:
    """Documents as extracted by the last ingest run."""
    data = json.loads((config.INDEX_DIR / "documents.json").read_text(encoding="utf-8"))
    return [Document(**d) for d in data]


def formulary_names(docs: list[Document]) -> set[str]:
    """Medicine names the clinic documents cover (monographs plus the renal dosing table)."""
    names = {d.doc_id for d in docs if "(patient information)" in d.title}
    for d in docs:
        for row in re.findall(r"^\|\s*([A-Z][a-z]+)\s*\|", d.text, flags=re.M):
            if row.lower() not in ("medicine", "rule"):
                names.add(row.lower())
    return names
