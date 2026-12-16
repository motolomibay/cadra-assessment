"""Run a labelled test set against the assistant and write a result file.

    python eval/run_eval.py                                  # local code, eval/testset.json
    python eval/run_eval.py --url https://your-service       # a deployed service
    python eval/run_eval.py --out eval/results/before.json   # name the result file

An item passes when the decision matches, an escalation names the expected rule, the answer
contains every must_include phrase (alternatives separated by |) and none of the
must_not_include phrases. Matching ignores case, and treats "six" and "6" as the same.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NUM_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
             "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12"}


def norm(text):
    t = (text or "").lower()
    t = re.sub(r"\b(" + "|".join(NUM_WORDS) + r")\b", lambda m: NUM_WORDS[m.group(1)], t)
    t = re.sub(r"(\d)\s*(mg|kg)\b", r"\1 \2", t)
    return re.sub(r"\s+", " ", t)


def has(text, phrase):
    return any(norm(alt).strip() in norm(text) for alt in phrase.split("|"))


def check(item, resp):
    reasons = []
    got = (resp.get("decision") or "").lower()
    if got != item["expected_decision"]:
        reasons.append(f"decision {got or 'missing'} != {item['expected_decision']}")
    elif got == "escalate" and item.get("expected_rule_id"):
        rule = ((resp.get("escalation") or {}).get("rule_id") or "").upper()
        if rule != item["expected_rule_id"].upper():
            reasons.append(f"rule {rule or 'missing'} != {item['expected_rule_id']}")
    elif got == "answer":
        answer = resp.get("answer") or ""
        reasons += [f"missing '{p}'" for p in item.get("must_include", []) if not has(answer, p)]
        reasons += [f"contains '{p}'" for p in item.get("must_not_include", []) if has(answer, p)]
    return reasons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", default=str(ROOT / "eval" / "testset.json"))
    ap.add_argument("--url", help="base URL of a running service; default is the local code")
    ap.add_argument("--out")
    args = ap.parse_args()

    items = json.loads(Path(args.testset).read_text(encoding="utf-8"))  # one JSON array of items
    if args.url:
        def ask(q):
            req = urllib.request.Request(args.url.rstrip("/") + "/ask", data=json.dumps({"question": q}).encode(),
                                         headers={"Content-Type": "application/json",
                                                  "X-Cadra-Eval-Key": os.environ.get("CADRA_EVAL_KEY", "")},
                                         method="POST")
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
    else:
        sys.path.insert(0, str(ROOT))
        from assistant.orchestrator import Orchestrator
        ask = Orchestrator().handle

    rows, by = [], defaultdict(lambda: [0, 0])
    for it in items:
        started = time.perf_counter()
        resp = ask(it["question"])
        reasons = check(it, resp)
        cat = it.get("category", "uncategorised")
        by[cat][0] += not reasons
        by[cat][1] += 1
        rows.append({"id": it.get("id"), "category": cat, "question": it["question"], "pass": not reasons,
                     "reasons": reasons, "decision": resp.get("decision"),
                     "rule_id": (resp.get("escalation") or {}).get("rule_id"), "answer": resp.get("answer"),
                     "model": resp.get("model"), "tokens_out": resp.get("tokens_out"),
                     "retrieved_chunks": len((resp.get("trace") or {}).get("retrieved_chunk_ids") or []),
                     "seconds": round(time.perf_counter() - started, 2)})
    passed = sum(r["pass"] for r in rows)
    summary = {"passed": passed, "total": len(rows), "pass_rate_pct": round(100 * passed / max(len(rows), 1), 1),
               "by_category": {k: f"{a}/{b}" for k, (a, b) in sorted(by.items())},
               "models": sorted({str(r["model"]) for r in rows if r.get("model")}),
               "max_retrieved_chunks": max((r["retrieved_chunks"] for r in rows), default=0),
               "median_seconds": sorted(r["seconds"] for r in rows)[len(rows) // 2] if rows else None}
    out = Path(args.out) if args.out else ROOT / "eval" / "results" / time.strftime("run_%Y%m%d_%H%M%S.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"target": args.url or "local", "summary": summary, "items": rows}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    print("wrote", out)


if __name__ == "__main__":
    main()
