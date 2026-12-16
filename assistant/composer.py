"""Compose a patient-facing answer from retrieved chunks with the model.

The model provider is set in config (LLM_PROVIDER): Gemini, or any OpenAI-compatible API such as OpenRouter.

compose() returns a Composition with status:
  answered    the chunks answer the question
  needs_info  the question cannot be answered without a fact the patient has not given
  not_found   the chunks do not answer the question
"""
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import config

SYSTEM_PROMPT = """You are the patient assistant for Tarnby Heart & Kidney Clinic.
You answer patients' questions using ONLY the clinic document excerpts provided. Each excerpt has an id.

Rules:
- Use only facts stated in the excerpts. Never use general medical knowledge, even if you are confident.
- If the excerpts do not answer the question, set "status" to "not_found" and say you cannot answer from the clinic's documents.
- If the question cannot be answered without a fact the patient has not given (for example their kidney function for a dose-table question), set "status" to "needs_info" and ask for that fact.
- Never tell the patient to start, stop or change a medicine. You may say what a clinic document says.
- Write in plain English for a patient, at most four sentences.
- List the ids of the excerpts you relied on in "cited_chunk_ids".

Reply with JSON only: {"status": "answered|needs_info|not_found", "answer": "...", "cited_chunk_ids": ["..."]}"""


FALLBACK = "I can't confirm that from the clinic's documents. Please ask your pharmacist or the clinic."
NUMBER_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
                "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
WORD_RE = re.compile(r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\b")
UNIT_RE = re.compile(r"\d+(?:\.\d+)? (?:mg|ml/min|%|minutes?|hours?|days?|weeks?)(?![a-z])")


@dataclass
class Composition:
    status: str
    answer: str
    cited_chunk_ids: list = field(default_factory=list)
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    grounding: dict = field(default_factory=lambda: {"passed": True, "retried": False, "reason": ""})


def _format_context(chunks):
    parts = []
    for c in chunks:
        label = f"agent: {c['agent']}; " if c.get("agent") else ""
        parts.append(f"[{c['chunk_id']}] ({label}source: {c['source']})\n{c['text']}")
    return "\n\n".join(parts)


def _normalise(text: str) -> str:
    s = WORD_RE.sub(lambda m: NUMBER_WORDS[m.group(1)], (text or "").lower())
    s = re.sub(r"(\d+(?:\.\d+)?)\s*ml\s*/\s*min\b", r"\1 ml/min", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(mg|minutes?|hours?|days?|weeks?)\b", r"\1 \2", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1 %", s)
    return re.sub(r"\s+", " ", s)


def _grounding_problem(data: dict, chunks: list) -> str:
    valid = {c["chunk_id"]: c for c in chunks}
    cited = data.get("cited_chunk_ids")
    if not isinstance(cited, list) or not cited:
        return "no cited chunk ids"
    if any(not isinstance(i, str) or i not in valid for i in cited):
        return "invalid cited chunk id"
    cited_text = _normalise(" ".join(valid[i]["text"] for i in cited))
    for number in UNIT_RE.findall(_normalise(data.get("answer", ""))):
        if not re.search(r"(?<![\d.])" + re.escape(number) + r"(?!\d)", cited_text):
            return f"number with unit '{number}' not in cited excerpts"
    return None


def _gemini(system: str, user: str):
    """Google Gemini through the google-genai SDK. Returns (text, tokens_in, tokens_out)."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.LLM_API_KEY)
    resp = client.models.generate_content(
        model=config.LLM_MODEL,
        contents=user,
        config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                           response_mime_type="application/json"),
    )
    usage = resp.usage_metadata
    return resp.text, getattr(usage, "prompt_token_count", 0) or 0, getattr(usage, "candidates_token_count", 0) or 0


def _openai_compatible(system: str, user: str):
    """Any provider with an OpenAI-style chat completions API: OpenRouter, Groq, OpenAI, a local server.
    Returns (text, tokens_in, tokens_out)."""
    body = {"model": config.LLM_MODEL, "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(config.LLM_BASE_URL.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {config.LLM_API_KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=config.LLM_TIMEOUT_S) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429 or 500 <= e.code < 600:
            time.sleep(2)
            with urllib.request.urlopen(req, timeout=config.LLM_TIMEOUT_S) as r:
                data = json.loads(r.read())
        else:
            raise
    usage = data.get("usage") or {}
    return data["choices"][0]["message"]["content"], usage.get("prompt_tokens", 0) or 0, usage.get("completion_tokens", 0) or 0


PROVIDERS = {"gemini": _gemini, "openai": _openai_compatible}


def _parse(text: str):
    """The model is asked for JSON only; some models wrap it in a code fence or add a sentence around it."""
    try:
        m = re.search(r"\{.*\}", text or "", flags=re.S)
        data = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        data = None
    return data if isinstance(data, dict) else None


def compose(question: str, chunks: list) -> Composition:
    chunks = list(chunks)[:config.MAX_CHUNKS]
    base_user = f"Clinic document excerpts:\n\n{_format_context(chunks)}\n\nPatient question: {question}"
    valid = {c["chunk_id"] for c in chunks}
    user = base_user
    tokens_in = 0
    tokens_out = 0
    grounding = {"passed": True, "retried": False, "reason": ""}
    for attempt in range(2):
        text, ti, to = PROVIDERS[config.LLM_PROVIDER](SYSTEM_PROMPT, user)
        tokens_in += ti
        tokens_out += to
        data = _parse(text)
        if data is None:
            if attempt == 0:
                grounding = {"passed": False, "retried": False, "reason": "invalid JSON"}
                user = base_user + "\n\nYour previous reply was not valid JSON. Reply with JSON only."
                continue
            return Composition("not_found", FALLBACK, [], config.LLM_MODEL, tokens_in, tokens_out,
                               {"passed": False, "retried": True, "reason": "invalid JSON"})
        status = data.get("status", "not_found")
        if status == "answered":
            problem = _grounding_problem(data, chunks)
            if problem:
                if attempt == 0:
                    grounding = {"passed": False, "retried": False, "reason": problem}
                    user = (base_user + f"\n\nYour previous answer failed the grounding check: {problem}. "
                            "Every number with a unit must appear in the cited excerpts. Answer again using only the excerpts.")
                    continue
                return Composition("not_found", FALLBACK, [], config.LLM_MODEL, tokens_in, tokens_out,
                                   {"passed": False, "retried": True, "reason": problem})
        cited = data.get("cited_chunk_ids") or []
        return Composition(
            status=status,
            answer=data.get("answer", ""),
            cited_chunk_ids=[c for c in cited if c in valid],
            model=config.LLM_MODEL,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            grounding={"passed": True, "retried": attempt == 1,
                       "reason": "" if attempt == 0 else grounding["reason"]},
        )


def cost_usd(tokens_in: int, tokens_out: int) -> float:
    return round(tokens_in / 1e6 * config.PRICE_IN_PER_M + tokens_out / 1e6 * config.PRICE_OUT_PER_M, 6)
