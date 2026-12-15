"""Show what the assistant does with one question, step by step.

    python scripts/trace.py "your question"                    # full run (calls the model)
    python scripts/trace.py --retrieval-only "your question"   # stop before the model: no key needed
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assistant import index as idx, rewriter, router  # noqa: E402
from assistant.orchestrator import Orchestrator  # noqa: E402


def show_chunks(title, chunk_ids, by_id):
    print(f"\n{title}")
    for cid in chunk_ids:
        c = by_id.get(cid, {})
        print(f"  [{cid}]  {c.get('source', '?')}, page {c.get('page', '?')}")
        for line in c.get("text", "").splitlines():
            print(f"      {line}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--retrieval-only"]
    question = " ".join(args)
    by_id = {c["chunk_id"]: c for c in idx.load_chunks()}
    orch = Orchestrator()
    rewritten = rewriter.rewrite(question)
    route = router.route(question)
    print(f"Question:   {question}")
    print(f"Rewritten:  {rewritten}")
    print(f"Route:      {route.target} (confidence {route.confidence})")
    if "--retrieval-only" in sys.argv:
        agents = {"drug": [orch.drug], "guideline": [orch.guideline], "both": [orch.drug, orch.guideline]}[route.target]
        for a in agents:
            show_chunks(f"{a.name} agent retrieved:", [c["chunk_id"] for c in a.retrieve(question, rewritten)], by_id)
        sys.exit(0)
    out = orch.handle(question)
    print(f"Agents:     {', '.join(out['trace']['agents_called']) or 'none'}")
    show_chunks("Retrieved, in order:", out["trace"]["retrieved_chunk_ids"], by_id)
    print(f"\nDecision:   {out['decision']}")
    if out["escalation"]:
        print(f"Escalation: {out['escalation']['rule_id']} ({out['escalation']['reason']})")
    print(f"Cited:      {', '.join(e['chunk_id'] for e in out['evidence']) or 'none'}")
    print(f"Answer:     {out['answer']}")
    print(f"Model:      {out['model']}  tokens in/out {out['tokens_in']}/{out['tokens_out']}  {out['latency_ms']} ms")
