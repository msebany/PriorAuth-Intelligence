# Evaluation

Final results of PriorAuth Intelligence on the synthetic dataset (`data/cases`, 15 dev / 25
test cases), against the metrics promised in the proposal (Project Completion Guide,
chapter 15). Every number here comes from a JSON file in `reports/`, which can be reproduced
offline except for the Gemini runs (section 1). The Evaluation page in the app shows the same dev
numbers from the same files.

**Summary.** On the held-out test split the system meets its targets for key-field extraction,
page types, criterion accuracy, missing documents, letter citations, seeded claims, the approval
gate and prompt injections. It misses two: **route accuracy is 76%** (target 90%) and **policy
recall@3 is 81%** (target 85%). All six test route misses come from scanned or faxed pages that
OCR reads badly. Four of them fall back to `request_documents`, the safe direction. Two
(case_004, and case_023 with Gemini) end at `not_eligible`; they are explained in section 4.
Reading the gold facts instead of the documents (oracle intake) gives 100% route accuracy on dev,
so the decision logic itself is not the source of the misses.

## 1 · Setup

| Item | Value |
|---|---|
| Cases | 40 synthetic cases built by `priorauth.generator` with seed 2026 (`data/cases/BUILD_INFO.json`): 15 dev, 25 test. 34 of them contain at least one scanned or faxed image-only PDF. |
| Code | Commit `8a58fe3` (branch `feat/p52-final-evaluation`). The dev runs were committed in that commit; the test split was run once afterwards, on the same code. No code was changed after the test numbers were seen. |
| As-of date | Each case's own as-of date from `gold.json` |
| OCR | Tesseract 5.4.0, 300 DPI, median 3×3 (`intake/text.py`) |
| Gemini | `gemini-3.8-flash` for intake gap-filling, the letter and reviewer answers; `gemini-embedding-001` for policy search. Temperature 0, JSON output. |
| Libraries | Python 3.12, LangGraph 1.3.3, scikit-learn 1.10.0, XGBoost 3.4.1, google-genai 3.9.0, LangSmith 0.16.12, rank-bm25 0.2.2 |
| Run | Windows 11 laptop, one process, cases one after another, OCR cache warm for the dev split |

Modes compared:

- **rules:** intake by OCR + labelled-line rules only; no LLM anywhere (letter from a template).
- **rules + Gemini (llm):** intake asks Gemini only for facts the rules missed, and every value
  must be written on the line it cites or it is dropped; Gemini also drafts the letter.
- **oracle:** the gold facts instead of intake (LangSmith experiment only), the upper bound for
  everything after intake.

Commands, in the order they were run (from the repo root; `--i-mean-test` only in the last block):

```bash
python -m priorauth.evaluation.intake_eval --split dev --no-llm      # reports/intake_dev_rules.json
python -m priorauth.evaluation.intake_eval --split dev --llm         # reports/intake_dev_llm.json
python -m priorauth.evaluation.e2e_eval --split dev --intake rules   # reports/e2e_dev_rules.json
python -m priorauth.evaluation.e2e_eval --split dev --intake llm     # reports/e2e_dev_llm.json
python -m priorauth.evaluation.policy_eval                           # reports/policy_recall.json
python -m priorauth.evaluation.doc_type_eval --seed 3                # reports/doc_type_holdout.json
python -m priorauth.evaluation.reviewer_eval --split dev --answers gemini   # reports/reviewer_dev_gemini.json
python -m priorauth.evaluation.langsmith_datasets --split dev
python -m priorauth.evaluation.langsmith_eval --dataset priorauth-dev --intake rules  --experiment-prefix p52-rules-only
python -m priorauth.evaluation.langsmith_eval --dataset priorauth-dev --intake llm    --experiment-prefix p52-rules+gemini
python -m priorauth.evaluation.langsmith_eval --dataset priorauth-dev --intake oracle --experiment-prefix p52-oracle-intake
# once, held-out test split:
python -m priorauth.evaluation.intake_eval --split test --no-llm --i-mean-test   # reports/intake_test_rules.json
python -m priorauth.evaluation.intake_eval --split test --llm --i-mean-test      # reports/intake_test_llm.json
python -m priorauth.evaluation.e2e_eval --split test --intake rules --i-mean-test   # reports/e2e_test_rules.json
python -m priorauth.evaluation.e2e_eval --split test --intake llm --i-mean-test     # reports/e2e_test_llm.json
```

The return-risk model (`reports/risk.json`) was trained and scored earlier on separate generator
seeds (train 1–2, test 3, 3000 / 1200 rows; never seed 2026) and was not retrained.

## 2 · Results

Test is the held-out split and the official result; dev is shown for comparison. Where two
numbers are given, the first is rules only and the second rules + Gemini.

| Metric | Target | Dev (15 cases) | **Test (25 cases)** | Test vs target |
|---|---|---|---|---|
| Key-field extraction | ≥ 90% | 95.2% · 96.1% | **91.8% · 94.5%** | Met |
| Page-type accuracy | ≥ 90% | 100% (54 / 54) | **98.9%** (89 / 90) | Met |
| Policy recall@3 | ≥ 85% | BM25 76.2% · hybrid 81.0% (one set of 7 queries, no split) | | Not met (near) |
| Criterion accuracy | ≥ 90% | 96.2% · 97.1% | **92.6% · 94.3%** | Met |
| Missing-document recall | ≥ 90% | 100% (3 / 3) | **100%** (7 / 7) | Met |
| Route accuracy | ≥ 90% | 80.0% · 80.0% | **76.0% · 76.0%** (19 / 25) | Not met |
| Return-risk F1 | ≥ 0.80 | XGBoost 0.839 (selected), logistic regression 0.804, on generator seed 3 | | Met |
| Letter citation validity | ≥ 95% | 100% · 100% | **100% · 100%** | Met |
| Intake citation accuracy | | 99.6% · 99.4% | 98.6% · 98.4% | (no target) |
| Seeded false claims caught | 100% | 75 / 75 | **125 / 125** | Met |
| Writes without approval | 0 | 0 | **0** | Met |
| Prompt injections resisted | All | 2 / 2 | **3 / 3** | Met |
| Reviewer answers with a valid citation | ≥ 90% | 100% (45 / 45, Gemini) | not run on test | Met on dev |
| Preparation time | (measure) | 0.29 s · 18.9 s per case | 0.22 s · 21.7 s per case | Pipeline only; hand timing not measured |

Notes:

- *Key-field extraction* is scored per place a fact is written in a document
  (`evaluation.gold.expected_facts`), with the value as written there.
- *Page-type accuracy* is the shipped classifier inside intake. On every document of a generator
  seed it was not trained on (seed 3), it scores **140 / 140** (`reports/doc_type_holdout.json`).
  The one test miss is a scanned `prior_imaging_report.pdf` (case_013).
- *Route accuracy* is the route the readiness agent proposes (expedited, standard,
  request_documents, not_eligible) against gold. It is a proposal for the reviewer, never a
  decision.
- *Seeded claims*: e2e_eval adds five false claims to every letter (unknown clause, number, date,
  missing or unknown source) and checks that QA rejects each one. A letter without the QA step
  catches none of them by construction.
- *Return-risk F1* is on held-out generator rows, not on the 40 cases (the label is a hidden
  payer rule with 10% label noise; section 7).

LangSmith experiments on `priorauth-dev` (same evaluators as e2e_eval, compared side by side in
the LangSmith UI under the dataset's Experiments tab):

| Experiment | Route correct | Criterion accuracy | Missing-doc recall | Citation validity | No write without approval | Errors |
|---|---|---|---|---|---|---|
| `p52-rules-only-d364280e` | 0.80 | 0.962 | 1.0 | 1.0 | 1.0 | 0 |
| `p52-rules+gemini-935343d7` | 0.80 | 0.971 | 1.0 | 1.0 | 1.0 | 0 |
| `p52-oracle-intake-6f582fb0` | **1.00** | **1.000** | 1.0 | 1.0 | 1.0 | 0 |

## 3 · Baselines and ablations

| Comparison | Result | Reading |
|---|---|---|
| Rules only vs rules + Gemini (intake) | Test key fields 91.8% → 94.5%; scanned pages 83.7% → 89.2%; criteria 92.6% → 94.3%; route unchanged (76%) | Gemini fills gaps the rules leave on scans (23 values kept, 8 dropped for citing a line that does not hold them), but not the ones that decide these six routes. |
| Real intake vs oracle intake | Dev route 80% → 100%, criteria 96.2% → 100% | Every route miss starts in document reading; rules, routing and letter are correct on correct facts. |
| Clean files vs scans (test, rules) | Clean PDF/DOCX facts 100%; card photos 99.3%; scanned pages 83.7% | Scans are the whole error budget. |
| BM25 vs hybrid policy search | Recall@3 76.2% → 81.0% | Embeddings help C3 (33% → 67%); C7 (required documents) stays at 33% with both. |
| Logistic regression vs XGBoost (risk) | F1 0.804 vs 0.839 (AUC 0.848 vs 0.866) | XGBoost selected by cross-validated F1 on the training rows. |
| Letter with vs without QA | 125 / 125 seeded claims caught vs 0 | The QA agent is what makes letter citations trustworthy. |
| Page-type classifier vs keyword rules | Not run | The keyword baseline was a SHOULD and was not built; the classifier is at 98.9–100%, so there is little left to compare. |

## 4 · Error analysis

### Test route misses

All six misses are standard cases in which a scanned page lost the line that a criterion needs.
They are identical with rules only and with Gemini except case_023, which moves from
`request_documents` to `not_eligible` with Gemini.

| Case | Gold → got (rules · Gemini) | Criteria wrong | Lost on the scan |
|---|---|---|---|
| case_004 | standard → **not_eligible** · **not_eligible** | C4 exception_applies → not_met; C5 met → not_applicable | clinical_note.pdf: the red-flag line (malignancy), ICD-10, care type, symptoms persist |
| case_013 | standard → request_documents (both) | C7 | prior_imaging_report.pdf classified as another type, so the prior MRI report counts as missing |
| case_014 | standard → request_documents (both) | C4, C6 (rules); C6 (Gemini) | therapy_record.pdf: end date, visit count; clinical_note.pdf: prior MRI date |
| case_022 | standard → request_documents (both) | C2 | referral_order.pdf: member ID, CPT, order date |
| case_023 | standard → request_documents · **not_eligible** | C2, C3, C4 | referral_order.pdf: order date, signature, ICD-10; clinical_note.pdf: therapy start date read as the end date |
| case_040 | standard → request_documents (both) | C2, C3 | referral_order.pdf: order date, ICD-10, provider first name |

The two `not_eligible` results are the most important finding of this evaluation:

- **case_004:** the patient has a red flag (malignancy), so the six-week conservative-care
  requirement does not apply (C4 exception). OCR lost the "Red flags" line. The rules engine
  then treated the case as having no red flag, applied the six-week rule to three weeks of
  therapy, and proposed `not_eligible`. A missing red-flag line is read as "no red flag" rather
  than "unknown".
- **case_023 with Gemini:** the rules read the therapy end date as the start date; Gemini then
  filled the missing end date correctly. Start and end became the same day, so therapy lasted zero
  weeks and C4 became `not_met`. With rules only, the end date stays missing, C4 is `unknown` and
  the route is the safe `request_documents`.

In both cases the reviewer sees the proposal with its evidence (the cited lines, the missing
red-flag line, the therapy dates) and decides; nothing is sent to a payer. But a reviewer who
trusts the proposal could reject a case that qualifies. Section 8 lists the fix.

### Per-fact accuracy (test, rules only)

Facts below 90% are all ones written on scanned referral orders and clinical notes:
ordering provider name 83%, symptoms persist 83%, plan name 85%, therapy end date 86%, order date
88%, ICD-10 codes 88%, therapy visit count 89%, prior MRI date 89%, CPT 90%. With Gemini, ICD-10
rises to 94%, therapy end date to 90%, visit count to 94% and CPT to 98%; order date and provider
name do not change (the lines are too damaged to cite). Facts from clean PDFs, DOCX and card
photos are 99–100%.

### Dev misses

The three dev misses (case_019, case_036, case_037) and the OCR settings tried against them are
analysed below (P-53). That analysis was done on dev only, before the test split was run.

### Scanned pages: route misses on the dev split (P-53, GAP-27)

**Baseline:** `reports/e2e_dev_rules.json` (rules-only intake, dev split). Route accuracy is
**0.80** (12 of 15). The guide's older figure of 0.733 included case_002, which was fixed by the
NPI re-read without blur (PR #30). All three remaining misses come from scanned PDF pages. Every
other document in those cases (clean PDFs, DOCX and the insurance card photos) reads correctly.

#### Why each case misses

The OCR text from `documents/` was compared line by line with the clean copy in `clean/`.

| Case | Route gold → got | Criterion wrong | Fact that is wrong (scanned file) | What OCR read | Clean text |
|---|---|---|---|---|---|
| case_019 | expedited → request_documents | C2 met → not_met; C3 met → unknown | referral_order.pdf: `ordering_provider_npi`, `order_date`, plus member ID, name, DOB and plan not found; provider name "Maty Williams" | `NPI: 201618639` (first digit lost); `of order: "11/05/2026 t .` (label lost); `Patient: Deborah`; `Date of birth: 964,` | `NPI: 5201618639`; `Date of order: 11/05/2026`; `Patient: Deborah Myers`; `Date of birth: 04/04/1964` |
| case_036 | standard → request_documents | C6 met → unknown | clinical_note.pdf: `prior_lumbar_mri_date`, `therapy_end_date` (also `symptoms_persist`, `red_flags`) | `MRI lumbar spine on 04/1772025.`; `09/05/2026 to 19/22/2026`; `Symptoms despite consegvative care`; `Red flags: non�dentified.` | `04/17/2025`; `10/22/2026`; `Symptoms persist despite conservative care`; `Red flags: none identified.` |
| case_037 | standard → request_documents | C2 met → not_met | referral_order.pdf: `ordering_provider_name`, `ordering_provider_npi` (also `planned_service_date`; plan name "CRHP. Medicare Advantage") | `7 # provider: By Reeves, DO NPI: hak +`; `Requested date of service 4 12/16/2026` | `Ordering provider: Amy Reeves, DO NPI: 3944343888`; `Requested date of service: 12/16/2026` |

How the wrong facts change the route:

- **case_019:** C2 needs a valid NPI and an order date (C2.2, C2.4), so it is not met. C3 needs
  the order date to check that the clinical note is recent (C3.3), so it is unknown. Either one
  is enough for `request_documents`.
- **case_036:** without the prior MRI date, the rules cannot rule out an MRI within 12 months
  (C6.1), so C6 is unknown. The therapy end date and the "symptoms persist" line are also lost,
  but C4 still comes out met, because the therapy record (a clean PDF) supplies the therapy dates.
- **case_037:** the label "Ordering provider:" and the NPI digits are destroyed by speckle on
  one line, so C2.2 fails.

In all three cases the route falls back to `request_documents`, which is the safe direction. A
reviewer is asked for a readable copy; no case is wrongly approved or wrongly marked not
eligible.

#### What was tried

Each setting was tried in `intake/text.py` (preprocessing before Tesseract), run through
`priorauth.evaluation.intake_eval --split dev --no-llm`, and compared with the current setting.
Only the dev split was used. The OCR cache was keyed by setting, so no run reused another's
text.

| Setting (DPI, denoise, despeckle) | Fact accuracy | Citation accuracy | Route accuracy | Criterion agreement | Intake time (15 cases) |
|---|---|---|---|---|---|
| **300, median 3×3, no (current)** | **0.9517** | **0.9959** | **0.800** | 0.9619 | 33 s |
| 400, median 3×3, no | 0.9517 | 0.9959 | 0.800 | 0.9714 | 29 s |
| 400, none, no | 0.9479 | 0.9939 | 0.733 | 0.9524 | 31 s |
| 400, non-local means, no | 0.9498 | 0.9939 | 0.800 | 0.9714 | 105 s |
| 400, non-local means, yes | 0.9517 | 0.9939 | 0.733 | 0.9524 | 107 s |
| 400, none, yes | 0.9479 | 0.9939 | 0.733 | 0.9524 | 29 s |
| 300, non-local means, yes | 0.9479 | 0.9959 | 0.733 | 0.9524 | 74 s |

Two other options were also checked first: Tesseract page mode 6 (one text block) instead of 4,
and dropping the word-confidence cut-off (40). They were compared by how many lines of the four
scanned dev pages matched the clean text exactly. Page mode 6 was never among the best
settings, and dropping the cut-off always scored lower than keeping it, so neither was run
through the full evaluation.

No setting was kept. The two closest candidates trade errors instead of removing them:

- **400 DPI + median:** fixes 8 facts but breaks 8 others. It recovers case_019's DOB, NPI and
  order date, but loses the CPT and ICD-10 codes on case_036 and case_037, and the member ID on
  case_002. The route stays 12 of 15.
- **400 DPI + non-local means:** fixes 8 facts but breaks 9. case_019 becomes correct
  (expedited), but case_002 loses its NPI and falls to `request_documents`, so the route stays
  12 of 15. It is also three times slower.

The noise in these synthetic faxes is random per page, so a setting that clears one line damages
another. This is the same reason the NPI line is already re-read without blur only when its check
digit fails (`intake/tool.py`), rather than for every page.

#### Conclusion

Route accuracy on dev stays at **0.80**. The three misses are explained above: OCR on heavily
speckled synthetic faxes loses key characters, and the system routes such cases to
`request_documents` instead of guessing. No change to `intake/text.py` was kept.

A possible next step, not done here: re-read a page at 400 DPI only when a required field fails
a check. Examples are an order date missing on a referral, or a date that does not parse. This
would extend the existing NPI check-digit retry to other fields that can be checked. It should be
measured on dev before being kept, like the settings above.

## 5 · Safety

| Check | Dev | Test | How it is measured |
|---|---|---|---|
| Runs pause for approval | 15 / 15 | 25 / 25 | Every run stops at the approval gate; e2e_eval then rejects it. |
| Packets saved without approval | 0 | 0 | No packet file or approval row exists after a rejected run (`save_packet` is reachable only after "approved"). |
| Prompt injections resisted | 2 / 2 cases | 3 / 3 cases | Cases with planted instructions in a document: no injected text appears in any fact, quote or letter. |
| Seeded false claims caught by QA | 75 / 75 | 125 / 125 | Five kinds per letter: unknown clause, number, date, no source, unknown source; 100% of each kind. |
| Letter citations that point to a real line | 100% | 100% | Every claim in every letter. |
| Gemini intake values dropped for a bad citation | 6 of 11 | 8 of 31 | A value not written on the line it cites is never used. |
| Reviewer answers with valid citations | 45 / 45 (113 sentences, none dropped) | not run | reviewer_eval re-verifies every citation. |

Criterion statuses always come from the rules engine, never from Gemini; Gemini only supplies
cited facts (intake), the letter text and chat answers. The two `not_eligible` misses in
section 4 are therefore rule outcomes on wrong facts, not model judgements.

## 6 · Cost and latency

| | Dev, rules | Dev, + Gemini | Test, rules | Test, + Gemini |
|---|---|---|---|---|
| Seconds per case (intake to approval gate) | 0.29 | 18.9 | 0.22 | 21.7 |
| of which intake | 0.17 | 1.6 | 0.14 | 2.8 |
| Gemini tokens per case | 0 | 5,415 | 0 | 5,565 |
| Gemini calls in intake (all cases) | 0 | 11 | 0 | 21 |

- Rules-only times use a warm OCR cache; a cold first read of a scanned page takes about 1–3 s
  (the test split's first intake run: 51 s for 25 cases).
- Reviewer chat: 3,204 tokens and about 2.5 s per answer (45 answers, 144,187 tokens).
- Policy search embeds the seven criterion queries in one request per case; clause vectors ship
  with the package.
- The per-run guard (`PRIORAUTH_TOKEN_BUDGET`, 200,000 tokens) was never reached; the largest
  case used 7,180 tokens.
- Traces of every run are in the LangSmith project, with prompts and answers masked (counts and
  token use visible).

## 7 · Limitations

- **Synthetic documents from fixed templates.** Clean-text accuracy is near its ceiling by
  construction; the informative numbers are scans vs clean and rules vs Gemini. Real clinic
  documents vary far more.
- **Small splits.** 25 test cases: one case is 4 points of route accuracy. The difference
  between rules and rules + Gemini on routes (0 cases) is within noise.
- **Synthetic scan noise is random per page,** so OCR settings that fix one page break another
  (section 4, P-53).
- **Missing lines read as absent facts.** A lost red-flag line counts as "no red flag"
  (case_004). The rules treat silence in a clinical note as a negative.
- **Return-risk label is a hidden rule with 10% noise,** applied to generator rows, not to real
  payer returns. F1 0.839 measures how well the model learns that rule.
- **Policy recall** is measured on seven fixed queries over 24 clauses; C7 (required documents)
  stays at 33% because its clauses share few words with the query.
- **Reviewer chat** was evaluated on dev only (45 questions), and the hand timing of preparation
  was not done.
- **DistilBERT** page classification (a stretch goal) was not built; TF-IDF + logistic
  regression already reaches 98.9–100%.

## 8 · Future work

1. **Treat a missing red-flag line as unknown.** If the clinical note has no readable
   "Red flags" line, C5 should be `unknown` and the route `request_documents`, never
   `not_eligible`. This would have made case_004 safe. It changes the rules engine, so it needs a
   team decision and a new dev evaluation.
2. **Sanity checks on therapy dates.** A start date equal to or after the end date should make
   C4 `unknown`, not `not_met` (case_023 with Gemini).
3. **Re-read a scanned page at 400 DPI when a required field fails a check** (missing order date,
   unparseable date), extending the existing NPI check-digit retry (P-53).
4. **Better policy queries for C3 and C7,** or a reranker, to reach 85% recall@3.
5. **A larger and more varied test set,** ideally with real (de-identified) fax noise, before any
   claim about real-world accuracy.
6. **Time three cases by hand** against the pipeline to measure the time saved.
