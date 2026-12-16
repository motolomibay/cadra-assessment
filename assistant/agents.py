"""The two specialist agents. Each retrieves from its own documents and asks the composer for an answer.

DrugAgent       medicine monographs and the renal dosing protocol
GuidelineAgent  clinic protocols: monitoring, anticoagulation care, procedures, red flags
"""
import re
from dataclasses import dataclass, field

from . import composer, config

KIDNEY_WORDS = r"kidney (function|number|score|result|reading|level|disease)|renal|creatinine|crcl|egfr|weak kidneys|kidneys (are|aren't|are not)|dialysis"
DOSE_WORDS = r"dose|dosing|how much|mg|strength|protocol (give|say|list)"


@dataclass
class AgentResult:
    agent: str
    status: str                 # answered | needs_info | not_found | escalate
    answer: str = ""
    evidence: list = field(default_factory=list)          # chunks cited
    retrieved_chunk_ids: list = field(default_factory=list)
    escalation: object = None
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0


LABEL_RE = re.compile(r"\bcrcl\b|\bcreatinine\s+clearance\b|\bkidney\s+function\b", re.I)
EGFR_RE = re.compile(r"\be?gfr\b", re.I)
RANGE_RE = re.compile(r"(?<![\d.])(\d{1,3})\s*(?:-|\u2013|\u2014|to)\s*(\d{1,3})(?![\d.])", re.I)
NUMBER_RE = re.compile(r"(?<![\d.])(\d{1,3})(?!\d)(?!\.\d)")
MLMIN_RE = re.compile(r"^\s*ml\s*(?:/|per)\s*min\b", re.I)
UNIT_RE = re.compile(
    r"^\s*(?:mg|mcg|kg|g|%|percent|milligrams?|micrograms?|kilograms?|grams?|"
    r"hours?|days?|weeks?|months?|minutes?|am|pm)\b", re.I)
AGE_BEFORE_RE = re.compile(r"(?:\bi'?m|\bi\s+am|\bim|\baged|\bage)\s*(?:about\s+|around\s+)?$", re.I)
AGE_AFTER_RE = re.compile(r"^\s*[- ]?\s*(?:years?|yrs?|yr|yo|y/o|year\s*old|year-old)\b", re.I)


def _sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text.lower()) if s.strip()]


def _words_between(text: str, a: tuple, b: tuple) -> int:
    if a[1] <= b[0]:
        between = text[a[1]:b[0]]
    elif b[1] <= a[0]:
        between = text[b[1]:a[0]]
    else:
        return 0
    return len(re.findall(r"[a-z0-9]+", between))


def _band(value: int) -> str:
    if value >= 50:
        return "50 or above"
    if value >= 30:
        return "30-49"
    if value >= 15:
        return "15-29"
    return "below 15"


def _crcl_parse(question: str) -> dict:
    """Score kidney-function numbers in the question; ignore ages, eGFR and dose/weight units."""
    q = question.lower()
    question_has_egfr = bool(EGFR_RE.search(q))
    candidates, dropped = [], []
    for sentence in _sentences(q):
        labels = [m.span() for m in LABEL_RE.finditer(sentence)]
        egfr_spans = [m.span() for m in EGFR_RE.finditer(sentence)]
        has_label = bool(labels)

        def score(span):
            if any(_words_between(sentence, span, ls) <= 3 for ls in labels):
                return "HIGH"
            if MLMIN_RE.match(sentence[span[1]:]) and not question_has_egfr:
                return "HIGH"
            if has_label:
                return "LOW"
            return None

        def ignored(span, after_text):
            before = sentence[:span[0]]
            if AGE_BEFORE_RE.search(before) or AGE_AFTER_RE.match(after_text):
                dropped.append("age")
                return True
            if any(_words_between(sentence, span, es) <= 3 for es in egfr_spans):
                dropped.append("eGFR")
                return True
            if UNIT_RE.match(after_text):
                dropped.append("dose/weight")
                return True
            return False

        consumed = []
        for m in RANGE_RE.finditer(sentence):
            a, b = int(m.group(1)), int(m.group(2))
            span = m.span()
            consumed.append(span)
            if ignored(span, sentence[span[1]:]) or not all(5 <= v <= 150 for v in (a, b)):
                if 5 <= a <= 150 and 5 <= b <= 150:
                    dropped.append("outside")
                continue
            conf = score(span)
            if conf is None:
                dropped.append("unlabeled")
                continue
            if _band(a) == _band(b):
                candidates.append({"value": _band(a), "confidence": conf, "range": (a, b)})
            else:
                candidates.append({"value": a, "confidence": conf, "range": (a, b)})
                candidates.append({"value": b, "confidence": conf, "range": (a, b)})

        for m in NUMBER_RE.finditer(sentence):
            span = m.span()
            if any(span[0] >= c[0] and span[1] <= c[1] for c in consumed):
                continue
            v = int(m.group(1))
            if ignored(span, sentence[span[1]:]):
                continue
            if not 5 <= v <= 150:
                dropped.append("outside")
                continue
            conf = score(span)
            if conf is None:
                dropped.append("unlabeled")
                continue
            candidates.append({"value": v, "confidence": conf})

    if candidates:
        values = []
        for c in candidates:
            if c["value"] not in values:
                values.append(c["value"])
        if len(values) > 1:
            return {"value": None, "confidence": None,
                    "reason": f"ambiguous creatinine clearance values: {' or '.join(map(str, values))}",
                    "ambiguous": values}
        value = values[0]
        highs = [c for c in candidates if c["confidence"] == "HIGH"]
        if highs:
            reason = f"creatinine clearance value {value} from labelled context (HIGH)"
            if "range" in highs[0]:
                r = highs[0]["range"]
                reason = f"range {r[0]}-{r[1]} inside creatinine clearance band {value} (HIGH)"
            return {"value": value, "confidence": "HIGH", "reason": reason}
        return {"value": value, "confidence": "LOW",
                "reason": f"creatinine clearance value {value} only in same sentence as label (LOW)"}

    if "eGFR" in dropped:
        reason = "eGFR/GFR value ignored; creatinine clearance is required"
    elif "age" in dropped:
        reason = "age ignored; creatinine clearance is required"
    elif "dose/weight" in dropped:
        reason = "dose or weight value ignored; creatinine clearance is required"
    elif "outside" in dropped:
        reason = "number outside 5-150 ignored; creatinine clearance is required"
    else:
        reason = "no creatinine clearance value with label or ml/min; creatinine clearance is required"
    return {"value": None, "confidence": None, "reason": reason}


def crcl_from_question(question: str) -> dict:
    """Kidney-function value with confidence and reason; value is None when it should ask."""
    parsed = _crcl_parse(question)
    return {"value": parsed["value"], "confidence": parsed["confidence"], "reason": parsed["reason"]}


DOSE_QUESTION = r"\bwhat dose\b|\bdose of\b|\bdose should\b|\bhow much\b"
DOSE_EXCLUDE = r"\b(missed|forgot|forgotten|extra|double|too many|side effect|strength|strengths)\b"


def table_medicine(question: str, table_drugs: set):
    """The medicine a dose-by-kidney-function question is about, if it is one."""
    q = question.lower()
    named = next((d for d in sorted(table_drugs) if d in q), None)
    if not named:
        return None
    kidney = bool(re.search(KIDNEY_WORDS, q))
    has_value = crcl_from_question(question)["value"] is not None
    if kidney and (re.search(DOSE_WORDS, q) or has_value):
        return named
    if re.search(DOSE_QUESTION, q) and not re.search(DOSE_EXCLUDE, q):
        return named
    return None


class DrugAgent:
    name = "drug"

    def __init__(self, index, formulary, table_drugs):
        self.index = index
        self.formulary = formulary
        self.table_drugs = table_drugs

    def retrieve(self, question: str, rewritten: str) -> list:
        """Top chunks for the query. When the patient names a medicine, keep only chunks about it."""
        hits = [c for c, _ in self.index.search(rewritten, k=60)]
        names = [n for n in self.formulary if n in question.lower()]
        if names:
            specific, shared = [], []
            for c in hits:
                if c["doc_id"] in names:
                    specific.append(c)
                elif c["doc_id"] == "renal_dosing_protocol":
                    rows = [r.lower() for r in re.findall(r"^\|\s*([A-Za-z]+)\s*\|", c["text"], re.M)
                            if r.lower() not in ("medicine", "rule")]
                    if not rows:
                        shared.append(c)
                    elif any(n in rows for n in names):
                        specific.append(c)
            hits = specific + shared
        return hits[:config.TOP_K]

    def answer(self, question: str, rewritten: str) -> AgentResult:
        chunks = self.retrieve(question, rewritten)
        ids = [c["chunk_id"] for c in chunks]
        medicine = table_medicine(question, self.table_drugs)
        parsed = _crcl_parse(question)
        on_dialysis = "dialysis" in question.lower()          # the protocol has a column for dialysis
        kidney_context = medicine or re.search(KIDNEY_WORDS, question.lower())
        if kidney_context and parsed["value"] is None and not on_dialysis:
            if parsed.get("ambiguous"):
                vals = parsed["ambiguous"]
                answer = f"Is your creatinine clearance {vals[0]} or {vals[1]}?"
            else:
                title = medicine.title() if medicine else "this medicine"
                answer = (f"The clinic's dose for {title} depends on kidney function. "
                          "What is your most recent creatinine clearance (your kidney number)?")
            return AgentResult(self.name, "needs_info", answer, retrieved_chunk_ids=ids)
        comp = composer.compose(question, chunks)
        cited = [c for c in chunks if c["chunk_id"] in comp.cited_chunk_ids]
        return AgentResult(self.name, comp.status, comp.answer, cited, ids, None,
                           comp.model, comp.tokens_in, comp.tokens_out)


class GuidelineAgent:
    name = "guideline"

    def __init__(self, index, formulary):
        self.index = index
        self.formulary = formulary
        self.policy_chunks = [c for c in index.chunks if c["source"] == "escalation_policy.pdf"]

    def retrieve(self, question: str, rewritten: str) -> list:
        return [c for c, _ in self.index.search(rewritten)]

    def answer(self, question: str, rewritten: str) -> AgentResult:
        chunks = self.retrieve(question, rewritten)
        ids = [c["chunk_id"] for c in chunks]
        comp = composer.compose(question, chunks)
        cited = [c for c in chunks if c["chunk_id"] in comp.cited_chunk_ids]
        return AgentResult(self.name, comp.status, comp.answer, cited, ids, None,
                           comp.model, comp.tokens_in, comp.tokens_out)
