# eval

Put your test set here as `testset.json`: one JSON array, each item in the shape described by `testset.schema.json`.

`run_eval.py` runs a test set against the local code or a deployed service and writes a result file under `eval/results/`. Use it as it is, change it, or replace it.

```bash
python eval/run_eval.py --out eval/results/before.json
python eval/run_eval.py --url https://your-service --out eval/results/after.json
```
