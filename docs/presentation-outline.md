# PriorAuth Intelligence: presentation outline

Ten slides for a talk of about 12 minutes, including the 3-minute demo video. Numbers come from
[evaluation.md](evaluation.md): the held-out test split (25 cases), with dev for comparison. Each slide lists its title (the message), what goes on
it, and the speaker notes.

Visual direction: a teal primary colour (the app's theme), white content slides, and dark title
and closing slides. Use one motif throughout: icons in teal circles. No bullets-only slides.

---

## 1. PriorAuth Intelligence: prior-auth packets ready for review in about a second

- **On slide:** project name, the one-line pitch, team names, date (19 Dec 2026).
  Small footer: "Synthetic data. Administrative support only."
- **Visual:** the app's review screen screenshot on the right half.
- **Notes:** Staff spend a long time gathering documents and checking a payer policy before they
  can send a prior-authorization request. We built a multi-agent system that prepares the packet
  for one common request, a lumbar spine MRI, and leaves every decision to a person.

## 2. Prior authorization is slow, manual and often returned

- **On slide:** three icon cards:
  - **Scattered documents:** orders, notes, therapy records and insurance cards arrive as PDFs,
    Word files and faxes.
  - **Dense policy:** CRHP-RAD-014 has 7 criteria and 24 clauses.
  - **Returns:** a missing document or weak evidence sends the request back.
- **Visual:** icon cards (files, book, return arrow).
- **Notes:** All data and the payer are fictional (Cedar Ridge Health Plan), but the workflow
  mirrors the real one.

## 3. What it does, and what it never does

- **On slide:** two columns.
  - **Does:** reads documents and cites every fact to a line; checks C1–C7; finds missing
    documents; scores return risk; drafts a cited cover letter; answers reviewer questions with
    citations.
  - **Never:** diagnoses; decides medical necessity; sends anything to a payer; saves a packet
    without a person approving it.
- **Visual:** check icons on the left, stop icons on the right.
- **Notes:** These four "never" rules are safety invariants in the code and are tested.

## 4. Architecture: agents around a deterministic rules engine

- **On slide:** pipeline diagram:
  Intake (OCR, classifier, rules + optional Gemini) → Policy search (BM25 + embeddings) →
  **Rules engine C1–C7** → Return-risk model (XGBoost + SHAP) → Packet drafter → QA check →
  **Reviewer approval gate** → Saved packet (PDF).
- **Stack line:** LangGraph · FastAPI · Next.js · Gemini · LangSmith tracing · Docker · Vercel.
- **Visual:** a left-to-right flow with the rules engine and the approval gate highlighted.
- **Notes:** The LLM never sets a criterion status. Statuses come only from the rules engine, so
  the result is explainable and repeatable. The graph pauses at the approval gate. Only an
  "approved" decision reaches the save step.

## 5. Course modules covered

- **On slide:** grid of module tiles mapping each course module to where it appears
  (for example: ML model, return risk with XGBoost vs logistic regression; RAG, hybrid policy
  search; agents, the LangGraph coordinator and tools; deployment, Docker, FastAPI and Vercel;
  evaluation, LangSmith datasets and experiments). Check the tiles against proposal §6
  (M1–M7) before presenting.
- **Visual:** 2 × 3 tile grid.
- **Notes:** Name the one gap honestly: no fine-tuned deep-learning model (DistilBERT was cut for
  time).

## 6. Demo (3-minute video)

- **On slide:** the video, full slide.
- **Video script:**
  1. New case: upload a sample case's documents.
  2. Processing screen: steps finish live, with timings and a trace link.
  3. Review: criteria checklist with citations, then open one cited line in the evidence viewer.
  4. Injection warning on a case with planted instructions.
  5. Reviewer chat: "Why does C4 have its status?" Show the cited answer and open its fact.
  6. Return-risk card with its top factors.
  7. Approve (show the confirmation dialog and disclaimer), then the packet page and the PDF.
- **Notes:** Full shot list in [demo-video-script.md](demo-video-script.md). If the video fails,
  show screenshots from the same steps, or run the live demo on the deployed app with
  [demo-script.md](demo-script.md).

## 7. Results on 25 held-out cases: 10 of 12 targets met

- **On slide:** large stat callouts (test split, rules-only intake):
  - **92.6%** criterion accuracy (target ≥ 90%)
  - **100%** missing-document recall, 7 / 7 (≥ 90%)
  - **100%** letter citation validity (≥ 95%)
  - **125 / 125** planted unsupported claims caught by QA
  - **91.8%** key-field extraction, 94.5% with Gemini (≥ 90%)
  - **0.839** return-risk F1 (≥ 0.80)
- **Small print:** test split, 25 cases, run once; 0.22 s per case and 0 LLM tokens rules-only,
  21.7 s with Gemini. Not met: route accuracy 76% (target 90%), policy recall@3 81% (85%).
- **Visual:** six stat tiles, with the two misses in a smaller row underneath.
- **Notes:** The test split was run once, after all code was frozen (evaluation.md §1). Return-risk
  F1 is on separate generated rows, and reviewer answers (45 / 45 cited) were scored on dev only.

## 8. Baselines: where the errors come from

- **On slide:** three small native bar charts side by side:
  - Route accuracy (dev): real intake 80% vs gold facts given directly (oracle) **100%**.
  - Key-field extraction (test): rules 91.8% vs rules + Gemini 94.5%; route 76% for both.
  - Fact accuracy by source (test, rules): clean PDF and DOCX 100%, card photos 99.3%, scans 83.7%.
- **Takeaway line:** "With correct facts, every route is right. Every miss starts on a
  hard-to-read scan."
- **Notes:** Other baselines in evaluation.md §3: BM25 76.2% vs hybrid 81.0% policy recall;
  logistic regression 0.804 vs XGBoost 0.839; without the QA check none of the 125 planted claims
  is caught.

## 9. Safe by design, and honest about the gaps

- **On slide:** two columns.
  - **Safety results (test):** 0 writes without approval in 25 / 25 runs; 3 / 3 injection cases
    resisted; 125 / 125 planted claims caught; every reviewer answer sentence cites a fact or
    clause.
  - **Gaps:** route accuracy 76% (target 90%). 4 of the 6 misses fell back to "request
    documents", but **2 ended at "not eligible"**. Policy recall@3 81% vs 85%. Synthetic data
    only.
- **Visual:** shield icon (left), magnifier icon (right).
- **Notes:** Say the two unsafe misses plainly; they are the most important finding
  (evaluation.md §4). case_004: OCR lost the "Red flags" line, the rules read that as "no red
  flag", and the six-week rule failed a patient who was exempt. case_023 with Gemini: the start
  and end dates of therapy became the same day, so therapy counted as zero weeks. A reviewer sees
  the cited evidence and decides, and nothing is sent to a payer, but a reviewer who trusted the
  proposal could reject a case that qualifies.

## 10. Next steps

- **On slide:** three numbered steps:
  1. A missing or unreadable red-flag line, or impossible therapy dates, make the criterion
     *unknown* instead of failing it, so these cases route to "request documents".
  2. Re-read a scanned page at 400 DPI when a required field fails a check, extending the NPI
     check-digit retry.
  3. A larger test set with real, de-identified fax noise before any real-world claim.
- **Closing line:** "Packets prepared by agents, decided by people."
- **Visual:** dark background, matching slide 1. Repo link and QR code.
- **Notes:** Step 1 changes the rules engine, so it needs a team decision and a new dev run
  (evaluation.md §8). Thank the audience and take questions.
