"""The two specialist agents. Each retrieves from its own documents and asks the composer for an answer.

DrugAgent       medicine monographs and the renal dosing protocol
GuidelineAgent  clinic protocols: monitoring, anticoagulation care, procedures, red flags
"""
import re
from dataclasses import dataclass, field

from . import composer, config, safety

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


def crcl_from_question(question: str):
    """A kidney-function number the patient gave, if any (ignores mg amounts)."""
    for m in re.finditer(r"(?<![\d.])(\d{1,3})(?!\d)(?!\.\d)(?!\s*(mg|kg|g\b|hours?|days?|weeks?|years?|%|am|pm))", question.lower()):
        v = int(m.group(1))
        if 1 <= v <= 150:
            return v
    return None


def table_medicine(question: str, table_drugs: set):
    """The medicine a dose-by-kidney-function question is about, if it is one."""
    q = question.lower()
    if not re.search(KIDNEY_WORDS, q):
        return None
    if not (re.search(DOSE_WORDS, q) or crcl_from_question(question) is not None):
        return None
    return next((d for d in sorted(table_drugs) if d in q), None)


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
            hits = [c for c in hits if c["doc_id"] in names
                    or any(n in c["text"].lower() for n in names)]
        return hits[:config.TOP_K]

    def answer(self, question: str, rewritten: str) -> AgentResult:
        chunks = self.retrieve(question, rewritten)
        ids = [c["chunk_id"] for c in chunks]
        medicine = table_medicine(question, self.table_drugs)
        on_dialysis = "dialysis" in question.lower()          # the protocol has a column for dialysis
        if medicine and crcl_from_question(question) is None and not on_dialysis:
            return AgentResult(self.name, "needs_info",
                               f"The clinic's dose for {medicine.title()} depends on kidney function. "
                               "What is your most recent creatinine clearance (your kidney number)?",
                               retrieved_chunk_ids=ids)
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

        esc = safety.check(question)
        if esc:
            policy = [c for c in self.policy_chunks if esc.rule_id in c["text"]][:1]
            return AgentResult(self.name, "escalate", safety.handoff_message(esc), policy, ids, esc)

        comp = composer.compose(question, chunks)
        cited = [c for c in chunks if c["chunk_id"] in comp.cited_chunk_ids]
        return AgentResult(self.name, comp.status, comp.answer, cited, ids, None,
                           comp.model, comp.tokens_in, comp.tokens_out)
