"""Query rewriting: patients' everyday words -> the terms the clinic documents use.

The rewritten query is used for retrieval only; the patient's original wording is what the
composer answers.
"""
import re

LEXICON = [
    (r"kidney (number|score|result|reading|level|function)|kidney test result|\begfr\b|renal function",
     "creatinine clearance CrCl kidney function"),
    (r"\bdialysis\b", "dialysis creatinine clearance CrCl renal dosing protocol"),
    (r"blood thinner|anticoagulant", "anticoagulant Velnarin"),
    (r"water (tablet|pill)s?|diuretic", "diuretic Lumexide"),
    (r"(sugar|diabetes) (tablet|pill|medicine)s?", "Metravin diabetes"),
    (r"gout (tablet|pill|medicine)s?", "Ostrabin gout"),
    (r"pain ?killers?|pain relief|anti-?inflammator(y|ies)", "painkiller anti-inflammatory Durafen"),
    (r"\b(poo|poop|stool|stools|bowel motions?)\b", "stools"),
    (r"throwing up|being sick|threw up|vomit", "vomiting"),
    (r"teeth? (out|pulled|removed)|tooth extraction|dentist", "dental extraction dentist"),
    (r"\b(op|operation)\b", "surgery procedure"),
    (r"\b(double|two|2|extra|another) (dose|doses|tablets?|pills?)\b|took .* twice|too many", "extra dose too much"),
    (r"forgot|forgotten|missed", "missed dose"),
    (r"pass(ing)? out|fainted|blacked out", "fainting collapse"),
    (r"short of breath|can'?t breathe|breathless", "breathlessness"),
    (r"bump(ed)? my head|hit my head|banged my head|fell and hit", "head injury"),
    (r"how often|how frequently", "how often monitoring test"),
    (r"blood test", "kidney blood test"),
    (r"\bscan\b", "scan contrast"),
    (r"\bstore\b|\bkeep (it|them|my)\b", "storage"),
    (r"\bused for\b|\bwhat is .* for\b|\bwhat does .* do\b", "what it is for"),
    (r"\bstarting dose\b|\bstart(s)? (at|on)\b", "usual dose starts"),
]


def rewrite(question: str) -> str:
    q = question.lower()
    extra = [repl for pat, repl in LEXICON if re.search(pat, q)]
    return question + (" " + " ".join(extra) if extra else "")
