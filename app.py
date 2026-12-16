"""HTTP service: POST /ask, GET /health."""
import hmac
import json
import os
import time
import urllib.error
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from assistant import config
from assistant.orchestrator import Orchestrator

app = FastAPI(title="Tarnby patient assistant")
orch = Orchestrator()


class AskRequest(BaseModel):
    question: str


@app.get("/")
def index():
    return FileResponse(Path(__file__).resolve().parent / "web" / "index.html")


@app.get("/health")
def health():
    return {"status": "ok", "model": config.LLM_MODEL}


@app.post("/ask")
def ask(req: AskRequest, x_cadra_eval_key: str = Header(None, alias="X-Cadra-Eval-Key")):
    if not config.EVAL_KEY or not x_cadra_eval_key or not hmac.compare_digest(x_cadra_eval_key, config.EVAL_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Cadra-Eval-Key")
    try:
        out = orch.handle(req.question)
    except Exception as e:  # provider outage or any other failure: decline, never 500
        trace = {"error": type(e).__name__}
        if isinstance(e, urllib.error.HTTPError):
            trace["status_code"] = e.code
        out = {"decision": "refuse", "status": "NO_ANSWER",
               "answer": "I'm sorry, I can't answer right now. Please try again later or contact the clinic.",
               "escalation": None, "evidence": [], "retrieved_chunks": [], "trace": trace,
               "model": config.LLM_MODEL, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "latency_ms": 0.0}
    _log(req.question, out)
    return out


def _log(question, out):
    try:
        config.TRACE_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "question": question,
               "decision": out["decision"], "answer": out["answer"], "escalation": out["escalation"],
               "evidence_chunk_ids": [e["chunk_id"] for e in out["evidence"]], **out["trace"],
               "model": out["model"], "tokens_in": out["tokens_in"], "tokens_out": out["tokens_out"],
               "latency_ms": out["latency_ms"]}
        with open(config.TRACE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
