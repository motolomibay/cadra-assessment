"""Extract the clinic PDFs, chunk them and write the index.  Usage: python scripts/ingest.py"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assistant.chunking import chunk_corpus  # noqa: E402
from assistant.extract import load_documents, save_documents  # noqa: E402
from assistant.index import save_chunks  # noqa: E402

if __name__ == "__main__":
    docs = load_documents()
    save_documents(docs)
    chunks = [c.to_dict() for c in chunk_corpus(docs)]
    save_chunks(chunks)
    per_doc = Counter(c["doc_id"] for c in chunks)
    print(f"{len(docs)} documents, {sum(len(d.pages) for d in docs)} pages -> {len(chunks)} chunks")
    for d, n in sorted(per_doc.items()):
        print(f"  {d:34s} {n}")
