"""Route a question to the drug agent, the guideline agent, or both.

Keyword scoring over each agent's vocabulary. Confidence is the share of matched terms that
belong to the winning side: 1.0 when only one side matched, near 0.5 when both matched about
equally (and the question goes to both agents).
"""
import re
from dataclasses import dataclass

DRUG_NAMES = {"velnarin", "metravin", "ostrabin", "lumexide", "tavorel", "durafen",
              "prasotan", "fenzalin", "halvanir"}
DRUG_TERMS = DRUG_NAMES | {"dose", "doses", "dosing", "mg", "tablet", "tablets", "strength",
                           "side", "effects", "swallow", "crushed", "missed", "storage",
                           "store", "anticoagulant", "diuretic", "painkiller", "medicine",
                           "thinner", "pill", "pills", "starting", "interact", "interacts"}
GUIDE_TERMS = {"test", "tests", "fasting", "review", "appointment", "procedure", "surgery",
               "dental", "dentist", "extraction", "endoscopy", "scan", "contrast", "travel",
               "travelling", "bleeding", "nosebleed", "nosebleeds", "bruising", "stools",
               "vomiting", "chest", "stroke", "fainting", "collapse", "breathlessness",
               "swelling", "swollen", "head", "rash", "weigh", "weight", "results", "portal",
               "nurse", "phlebotomy", "monitoring", "often", "kidney", "creatinine",
               "clearance", "urine", "cough", "coughing", "diet", "grapefruit", "alcohol",
               "razor", "toothbrush", "card", "restart", "pause", "wallet", "purse",
               "cut", "press", "filling", "polish", "flu", "holidays", "open"}


def _stem(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") else token


DRUG_STEMS = {_stem(t) for t in DRUG_TERMS}
GUIDE_STEMS = {_stem(t) for t in GUIDE_TERMS}
DRUG_NAME_STEMS = {_stem(t) for t in DRUG_NAMES}


@dataclass
class Route:
    target: str          # "drug" | "guideline" | "both"
    confidence: float
    drug_hits: int
    guide_hits: int


def route(rewritten_question: str) -> Route:
    raw = set(re.findall(r"[a-z]+", rewritten_question.lower()))
    toks = {_stem(t) for t in raw}
    d = sum(1 for t in toks if t in DRUG_STEMS)
    g = sum(1 for t in toks if t in GUIDE_STEMS)
    if d == 0 and g == 0:
        return Route("both", 0.0, 0, 0)
    named = bool(toks & DRUG_NAME_STEMS)
    if d and g and (named or min(d, g) / max(d, g) >= 0.5):
        return Route("both", round(max(d, g) / (d + g), 2), d, g)
    target = "drug" if d > g else "guideline"
    return Route(target, round(max(d, g) / (d + g), 2), d, g)
