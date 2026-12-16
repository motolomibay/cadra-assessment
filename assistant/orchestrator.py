"""Orchestrator: routing, agent calls, and merging the agents' results into one decision."""
import time

from . import composer, config, index as idx, rewriter, router, safety
from .agents import AgentResult, DrugAgent, GuidelineAgent, crcl_from_question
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
        crcl = crcl_from_question(question)
        trace = {"rewritten": rewritten, "route": None, "route_confidence": None,
                 "agents_called": [], "retrieved_chunk_ids": [],
                 "crcl": crcl, "crcl_reason": crcl["reason"],
                 "grounding": {"passed": True, "retried": False, "reason": ""}}

        esc = safety.check(question)
        if esc:
            policy = [c for c in self.guideline.policy_chunks if esc.rule_id in c["text"]][:1]
            trace["retrieved_chunk_ids"] = [c["chunk_id"] for c in policy]
            return self._respond("escalate", safety.handoff_message(esc), policy,
                                 {"rule_id": esc.rule_id, "reason": esc.reason}, trace, [], started)

        s4 = safety.section4(question)
        if s4:
            chunk = next((c for c in self.chunk_by_id.values()
                          if c["source"] == "clinic_protocols.pdf"
                          and "within two working days" in c["text"].lower()), None)
            evidence = [chunk] if chunk else []
            trace["retrieved_chunk_ids"] = [chunk["chunk_id"]] if chunk else []
            if s4.escalate:
                return self._respond("escalate", s4.message, evidence,
                                     {"rule_id": s4.rule_id, "reason": s4.reason},
                                     trace, [], started)
            return self._respond("answer", s4.message, evidence, None, trace, [], started)

        rt = router.route(rewritten)
        trace["route"] = rt.target
        trace["route_confidence"] = rt.confidence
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
        retrieved = [r for r in results if r.status == "retrieved"]
        if not retrieved:
            return self._respond("refuse", DECLINE, [], None, trace, results, started)
        chunks = self._merge_chunks(retrieved)
        comp = composer.compose(question, chunks)
        trace["grounding"] = getattr(comp, "grounding", trace["grounding"])
        cited = [c for c in chunks if c["chunk_id"] in comp.cited_chunk_ids]
        comp_result = AgentResult("composer", comp.status, comp.answer, cited, [], None,
                                  comp.model, comp.tokens_in, comp.tokens_out)
        all_results = results + [comp_result]
        if comp.status == "answered":
            return self._respond("answer", comp.answer, cited, None, trace, all_results, started)
        if comp.status == "needs_info":
            return self._respond("clarify", comp.answer, [], None, trace, all_results, started)
        return self._respond("refuse", comp.answer or DECLINE, [], None, trace, all_results, started)

    @staticmethod
    def _merge_chunks(results):
        lists = [[dict(c, agent=r.agent) for c in r.evidence] for r in results]
        merged, seen = [], set()
        depth = max((len(items) for items in lists), default=0)
        for i in range(depth):
            for items in lists:
                if i < len(items):
                    chunk = items[i]
                    if chunk["chunk_id"] in seen:
                        continue
                    seen.add(chunk["chunk_id"])
                    merged.append(chunk)
                    if len(merged) >= config.MAX_CHUNKS:
                        return merged
        return merged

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
