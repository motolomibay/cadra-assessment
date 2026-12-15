# Data dictionary

All data comes from the Tarnby Heart & Kidney Clinic deployment of the patient assistant.
Patient details have been removed. Answers are exactly what the assistant returned.

## corpus/ (3 PDF files)
The clinic documents the assistant answers from, as the clinic supplied them:
`medicines_handbook.pdf` (the renal dosing protocol and six medicine monographs),
`clinic_protocols.pdf` (four clinic protocols) and `escalation_policy.pdf`.
These are the only sources the assistant may use.

## logs/traces.jsonl
One JSON object per patient question the assistant handled, oldest first.

| Field | Meaning |
|---|---|
| `trace_id` | Unique id, referenced by tickets |
| `ts` | Time the question arrived (UTC) |
| `question` | The patient's question as typed |
| `rewritten` | The query after the rewriter added clinical terms; used for retrieval |
| `route` | Which specialist agents the router chose: `drug`, `guideline` or `both` |
| `route_confidence` | Router confidence, 0 to 1 |
| `agents_called` | Agents that ran |
| `retrieved_chunk_ids` | Chunks each agent retrieved, in order (`<document>#p<page>-<chunk number>`) |
| `decision` | `answer`, `clarify`, `escalate` or `refuse` |
| `escalation` | For escalations: the policy rule and reason |
| `evidence_chunk_ids` | Chunks the answer cited |
| `answer` | Text returned to the patient |
| `model` | Model that composed the answer |
| `tokens_in`, `tokens_out` | Model token counts |
| `latency_ms` | Time to answer |

## tickets.csv
Complaints raised about assistant answers by patients and clinic staff.

| Column | Meaning |
|---|---|
| `ticket_id` | Ticket reference |
| `raised` | Date raised |
| `raised_by` | patient, nurse, pharmacy or clinical governance |
| `trace_id` | The trace the complaint is about |
| `patient_question` | The question, copied from the trace |
| `assistant_answer` | The answer, copied from the trace |
| `complaint` | What the person raising the ticket said |

## patient_questions.csv
Patient questions collected by the clinic for testing. They are unlabelled. The clinic's written rules do not settle every one of them.

| Column | Meaning |
|---|---|
| `qid` | Question id |
| `question` | The question as a patient would type it |
