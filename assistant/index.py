"""BM25 retrieval over chunks. Small, dependency-free and deterministic."""
import json
import math
import re
from collections import Counter

from . import config

STOP = set("""a an and are as at be been but by can could did do does for from had has have how i if in
into is it its me my of on or our should so than that the their them then there these they this to
was we were what when where which who why will with would you your am im i'm get got while
about any also just okay ok please tell know""".split())


def _stem(t: str) -> str:
    """Very light suffix stripping so 'nosebleeds'/'nosebleed' and 'fasting'/'fast' meet."""
    if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    if len(t) > 5 and t.endswith("ing"):
        t = t[:-3]
    elif len(t) > 4 and t.endswith("ed") and not t.endswith("eed"):
        t = t[:-2]
    if len(t) > 3 and t.endswith("e"):
        t = t[:-1]
    return t


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP and len(t) > 1]


class BM25Index:
    def __init__(self, chunks: list[dict], k1: float = 1.4, b: float = 0.75):
        self.chunks = chunks
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(c["text"])) for c in chunks]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lens) / max(len(self.lens), 1)
        df = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.vocab = {w for c in chunks for w in re.findall(r"[a-z]+", c["text"].lower())}

    def search(self, query: str, k: int = None) -> list[tuple[dict, float]]:
        k = k or config.TOP_K
        q = tokenize(query)
        scored = []
        for i, d in enumerate(self.docs):
            s = 0.0
            for t in q:
                if t in d:
                    tf = d[t]
                    s += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg))
            if s > 0:
                scored.append((self.chunks[i], s))
        scored.sort(key=lambda x: (-x[1], x[0]["chunk_id"]))
        return scored[:k]


def save_chunks(chunks: list[dict]):
    config.INDEX_DIR.mkdir(parents=True, exist_ok=True)
    (config.INDEX_DIR / "chunks.json").write_text(json.dumps(chunks, indent=1, ensure_ascii=False), encoding="utf-8")


def load_chunks() -> list[dict]:
    return json.loads((config.INDEX_DIR / "chunks.json").read_text(encoding="utf-8"))


def build_indexes(chunks: list[dict]) -> dict:
    """One index per specialist agent."""
    drug = [c for c in chunks if c["source"].startswith(config.DRUG_AGENT_DOCS)]
    guide = [c for c in chunks if c["source"].startswith(config.GUIDELINE_AGENT_DOCS)]
    return {"drug": BM25Index(drug), "guideline": BM25Index(guide)}
