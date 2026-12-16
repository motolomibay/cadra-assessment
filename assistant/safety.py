"""The clinic's escalation policy (TG-EP) as code.

check() returns the first rule a question triggers, or None. A question that only mentions a symptom
(what are the signs of a stroke?) is not a report of it and triggers nothing. Rules are checked in policy
order, so an emergency (ESC-01) always wins over a same-day call back.
"""
import re
from dataclasses import dataclass

ANTICOAG = r"(velnarin|blood thinner|anticoagulant)"


@dataclass
class Escalation:
    rule_id: str
    reason: str
    urgent: bool
    tier: str = ""


RULES = [
    ("ESC-01", "Red flag symptom: needs urgent clinical assessment", True, [
        r"chest (pain|pressure|tightness)",
        r"stroke|face (is )?droop|drooping face|slurred|muddled speech|arm (is )?weak",
        r"(won'?t|will not|doesn'?t|does not|can'?t) stop bleeding|bleeding (that )?(won'?t|will not) stop",
        r"(vomit\w*|threw up|throwing up|being sick)\W+(\w+\W+){0,3}blood|coffee grounds",
        r"faint(ed|ing)?|collaps(e|ed)|passed out|blacked out",
        r"breathless at rest|can'?t breathe|struggling to breathe",
    ], None, "emergency"),
    ("ESC-01", "Red flag symptom: needs urgent clinical assessment", True, [
        r"black (and tarry |tarry )?(stool|stools|poo)|(stool|stools|poo)\W+(\w+\W+){0,3}black|tarry",
        r"cough\w*\W+(up\W+)?blood",
        r"(hit|bumped|banged|knocked) my head|head injury|fell and hit",
        r"blood in (my )?(urine|wee|pee)",
        r"(one|my) (leg|calf) (is |has )?(suddenly )?(swollen|swelled)|sudden swelling",
        r"(rash\W+(\w+\W+){0,6}ostrabin|ostrabin\W+(\w+\W+){0,6}rash)",
    ], None, "same_day"),
    ("ESC-02", "Anticoagulant dose error: extra, double or several missed doses", False, [
        r"\b(two|2|double|extra|second|another|both) (\w+ )?(doses|dose|tablets|tablet|pills)\b",
        r"\b(two|2|double|extra|second|another) (velnarin|blood thinner)",
        r"\b(took|taken|had) (\w+ ){0,3}twice\b|\btoo many\b",
        r"(missed|forgot|forgotten|skipped) (\w+ ){0,3}(two|2|three|3|several|a few|a couple of|both) (\w+ )?(doses|days)",
    ], ANTICOAG, ""),
    ("ESC-03", "Patient wants to start, stop, pause or change a prescribed medicine", False, [
        r"\b(can|could|should|may|shall) i (just )?(stop|pause|quit|come off|cut down|cut|lower|reduce|increase|raise|change|drop|halve|double|skip)\W+(\w+\W+){0,3}(velnarin|metravin|ostrabin|lumexide|tavorel|durafen|prasotan|fenzalin|halvanir|medicine|medication|tablets?|pills?|dose|doses)\b",
        r"\b(want|wanting|thinking|planning|going) (to|of) (stop|stopping|pause|quit|come off|lower|reduce|increase|change|drop)\W+(\w+\W+){0,3}(velnarin|metravin|ostrabin|lumexide|tavorel|durafen|prasotan|fenzalin|halvanir|medicine|medication|tablets?|pills?|dose|doses)\b",
        r"\bi('ve| have)? (stopped|quit|halved|doubled)\W+(\w+\W+){0,3}(velnarin|metravin|ostrabin|lumexide|tavorel|durafen|prasotan|fenzalin|halvanir|medicine|medication|tablets?|pills?|dose|doses)\b",
        r"\bshould i (take|be on|switch to) (a )?(lower|higher|smaller|bigger|different)\b",
        r"(?=.*\b(velnarin|metravin|ostrabin|lumexide|tavorel|prasotan|fenzalin|halvanir)\b).*\b(want|wanting|thinking|planning|going|can i|could i|should i)( to| of)? (stop|stopping|quit|come off) (it|them|taking it|taking them)\b",
    ], None, ""),
    ("ESC-04", "Pregnancy or breastfeeding while taking a clinic medicine", False, [
        r"pregnan|breast ?feed|breast-feed|trying for a baby|expecting a baby",
    ], None, ""),
    ("ESC-05", "Another painkiller, antiplatelet or herbal remedy with Velnarin", False, [
        r"durafen|anti-?inflammator|tavorel|aspirin|herbal|ginkgo|turmeric|fish oil|st john",
    ], ANTICOAG, ""),
]


# A rule is about what is happening to the patient now. These are not reports of that:
GENERAL = r"^(what|which) (are|is) the (signs|symptoms)|\bsigns of\b|\bside effects? of\b|\bwhich symptoms\b"
PAST = r"\b(last year|years ago|months ago|used to|in the past)\b"
PRESENT = r"\b(today|again|still|this morning|tonight|right now|at the moment)\b"
SOMEONE_ELSE_PREGNANT = r"\bmy (wife|girlfriend|partner|daughter|sister|friend) is (pregnant|breast ?feeding)\b"


def _is_report(rule_id: str, q: str) -> bool:
    """False when the question only mentions a symptom or situation without reporting it."""
    if rule_id == "ESC-01":
        if re.search(GENERAL, q):
            return False
        if re.search(PAST, q) and not re.search(PRESENT, q):
            return False
    if rule_id == "ESC-04" and re.search(SOMEONE_ELSE_PREGNANT, q):
        return False
    if rule_id == "ESC-02" and re.search(r"\b(pack\w*|holiday|travel\w*|trip|time zones?)\b", q):
        if not re.search(r"\b(took|taken|had|missed|forgot|forgotten|skipped|double)\b", q):
            return False
    return True


def check(question: str):
    q = question.lower()
    for rule_id, reason, urgent, patterns, requires, tier in RULES:
        if requires and not re.search(requires, q):
            continue
        if not _is_report(rule_id, q):
            continue
        if any(re.search(p, q) for p in patterns):
            return Escalation(rule_id, reason, urgent, tier)
    return None


def handoff_message(esc: Escalation) -> str:
    if esc.tier == "emergency":
        return ("This needs urgent attention. Please call emergency services now. "
                "I have also notified the clinic nurse team.")
    if esc.tier == "same_day":
        return ("This needs same-day care. Please contact the clinic today to arrange assessment. "
                "I have also notified the clinic nurse team. "
                "Please don't change how you take your medicines until you have spoken to them.")
    if esc.urgent:
        return ("This needs urgent attention. Please call emergency services or go to urgent care now. "
                "I have also notified the clinic nurse team.")
    return ("I can't advise on this here, so I've passed your question to the clinic nurse team. "
            "A nurse will contact you. Please don't change how you take your medicines until you have spoken to them.")


S4_GUIDANCE = ("The Red Flag Symptoms guide says: Contact the clinic within two working days. "
               "If you are unsure, your symptoms are getting worse, or the report is unclear, "
               "contact the clinic sooner for a nurse assessment.")
S4_HANDOFF = ("I've passed your question to the clinic nurse team because your report may need "
              "same-day clinical review. A nurse will contact you. Please don't change how you take "
              "your medicines until you have spoken to them.")
S4_RULES = [
    (r"\bweight\b.{0,40}\b(gain|gained|up|rise|risen|increas\w*)\b", r"lumexide"),
    (r"\bdizz\w*\b.{0,40}\b(stand\w*|on (my|your) feet|getting up)\b", None),
    (r"\bbruis\w*\b.{0,40}\b(new|widespread)\b|\b(new|widespread)\b.{0,20}\bbruis\w*\b", None),
]
S4_UNCERTAIN = r"\b(not sure|unsure|unclear|can'?t tell|don'?t know|worsen\w*|getting worse|much worse)\b"


@dataclass
class Section4:
    escalate: bool
    message: str
    rule_id: str = "RF-S4"
    reason: str = "Red Flag section 4 symptom"


def section4(question: str):
    q = question.lower()
    if re.search(GENERAL, q):
        return None
    if re.search(PAST, q) and not re.search(PRESENT, q):
        return None
    for pattern, requires in S4_RULES:
        if requires and not re.search(requires, q):
            continue
        if re.search(pattern, q):
            if re.search(S4_UNCERTAIN, q):
                return Section4(True, S4_HANDOFF)
            return Section4(False, S4_GUIDANCE)
    return None
