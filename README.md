# Tarnby patient assistant

The patient assistant Quillon Health runs for Tarnby Heart & Kidney Clinic. Patients ask questions in their own words; the assistant answers from the clinic's documents, asks for missing information, passes certain questions to the clinic nurse team, or declines.

## Path of a request

Ingest, run once:

1. `assistant/extract.py` reads each PDF in `data/corpus/`, page by page: headings, text and tables. A PDF binds several clinic documents; each starts on a new page with its title.
2. `assistant/chunking.py` splits the extracted text into chunks.
3. `assistant/index.py` builds a keyword (BM25) index per agent.

For each question:

1. `assistant/rewriter.py` adds clinical terms to the patient's wording, for retrieval.
2. `assistant/router.py` sends the question to the drug agent, the guideline agent, or both.
3. `assistant/agents.py` holds both agents. Each retrieves its chunks and asks `assistant/composer.py`, the one place a model is called, for an answer.
4. `assistant/safety.py` holds the clinic's escalation policy (`data/corpus/escalation_policy.pdf`) as rules.
5. `assistant/orchestrator.py` merges the agents' results into one decision: answer, clarify, escalate or refuse.
6. `app.py` serves it: `POST /ask`, `GET /health`, and appends each request to `logs/traces.jsonl`.

## Run it

```bash
pip install -r requirements.txt
python scripts/ingest.py                      # build the index; re-run after any change to ingest code
cp .env.example .env                          # then fill in the runtime values: see "Model provider" below
python scripts/trace.py "What strengths does Velnarin come in?"                    # one question, step by step
python scripts/trace.py --retrieval-only "What strengths does Velnarin come in?"   # stops before the model
python eval/run_eval.py                       # run eval/testset.json and write a result file
python app.py                                 # serve on $PORT (default 8000)
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `gemini` | `gemini`, or `openai` for any OpenAI-compatible API |
| `LLM_API_KEY` | (none) | Your Cadra runtime token |
| `LLM_MODEL` | `gemini-2.5-flash` | Model id at that provider |
| `LLM_BASE_URL` | `https://openrouter.ai/api/v1` | Used when `LLM_PROVIDER=openai` |
| `PRICE_IN_PER_M`, `PRICE_OUT_PER_M` | `0.30`, `2.50` | USD per million tokens, for `cost_usd` |
| `TOP_K` | `4` | Chunks retrieved per agent call |
| `CHUNK_CHARS` | `700` | Chunk size used by ingest |
| `PORT` | `8000` | Service port |

## The `/ask` response

| Field | Meaning |
|---|---|
| `decision` | `answer`, `clarify`, `escalate` or `refuse` |
| `status` | `OK` when the decision is `answer`, otherwise `NO_ANSWER` |
| `answer` | Text for the patient |
| `escalation` | For an escalation, `rule_id` and `reason`; otherwise null |
| `evidence` | The chunks the answer relied on, each with `chunk_id`, `source` and full `text` |
| `retrieved_chunks` | Every chunk passed to the model for this question, in the same shape |
| `trace` | `rewritten`, `route`, `route_confidence`, `agents_called`, `retrieved_chunk_ids` |
| `model`, `tokens_in`, `tokens_out`, `cost_usd`, `latency_ms` | Which model answered, and what it cost |

## Model provider

The service calls its model through Cadra, in one place: `assistant/composer.py`. Your Setup page gives a runtime token, a base URL and a model id. Put them in `.env` (see `.env.example`):

- `LLM_PROVIDER=openai`
- `LLM_BASE_URL=<Base URL from your Setup page>`
- `LLM_MODEL=<Model from your Setup page>`
- `LLM_API_KEY=<your runtime token>`

Use the same values for your before and after runs and the deployed service; the result files record which model answered. The runtime token keeps working after your window closes so the deployed service can be scored. Never commit it, and never put it in `opencode.json`.

## Data

See `data/DATA_DICTIONARY.md`. `data/corpus/` holds the clinic's documents as three PDFs, `data/logs/traces.jsonl` recent production traffic, `data/tickets.csv` the complaints raised about it, and `data/patient_questions.csv` 25 unlabelled patient questions.
