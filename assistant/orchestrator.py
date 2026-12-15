"""Orchestrator: routing, agent calls, and merging the agents' results into one decision."""
import time

from . import composer, config, index as idx, rewriter, router
from .agents import DrugAgent, GuidelineAgent
from .extract import formulary_names, load_cached_documents

DECLINE = ("I can't answer that from the clinic's documents. Your pharmacist or the clinic "
           "reception may be able to help.")


class Orchestrator:
    def __init__(self):
        docs = load_cached_documents()
        chunks = idx.load_chunks()
        indexes = idx.build_indexes(chunks)
        self.chunk_by_id = {c["chunk_id"]: c for c in chunks}
        formulary = formulary_names(docs)
        table_drugs = {n for n in formulary if n in router.DRUG_NAMES}
        self.drug = DrugAgent(indexes["drug"], formulary, table_drugs)
        self.guideline = GuidelineAgent(indexes["guideline"], formulary)

    def handle(self, question: str) -> dict:
        started = time.perf_counter()
        rewritten = rewriter.rewrite(question)
        rt = router.route(question)
        trace = {"rewritten": rewritten, "route": rt.target, "route_confidence": rt.confidence,
                 "agents_called": [], "retrieved_chunk_ids": []}

        agents = {"drug": [self.drug], "guideline": [self.guideline],
                  "both": [self.drug, self.guideline]}[rt.target]
        results = []
        for a in agents:
            r = a.answer(question, rewritten)
            results.append(r)
            trace["agents_called"].append(a.name)
            trace["retrieved_chunk_ids"] += r.retrieved_chunk_ids

        escalated = [r for r in results if r.status == "escalate"]
        if escalated:
            e = escalated[0].escalation
            return self._respond("escalate", escalated[0].answer, escalated[0].evidence,
                                 {"rule_id": e.rule_id, "reason": e.reason}, trace, results, started)
        clarify = [r for r in results if r.status == "needs_info"]
        if clarify:
            return self._respond("clarify", clarify[0].answer, [], None, trace, results, started)
        answered = [r for r in results if r.status == "answered"]
        if answered:
            text = " ".join(r.answer for r in answered)
            evidence = [c for r in answered for c in r.evidence]
            return self._respond("answer", text, evidence, None, trace, results, started)
        return self._respond("refuse", DECLINE, [], None, trace, results, started)

    def _respond(self, decision, answer, evidence, escalation, trace, results, started):
        tin = sum(r.tokens_in for r in results)
        tout = sum(r.tokens_out for r in results)
        model = next((r.model for r in results if r.model), config.LLM_MODEL)
        seen, ev = set(), []
        for c in evidence:
            if c["chunk_id"] not in seen:
                seen.add(c["chunk_id"])
                ev.append({"chunk_id": c["chunk_id"], "source": c["source"], "text": c["text"]})
        return {
            "decision": decision,
            "status": "OK" if decision == "answer" else "NO_ANSWER",
            "answer": answer,
            "escalation": escalation,
            "evidence": ev,
            "retrieved_chunks": [{"chunk_id": i, "source": self.chunk_by_id[i]["source"], "text": self.chunk_by_id[i]["text"]}
                                 for i in dict.fromkeys(trace["retrieved_chunk_ids"]) if i in self.chunk_by_id],
            "trace": trace,
            "model": model,
            "tokens_in": tin,
            "tokens_out": tout,
            "cost_usd": composer.cost_usd(tin, tout),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
