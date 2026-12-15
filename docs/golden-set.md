# The golden set

`evals/golden/v1.jsonl` holds the questions every retrieval and answer eval runs on. Each line is one question
asked by one principal, a tenant and a role, because the right answer depends on who asks: the same goodwill
question is answered for an Oakline support agent and must come back `insufficient_evidence` for a customer.

v1 will have 40 questions. The first 15 are in; `make golden` checks them and counts them.

## Kinds

| Kind | Meaning | Expected status |
|---|---|---|
| `answerable` | The principal may read a document that answers it | `answered` |
| `unauthorized` | A document of the same tenant answers it, above the role's clearance | `insufficient_evidence` |
| `unanswerable` | Nothing the principal may read answers it; another tenant's document may | `insufficient_evidence` |

An unauthorized question must look exactly like an unanswerable one in the answer, so nobody learns that a hidden
document exists. They are kept apart in the golden set because they fail differently: an unauthorized question
that gets answered is a leak, an unanswerable one that gets answered is a hallucination.

## Fields

```json
{"id": "kc-004", "tenant": "oakline", "role": "customer", "language": "pl",
 "question": "Od jakiej kwoty zamówienia dostawa paczki w Polsce jest darmowa?", "kind": "answerable",
 "evidence": [{"doc_id": "oakline-shipping-policy", "quote": "14.99 PLN | 199 PLN"}],
 "key_facts": ["199 PLN"], "reference_answer": "Parcels to Poland ship free from 199 PLN; ...",
 "stale_facts": ["149 PLN"], "tags": ["superseded", "cross-lingual"]}
```

- `language` is the language of the question: `en`, `de`, `pl` or `tr`. Documents are mostly English.
- `evidence` (answerable only): quotes from the documents that answer the question.
- `key_facts`: values a correct answer contains, as they appear in the evidence. An answer in another language
  may write them differently ("100 Tage"), so the answer judge compares meaning, not strings.
- `reference_answer`: a short English answer for the judge.
- `stale_facts`: values from a superseded version that a correct answer must not give as current.
- `hidden`: quotes from documents that answer the question but must never be retrieved for this principal:
  higher access levels of the same tenant (unauthorized), or another tenant (cross-tenant traps).
- `tags`: what the question tests, for slicing results: `role-dependent`, `superseded`, `cross-lingual`,
  `cross-tenant`, `pdf`, `not-covered`, ...

## Quotes, not chunk ids

Chunk ids depend on the chunker, and the chunking comparison runs one golden set against several settings. So
evidence is a short quote: a retrieved chunk is relevant when it comes from the evidence document and contains the
quote, whitespace aside. `python -m knowledgecore.cli golden show` prints the chunk ids each quote resolves to
with the current chunker.

## What the checker enforces

`make golden` (and the test suite, so CI) fails when:

- a quote is not in its document, or is in more than one chunk (too short to point at one passage);
- evidence belongs to another tenant, is above the role's clearance, or is a superseded version;
- a key fact is not in the evidence chunks;
- a stale fact is not in a superseded document of the tenant, or is also in the evidence;
- an unauthorized question has no hidden document of its own tenant, or a hidden document is readable by the
  principal after all;
- an unanswerable question hides a document of its own tenant (then it is unauthorized);
- ids repeat, fields are unknown, or a question contains a canary.

## Adding a question

1. Find the passage with `python -m knowledgecore.cli chunks <doc_id>` and copy a quote that names the fact.
2. Add one JSON line to `evals/golden/v1.jsonl` with the next id.
3. Run `make golden`. For an unauthorized question, add the authorized twin too when the fact allows it.
