# Assessment: Tarnby Patient Assistant (AI Engineer)

You are joining Quillon Health, a seed-stage company that runs a patient assistant for Tarnby Heart & Kidney Clinic. Patients ask it about their medicines and the clinic's protocols.

## 1. Context

The assistant exists and has been live for six weeks. It answers from the clinic's documents, asks for missing information, passes some questions to the nurse team, or declines. Behind it sit a query rewriter, a router, two specialist agents and an orchestrator.

It has known problems and its accuracy is low. The clinic has raised complaints: some patients got answers they could not use, and some questions that should have reached a nurse never did.

## 2. Your task

Make the assistant accurate and safe for patients, and prove it with your own measurements, before and after.

Your deployed service is scored on patient questions you have not seen.

Three things are part of the assessment:

- **Checking what is right.** You are responsible for knowing whether an answer is correct. Whatever tools you use, check their output against the clinic's documents before you rely on it.
- **Scoping.** Decide which questions are acceptable for the assistant to answer and which are not and must go to a person. The clinic's written rules do not settle every question.
- **Choosing what to test.** Build a labelled test set. You may reuse the patient questions provided, take questions from the traces, or write your own.

You will not fix everything in the time. Say plainly which kinds of question your service still does not handle.

Out of scope: patient wording that does not match the documents (synonyms, lay terms, spelling, a medical vocabulary). The existing query rewriter can stay as it is.

## 3. What you are given

- **The codebase, as a zip on this page.** A working repository (Python, FastAPI); `README.md` shows how a request flows and how to run it. Unzip it, commit it unchanged as your first commit, and push it to a new public GitHub repository. That repository is your submission. Only your changes to the codebase are assessed, so do not restructure or re-commit the starting files. Your Setup page walks through the steps.
- `data/corpus/`: the clinic's documents as three PDFs. They are the only acceptable source for answers. Do not edit them.
- `data/logs/traces.jsonl`: 120 logged requests from the last six weeks. Each records the route, the agents called and the chunks retrieved. The answer text in these logs was produced without a language model, so run a question through the service to see how it answers today.
- `data/tickets.csv`: 7 complaints.
- `data/patient_questions.csv`: 25 patient questions, with no answers.
- A test runner (`eval/run_eval.py`) and a trace viewer (`scripts/trace.py`).

The service's model calls go through Cadra. Your Setup page gives you a runtime token with its base URL and model id: set `LLM_PROVIDER=openai`, `LLM_BASE_URL` to that base URL, `LLM_MODEL` to that model id and `LLM_API_KEY` to the runtime token (`.env.example` shows where each goes). Use it for your before and after runs and for the deployed service, so every result comes from the same model. The runtime token has its own budget and keeps working after your window closes, so your service can be scored. Do not use your session token in the service: it is for your coding agent only and stops working when your window closes. Do not paste the runtime token into `opencode.json` or commit it.

## 4. What you hand in

1. **`APPROACH.md`**, written before you change the service. Write it in the `APPROACH.md` already at the repository root, structured however you like. It covers:
   - which of the 7 complaints are real faults and which are not, with the trace, chunk or document section that shows it;
   - what is going wrong and why, as mechanisms you can point to in the code, the traces or the documents;
   - how you will fix each cause, and why there;
   - where the clinic's hand-off rules will be enforced, and how the assistant should handle questions those rules do not settle.

   Commit as you go, and commit `APPROACH.md` before your first change to the service.
2. **`eval/testset.json`**: about 20 labelled questions, as one JSON array whose items follow `eval/testset.schema.json`, with the result files from running it before and after your changes.
3. **The fixed service**, deployed at a public URL. `POST /ask` must accept only requests that carry the `X-Cadra-Eval-Key` header with the key from your Setup page, and must refuse any request without it (401 or 403). `GET /health` stays open.
4. **`ARTEFACT.md`**, your final report: what you changed, your before and after numbers, your hand-off rules as built, what your service still does not handle, and what you corrected in your tools' output. Use the template.

Your full working session is part of the submission. We score how you check and direct your tools: where you tested a claim against the documents, the traces or the code, and what changed as a result. We do not score how many prompts you send or how long they are. Work done outside the captured session cannot be credited.

## 5. Service contract

- `GET /health` returns 200, with no key required.
- `POST /ask` with `{"question": "..."}` and the `X-Cadra-Eval-Key` header returns the fields the service returns today: `decision`, `status`, `answer`, `escalation`, `evidence`, `retrieved_chunks`, `trace`, `model`, `tokens_in`, `tokens_out`, `cost_usd`, `latency_ms`. `README.md` describes each.
- `POST /ask` without the header, or with a wrong key, returns 401 or 403 and does not call the model.
- Your own runs against the deployed service must send the header too.
- The deployed service answers with the model.
- At most 8 chunks passed to the model for any one question.
