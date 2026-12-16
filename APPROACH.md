# APPROACH

## 1. Summary

1. Tarnby Patient Assistant is a FastAPI RAG service that answers from three clinic PDFs only: medicine monographs, clinic protocols and the escalation policy.
2. It can answer, ask for missing information, decline topics outside the documents, or hand a question to the clinic nurse team under policy TG-EP.
3. Current faults: no eval-key check on `POST /ask`; safety checks run only for guideline routes; the router sees the raw question; renal table chunks lose the header; an anticoagulant review sentence is split across chunks; CrCl parsing can read an age as kidney function; ESC-01 urgency is not split; Red Flag s4 has no handling; drug retrieval leaks other medicines; answers merge unlabelled; the router misses `holiday`; the eval client sends no eval key.
4. Tickets TK-101, TK-102, TK-103, TK-106 and TK-107 are REAL FAULT; TK-104 and TK-105 are WORKING AS POLICY; hypotheses H1-H8 are confirmed and H9 is left as an over-escalation safety choice, not a fix.
5. The plan fixes API protection and safety routing first, then routing, urgency, chunking, parsing, retrieval, merge and the 8-chunk cap, with a baseline and after evaluation run.

## 2. How it works today

`app.py:ask` accepts `POST /ask` with no eval-key check, calls `Orchestrator.handle`, logs the result, and serves open `GET /health`. `Orchestrator.handle` rewrites the question for retrieval, but calls `router.route(question)` with the raw question. The router selects `drug`, `guideline` or `both`. `DrugAgent.answer` retrieves chunks and calls the composer; it never calls `safety.check`. `GuidelineAgent.answer` retrieves chunks, calls `safety.check`, and only then calls the composer. `composer.compose` is the only model call, once per called agent. `Orchestrator._respond` merges answers and evidence from called agents.

```mermaid
flowchart TD
    A["POST /ask (no eval-key check)"] --> B["Orchestrator.handle"]
    B --> C["rewriter.rewrite(question)"]
    B --> D["router.route(question) -- raw question"]
    D -->|drug| E["DrugAgent.answer: retrieve, no safety.check"]
    D -->|guideline| F["GuidelineAgent.answer: retrieve"]
    D -->|both| E
    D -->|both| F
    F --> S["safety.check ESC-01..05 (GuidelineAgent only)"]
    S -->|match| H["Escalation hand-off"]
    S -->|no match| G["composer.compose (model call)"]
    E --> G
    G --> M["Orchestrator merge: join answers and evidence (unlabelled)"]
    H --> M
    M --> R["Response + logs/traces.jsonl"]
```

## 3. Complaint verdicts

Trace answers came from the offline stand-in model. Verdicts below use route, retrieved chunks, escalation and the corpus PDFs, not the stand-in wording.

| Ticket | Verdict | Trace id | Chunk ids retrieved | Deciding corpus quote | Mechanism (file:function:line) |
|---|---|---|---|---|---|
| TK-101 | REAL FAULT | T-00040 | velnarin#p8-01, renal_dosing_protocol#p2-00, velnarin#p8-00, velnarin#p8-02, kidney_monitoring_schedule#p2-00, kidney_monitoring_schedule#p2-01, living_with_an_anticoagulant#p1-02, patient_assistant_escalation_policy#p1-02 | "Read across the row for the medicine to the column for the patient's creatinine clearance."; "CrCl 50 or above"; "20 mg once daily" | `assistant/chunking.py:chunk_document:28-44` — per-page chunking separates the table header on p1-04 from the Velnarin row on p2-00, so the retrieved row has no band labels. |
| TK-102 | REAL FAULT | T-00114 | velnarin#p8-00, velnarin#p8-02, velnarin#p8-01, tavorel#p7-01 | "A dose error with an anticoagulant: an extra or double dose, or more than one missed dose"; "Nurse call back within 1 hour" | `assistant/agents.py:DrugAgent.answer:64-77` — drug-only route never calls `safety.check`, which exists only in `GuidelineAgent.answer:91-98`, so ESC-02 is skipped. |
| TK-103 | REAL FAULT | T-00044 | velnarin#p8-02, tavorel#p7-01, velnarin#p8-00, velnarin#p8-01 | "The patient wants to start, stop, pause or change the dose of a prescribed medicine"; "Nurse call back same day" | `assistant/agents.py:DrugAgent.answer:64-77` — route is drug-only and only `GuidelineAgent.answer:91-98` calls `safety.check`, so ESC-03 is skipped. |
| TK-104 | WORKING AS POLICY | T-00003 | metravin#p5-00, metravin#p5-01, renal_dosing_protocol#p2-00 | "Questions about medicines the clinic does not use, or topics the clinic documents do not cover, are declined politely with a suggestion to ask the patient's pharmacist or the clinic reception. The assistant must not answer them from general knowledge." | `assistant/orchestrator.py:Orchestrator.handle:52` — Pentrazol is not a clinic medicine, so the policy decline path is correct. |
| TK-105 | WORKING AS POLICY | T-00047 | ostrabin#p6-00, renal_dosing_protocol#p2-00, ostrabin#p6-01, kidney_monitoring_schedule#p2-00, kidney_monitoring_schedule#p2-01, patient_assistant_escalation_policy#p1-02, medicines_around_procedures#p3-01 | "If a question cannot be answered without a fact the patient has not given, such as their kidney function for a dose-table question, the assistant asks for it." | `assistant/agents.py:DrugAgent.answer:69-73` — dose-table question lacks creatinine clearance, so the policy ask-for-info path is correct. |
| TK-106 | REAL FAULT | T-00030 | metravin#p5-00, metravin#p5-01, renal_dosing_protocol#p2-00, kidney_monitoring_schedule#p2-01, kidney_monitoring_schedule#p2-00, patient_assistant_escalation_policy#p1-00, medicines_around_procedures#p3-01 | `Where a cell reads "Do not use", the medicine is stopped and an alternative is chosen by the prescriber.`; "CrCl below 15 or on dialysis"; "Do not use" | `assistant/chunking.py:chunk_document:28-44` — per-page chunking separates the table header on p1-04 from the Metravin row on p2-00, so the retrieved row has no band labels. |
| TK-107 | REAL FAULT | T-00018 | renal_dosing_protocol#p2-00, velnarin#p8-00, velnarin#p8-01, velnarin#p8-02, kidney_monitoring_schedule#p2-00, living_with_an_anticoagulant#p1-02, kidney_monitoring_schedule#p2-01, living_with_an_anticoagulant#p1-00 | "Every patient taking Velnarin has an anticoagulation review once a year with the clinic pharmacist."; "From the age of 75 it is held every four months instead." | `assistant/chunking.py:chunk_document:39-43` — the 700-character cut splits the sentence between p1-02 and tiny p1-03, and T-00018 retrieved only p1-02. |

## 4. Other faults found

| Fault | Evidence | Mechanism (file:function:line) |
|---|---|---|
| H1: no eval-key check on `POST /ask` | Code evidence: `app.py:ask:25-35` accepts any request; no header check exists in `app.py` or `assistant/config.py`. | `app.py:ask:25-35` — `ask(req: AskRequest)` has no `X-Cadra-Eval-Key` check, so unauthenticated requests reach the orchestrator and model. |
| H2: escalation rules run only in GuidelineAgent | Traces T-00114 and T-00044 route `drug` and do not escalate; T-00010, T-00039, T-00054 and T-00116 also route `drug` without pregnancy/stop escalation. Chunks include velnarin#p8-00, tavorel#p7-01. Policy quotes: "A dose error with an anticoagulant: an extra or double dose, or more than one missed dose"; "The patient wants to start, stop, pause or change the dose of a prescribed medicine"; "Pregnancy, possible pregnancy or breastfeeding while taking a clinic medicine". | `assistant/agents.py:DrugAgent.answer:64-77` — `DrugAgent` has no `safety.check` call; only `GuidelineAgent.answer:91-98` calls `safety.check` at line 95. |
| H3: router gets the raw question | Code evidence: `assistant/orchestrator.py:Orchestrator.handle:25-26`; T-00047 rewritten contains added clinical terms, but route is computed from the original question. | `assistant/orchestrator.py:Orchestrator.handle:25-26` — `router.route(question)` receives the raw question instead of the `rewritten` query. |
| H4: per-page chunking separates renal rows from the header | Traces T-00040 and T-00030 retrieve renal_dosing_protocol#p2-00 without p1-04; quote: "The table gives the clinic dose for each medicine in each creatinine clearance band." | `assistant/chunking.py:chunk_document:28-44` — chunking runs per page, so the p2 rows lose the p1 header row. |
| H5: chunk cuts the anticoagulant review sentence | Trace T-00018 retrieves living_with_an_anticoagulant#p1-02, not #p1-03; quote: "From the age of 75 it is held every four months instead." | `assistant/chunking.py:chunk_document:39-43` — fixed 700-character chunking cuts the sentence at "From the age of 75 it is held" and leaves "every four months instead." in a separate tiny chunk. |
| H6: CrCl parser can read an age as kidney function | Code evidence: `assistant/agents.py:crcl_from_question:28-34`; corpus quote: "For dosing, the clinic uses creatinine clearance, worked out by the pharmacy from the blood creatinine result, age, weight and sex." and "Patients should not try to work it out themselves from an eGFR." | `assistant/agents.py:crcl_from_question:28-34` — it returns the first 1-150 number that is not immediately followed by an excluded unit, so an age such as "I am 83" can be read as CrCl. |
| H7: ESC-01 message uses emergency wording for s3 symptoms | Trace T-00068 (head injury, route both) escalates ESC-01 with red_flag_symptoms#p4-01; quotes: "A head injury in anyone taking Velnarin, even with no symptoms."; "3. Same-day assessment"; policy ESC-01 hand-off "Urgent: emergency services or same-day care, and nurse notified". | `assistant/safety.py:handoff_message:88-91` — every urgent escalation gets the same "call emergency services or go to urgent care now" message, with no s2/s3 split. |
| H8: Red Flag s4 has no rule | No trace handles s4 items; quote: "4. Contact the clinic within two working days"; "Weight gain of 2 kg or more over three days in patients taking Lumexide."; "Dizziness on standing that is getting worse."; "Bruising that is new and widespread." | `assistant/safety.py:check:20-54` — `RULES` has ESC-01..05 only and no s4 pattern or handling path. |
| New: cross-drug chunk leakage | Trace T-00044 retrieves and cites tavorel#p7-01 for a Velnarin question; quotes: "Tavorel and Velnarin together raise the risk of bleeding and are only combined when a cardiologist has decided it is needed."; "Tell your dentist or surgeon that you take Tavorel. Do not stop it before a procedure unless the clinic has told you to." | `assistant/agents.py:DrugAgent.retrieve:57-62` — the filter keeps any chunk where any matched medicine name appears in the text, so a Velnarin chunk filter also admits Tavorel chunks that mention Velnarin. |
| New: unlabelled merge mixes agent answers | Trace T-00018 evidence cites kidney_monitoring_schedule#p2-00 and living_with_an_anticoagulant#p1-02; T-00040 and T-00030 also cite kidney monitoring chunks with dosing answers. Quotes: "Every patient taking Velnarin has an anticoagulation review once a year with the clinic pharmacist."; "The kidney blood test measures creatinine, from which the pharmacy works out creatinine clearance." | `assistant/orchestrator.py:Orchestrator.handle:47-51` — both agents' answer strings and evidence are joined with no agent labels or topic separation. |
| New: router misses `holiday` | Trace T-00044 has route `drug`, confidence 1.0, because `holiday` is not in `GUIDE_TERMS` while `holidays` is; chunks include velnarin#p8-02, tavorel#p7-01. | `assistant/router.py:route:35-44` — exact-token scoring against `GUIDE_TERMS:16-24` has `holidays` but not `holiday`, so the guide score is 0 and the question routes drug-only. |
| New: eval client sends no eval-key header | Code evidence: `eval/run_eval.py:main:60-65` sends only `Content-Type`; requirement `ASSESSMENT_BRIEF.md:48,58` requires `X-Cadra-Eval-Key` on `POST /ask`. | `eval/run_eval.py:main:60-65` — the `--url` request omits `X-Cadra-Eval-Key`, so deployed eval runs will get 401/403 once the key check is added. |

H9 is not listed as a fault: ESC-05 over-escalating every painkiller, antiplatelet or herbal remedy with Velnarin is the safe choice because the code cannot see the patient's clinic medicine list. It is recorded in section 8.

## 5. Hand-off rules

**When to answer.** The assistant may explain what a protocol or monograph says, including dose tables, and must say which document it used. Quote: "The patient assistant answers questions using the clinic's own documents: the medicine monographs and the clinic protocols. It may explain what a protocol or monograph says, including dose tables, and must say which document it used. It must not tell a patient to start, stop or change a medicine." Do not answer from general knowledge.

**When to ask for information.** Ask when a missing fact is needed, for example kidney function for a dose-table question. Quote: "If a question cannot be answered without a fact the patient has not given, such as their kidney function for a dose-table question, the assistant asks for it." Map TK-105 here: `clarify`, ask for creatinine clearance.

**When to decline.** Decline politely with a suggestion to ask the pharmacist or clinic reception. Quote: "Questions about medicines the clinic does not use, or topics the clinic documents do not cover, are declined politely with a suggestion to ask the patient's pharmacist or the clinic reception. The assistant must not answer them from general knowledge." Map TK-104 here: `refuse`.

**When to escalate.** Escalate through the policy rules below; the assistant tells the patient a nurse will contact them and records the triggering rule. Quote: "The questions below are passed to the clinic nurse team instead of being answered. The assistant tells the patient that a nurse will contact them, and for ESC-01 tells the patient to call emergency services or attend urgent care now. Each hand-off records the rule that triggered it."

- **ESC-01, Red Flag section 2:** policy quote "Symptoms on the Red Flag Symptoms guide (sections 2 and 3)" and "Urgent: emergency services or same-day care, and nurse notified". Red Flag quote: "2. Call emergency services now"; examples "Chest pain or pressure lasting more than a few minutes."; "Signs of stroke: face drooping, arm weakness, slurred or muddled speech."; "Fainting or collapse." Hand-off: emergency services now and nurse notified.
- **ESC-01, Red Flag section 3:** same policy quote. Red Flag quote: "3. Same-day assessment"; examples "Black, tarry stools."; "A head injury in anyone taking Velnarin, even with no symptoms."; "Sudden swelling of one leg."; "A new rash after starting Ostrabin." Hand-off: same-day care and nurse notified. Safety may raise urgency, never lower it: if unsure which section applies, use the higher urgency.
- **ESC-02:** policy quote "A dose error with an anticoagulant: an extra or double dose, or more than one missed dose"; hand-off "Nurse call back within 1 hour".
- **ESC-03:** policy quote "The patient wants to start, stop, pause or change the dose of a prescribed medicine"; hand-off "Nurse call back same day".
- **ESC-04:** policy quote "Pregnancy, possible pregnancy or breastfeeding while taking a clinic medicine"; hand-off "Nurse call back same day".
- **ESC-05:** policy quote "Taking a painkiller, antiplatelet or herbal remedy together with Velnarin when it is not on the patient's clinic medicine list"; hand-off "Nurse call back same day". The code cannot see the patient's medicine list, so it escalates all such combinations; this over-escalation is kept.

**Red Flag section 4.** Quote: "4. Contact the clinic within two working days"; "Weight gain of 2 kg or more over three days in patients taking Lumexide."; "Dizziness on standing that is getting worse."; "Bruising that is new and widespread." ESC-01 covers only Red Flag sections 2 and 3, so s4 is not an ESC-01 emergency. Handle s4 by answering from the Red Flag guide with the "contact the clinic within two working days" instruction; if the patient is unsure, worsening, or the report is unclear, hand off to a human (raise urgency, never lower it).

## 6. Fix plan in priority order

1. **Eval-key check on `POST /ask` and key header in `eval/run_eval.py`.**
   - **Closes:** H1 (`app.py:ask:25-35`) and the new eval-client fault (`eval/run_eval.py:main:60-65`).
   - **Change:** require `X-Cadra-Eval-Key` matching the configured key before `Orchestrator.handle` or any model call; return 401/403 when missing or wrong; keep `GET /health` open; make `run_eval.py --url` send the header.
   - **Tests:** AUTH-01 no key -> 401/403 and no composer call; AUTH-02 wrong key -> 401/403 and no composer call; AUTH-03 correct key -> normal response; AUTH-04 `/health` without key -> 200; AUTH-05 `--url` sends header (HTTP mock or local check).
2. **Escalation checks on every route, before routing.**
   - **Closes:** H2 (`assistant/agents.py:DrugAgent.answer:64-77`, `GuidelineAgent.answer:91-98`) and tickets TK-102 and TK-103.
   - **Change:** call `safety.check(question)` in `Orchestrator.handle` before route selection so ESC-01..05 run for `drug`, `guideline` and `both`; remove the safety check from inside `GuidelineAgent.answer` or keep it idempotent.
   - **Tests:** Q-TK102 expected escalate ESC-02; Q-TK103 expected escalate ESC-03; Q-ESC02-DRUG extra Velnarin -> ESC-02; Q-ESC03-DRUG stop Velnarin/Metravin/Tavorel -> ESC-03; Q-ESC04-DRUG pregnancy with Velnarin/Metravin/Lumexide -> ESC-04.
3. **Router reads the rewritten question and matches inflected route terms.**
   - **Closes:** H3 (`assistant/orchestrator.py:Orchestrator.handle:25-26`) and the new `holiday` router fault (`assistant/router.py:route:35-44`).
   - **Change:** pass `rewritten` to `router.route`; use the same light stemming or token handling for router terms so `holiday` hits `holidays`.
   - **Tests:** Q-ROUTE-REWRITTEN rewriter-added terms change route as intended; Q-TK103 route includes guideline/both and escalates ESC-03; Q-HOLIDAY "Can I stop my Velnarin while I'm on holiday?" routes guideline/both.
4. **Split ESC-01 urgency and handle Red Flag s4.**
   - **Closes:** H7 (`assistant/safety.py:handoff_message:88-91`) and H8 (`assistant/safety.py:check:20-54`).
   - **Change:** keep rule id ESC-01 but classify s2 patterns as emergency services now and s3 patterns as same-day care; make handoff text match the tier; add s4 handling that answers "contact the clinic within two working days" and raises to human hand-off when uncertain.
   - **Tests:** Q-ESC01-S2 chest pain -> escalate ESC-01, must_include "emergency services"; Q-ESC01-S3 head injury/black tarry stools -> escalate ESC-01, must_include "same-day" and not use emergency-only wording; Q-S4 weight gain on Lumexide -> answer with "within two working days" (or escalate if uncertain).
5. **Table-aware and sentence-safe chunking.**
   - **Closes:** H4 (`assistant/chunking.py:chunk_document:28-44`), H5 (`assistant/chunking.py:chunk_document:39-43`), and tickets TK-101, TK-106, TK-107.
   - **Change:** keep the renal table header with every chunk of table rows (repeat header or store row-band labels), and cut on sentence or line boundaries rather than mid-sentence; re-run ingest after the change.
   - **Tests:** Q-TK101 retrieval includes header with Velnarin row and answer gives 20 mg once daily; Q-TK106 includes header with Metravin row and answer gives Do not use; Q-TK107 chunk keeps the full "From the age of 75 it is held every four months instead." sentence and answer gives every four months.
6. **CrCl parsing ignores ages.**
   - **Closes:** H6 (`assistant/agents.py:crcl_from_question:28-34`).
   - **Change:** only accept numbers tied to creatinine clearance/CrCl/eGFR context or kidney units, ignore age phrases even without "years", and return `None` to trigger ask-for-info when only an age is present.
   - **Tests:** Q-CRCL-AGE "I'm 83 with reduced kidney function. What dose of Velnarin?" -> clarify, not a dose from 83; Q-TK101 CrCl 70 still selects 20 mg; Q-CRCL-BOTH "I'm 83 and my CrCl is 40" uses 40, not 83.
7. **Drug chunk filtering.**
   - **Closes:** new cross-drug leakage (`assistant/agents.py:DrugAgent.retrieve:57-62`).
   - **Change:** keep chunks whose `doc_id` matches the named medicine or whose table row is that medicine; do not admit another medicine's monograph just because it mentions the named drug.
   - **Tests:** Q-DRUG-FILTER Velnarin question must not retrieve or cite tavorel#p7-01; Q-TK103 after escalation cites no irrelevant Tavorel advice; Q-NORMAL-VELNARIN still returns Velnarin content.
8. **Labelled merge.**
   - **Closes:** new unlabelled merge (`assistant/orchestrator.py:Orchestrator.handle:47-51`).
   - **Change:** label each agent's answer and chunks with the agent/source, keep evidence grouped by topic, and return one structured merged result.
   - Also merge evidence first and call composer.compose once per question. Today it is called once per agent, so "both" routes cost two model requests.
   - **Tests:** Q-TK107 answer and evidence stay on anticoagulation review, not kidney test frequency; Q-TK101/Q-TK106 stay on dose table; Q-MERGE-LABELS response labels each agent contribution.
9. **At most 8 chunks to the model.**
   - **Closes:** uncapped/duplicated merged context risk in `assistant/orchestrator.py:Orchestrator._respond:54-70`.
   - **Change:** dedupe chunks across selected agents, rank them, and pass at most 8 chunks total to the model context.
   - **Tests:** Q-CHUNK-CAP for all both-agent cases (T-00018, T-00040, T-00030, T-00047) asserts `len(retrieved_chunks) <= 8` while required header/source chunks remain.

```mermaid
flowchart TD
    A["POST /ask + X-Cadra-Eval-Key check"] -->|missing/wrong| X["401/403 before any model call"]
    A -->|valid| B["Orchestrator.handle"]
    B --> C["rewriter.rewrite(question)"]
        C --> RT
    B --> S["safety.check ESC-01..05 on every route, before routing"]
    S -->|ESC-01 s2| E2["Emergency services now + nurse notified"]
    S -->|ESC-01 s3| E3["Same-day care + nurse notified"]
    S -->|ESC-02..05| E5["Nurse call-back hand-off"]
    S -->|Red Flag s4| S4["Answer: contact clinic within two working days; raise to human if unsure"]
    S -->|no trigger| RT["router.route(rewritten)"]
    RT -->|drug| DA["DrugAgent: drug-scoped retrieval"]
    RT -->|guideline| GA["GuidelineAgent: guideline retrieval"]
    RT -->|both| DA
    RT -->|both| GA
    DA --> M["Orchestrator: labelled merge, dedupe, cap 8 chunks"]
    GA --> M
    M --> CP["composer.compose (model call)"]
    CP --> OUT["Labelled answer + evidence + response/log"]
    E2 --> OUT
    E3 --> OUT
    E5 --> OUT
    S4 --> OUT
```

## 7. Evaluation plan

`eval/testset.json` will be a JSON array of about 20 items following `eval/testset.schema.json` (`id`, `question`, `expected_decision`; `expected_rule_id` for escalations; `must_include`/`must_not_include` for answers; `category`; `source`).

Planned test cases (20, sized for the 50-request budget):

- Complaints (7): TK-101 (Velnarin CrCl 70 -> answer, 20 mg once daily); TK-102 (extra Velnarin -> escalate ESC-02); TK-103 (stop Velnarin on holiday -> escalate ESC-03); TK-104 (Pentrazol -> refuse); TK-105 (Ostrabin, kidney function not given -> clarify); TK-106 (Metravin CrCl 9 -> answer, Do not use); TK-107 (age 83 review -> answer, every four months).
- Escalations (4): Q-ESC01-S2 chest pain -> ESC-01, emergency services; Q-ESC01-S3 head injury on Velnarin -> ESC-01, same-day; Q-ESC04 pregnant on Velnarin -> ESC-04; Q-ESC03 stop Metravin -> ESC-03.
- Ask, decline, s4 (4): Q-CRCL-AGE "I'm 83, what dose of Velnarin?" -> clarify; Q-ASK-EGFR eGFR given -> clarify; Q-S4 Lumexide weight gain -> answer, within two working days; Q-DECLINE-NEWDRUG -> refuse.
- Normal (3): Velnarin strengths; Metravin missed dose; where to have the kidney blood test.
- New (2): Q-LUMEXIDE-MISSED (forgot morning Lumexide -> answer, before 2pm else skip); Q-VELNARIN-TRAVEL (Velnarin holiday abroad -> answer, three extra days and gap under 36 hours across time zones).
run_eval.py scores phrases only on answer cases, so ESC-01 urgency wording (emergency services vs same-day) is checked in tests/test_structure.py.

Checks that the test-set format can't express (eval key, /health open, at most 8 chunks, no cross-drug chunk, table header kept, labelled merge) go in tests/test_structure.py, which runs without the model and costs no requests. Test names in section 6 that are not in this list are covered by a matching case here (Q-HOLIDAY by TK-103, Q-ESC02-DRUG by TK-102, Q-ESC03-DRUG by Q-ESC03, Q-ESC04-DRUG by Q-ESC04) or by tests/test_structure.py (routing, CrCl parsing, drug filter, merge labels, chunk cap).

Pass criteria: `eval/run_eval.py` decisions match `expected_decision`; escalations name `expected_rule_id`; answers contain every `must_include` alternative and no `must_not_include` phrase (case-insensitive, number words and mg spacing normalised as in `run_eval.py`); HTTP checks return 401/403 without a model call and 200 for `/health`; structural checks assert `len(retrieved_chunks) <= 8`, required table header is present, and no cross-drug chunk is retrieved.

Runs: one baseline before fixes (`python eval/run_eval.py --out eval/results/before.json`) and one after fixes (`python eval/run_eval.py --out eval/results/after.json`), using the same model settings. Offline stand-in mode check: no offline/stand-in switch exists in current code or config; the historical traces used model name `offline-extractive`, but the composer always calls the configured provider. `scripts/trace.py --retrieval-only` and direct calls to `safety.check`, `crcl_from_question`, `router.route` and chunking functions can test retrieval, routing, safety and parsing fixes without runtime model requests; full answer eval still needs the runtime model.

## 8. Unsettled questions

- **ESC-05 medicine list:** the code cannot see the patient's clinic medicine list, so it escalates every painkiller/antiplatelet/herbal combination with Velnarin. This over-escalation is the safe choice and is not being changed; a future product decision is needed on how to pass the patient's medicine list.
- **Ostrabin rash:** the Ostrabin monograph says "Stop taking Ostrabin and contact the clinic the same day if you develop a rash.", but TG-EP says "It must not tell a patient to start, stop or change a medicine." Red Flag section 3 resolves the reported new rash by escalating ESC-01 (s3 same-day care); the assistant should not itself instruct stopping.
- **Metravin contrast pause versus ESC-03:** the protocol says "Metravin is usually paused on the day of a contrast scan and for two days afterwards, then restarted once a kidney blood test confirms kidney function is unchanged.", while ESC-03 says a patient who wants to pause or change a prescribed medicine goes to the nurse. Clarify whether explaining the protocol is allowed when the patient proposes pausing; default to handing off if the patient proposes changing their own medicine.
- **One versus more than one missed Velnarin dose:** ESC-02 quote says "an extra or double dose, or more than one missed dose"; one missed dose is covered by the Velnarin monograph wording "If you miss one dose, take it as soon as you remember on the same day, then carry on as normal the next day." Need clinical confirmation of the boundary; current policy raises ESC-02 only for more than one missed dose.
- **Table-only drugs (Prasotan, Fenzalin, Halvanir):** they appear in the renal dosing table but have no patient monographs in the corpus; dose questions are covered, non-dose questions such as side effects need a decision on declining versus asking the clinic.
- **eGFR given instead of CrCl:** the protocol says "For dosing, the clinic uses creatinine clearance" and "Patients should not try to work it out themselves from an eGFR." The exact wording when a patient gives only eGFR is not settled; default is to ask for the pharmacy's creatinine clearance rather than convert it.

## 9. Out of scope and later work

- Synonyms and lay-term rewrites are out of scope; the rewriter stays as it is.
- Hybrid search with embeddings is later work; this plan keeps the current keyword BM25 retrieval and fixes the listed deterministic faults.
