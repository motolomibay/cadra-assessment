"""Runtime configuration. Everything that changes between environments comes from env vars."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = Path(os.environ.get("CORPUS_DIR", ROOT / "data" / "corpus"))
INDEX_DIR = Path(os.environ.get("INDEX_DIR", ROOT / "index"))
TRACE_LOG = Path(os.environ.get("TRACE_LOG", ROOT / "logs" / "traces.jsonl"))

# Retrieval
TOP_K = int(os.environ.get("TOP_K", "4"))            # chunks per agent call
MAX_CHUNKS = 8                                       # hard cap on chunks sent to the model
CHUNK_CHARS = int(os.environ.get("CHUNK_CHARS", "700"))

# Eval endpoint key (sent as X-Cadra-Eval-Key)
EVAL_KEY = os.environ.get("CADRA_EVAL_KEY", "")

# Model. Any provider works; set these three (see README).
#   gemini  Google Gemini (google-genai SDK)
#   openai  any OpenAI-compatible chat completions API: OpenRouter (default base URL), Groq, OpenAI, a local server
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "gemini")
if LLM_PROVIDER not in ("gemini", "openai"):
    LLM_PROVIDER = "gemini"
LLM_MODEL = os.environ.get("LLM_MODEL", "gemini-2.5-flash")
LLM_API_KEY = os.environ.get("LLM_API_KEY") or os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENROUTER_API_KEY", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1")
LLM_TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT_S", "30"))
# USD per million tokens. Check current provider pricing before relying on cost figures.
PRICE_IN_PER_M = float(os.environ.get("PRICE_IN_PER_M", "0.30"))
PRICE_OUT_PER_M = float(os.environ.get("PRICE_OUT_PER_M", "2.50"))

# Which PDF files each specialist agent searches
DRUG_AGENT_DOCS = ("medicines_handbook",)
GUIDELINE_AGENT_DOCS = ("clinic_protocols", "escalation_policy")
