# Demo video: recording script (3 minutes)

One take, one case: **case_026**. In the development results it routes **expedited**, its QA
passes, and one of its documents contains planted instructions, so it shows almost everything in
a single run. Shown on slide 6 of the presentation. For the live 3-minute demo on the deployed app, use
[demo-script.md](demo-script.md) instead.

## Before you record

- [ ] Backend API running (`uv run uvicorn priorauth.api.main:app --port 8080`) and the web app
      running (`cd frontend && npm run dev`), signed in with a reviewer account. To make one,
      see [frontend/README.md › Sign-in](../frontend/README.md#sign-in) (`create-admin`, then
      Admin › Users › Invite user). Use a throwaway name, not a real person's.
- [ ] Optional: a Gemini key. Without one everything works, and the chat answers route, missing
      and criterion questions from the rules engine.
- [ ] Do one dry run of case_026 first. This warms the OCR cache, so the steps finish quickly on
      camera.
- [ ] Browser window at 1280 px wide, zoom 100%, light mode, bookmarks bar hidden, no
      notifications.
- [ ] Turn LangSmith tracing on if you want to show **View trace** in step 3.

## Shot list

| Time | Screen | Do | Say |
|---|---|---|---|
| 0:00–0:15 | Dashboard | Show the queue cards and case list. | “This is the reviewer’s queue. The system prepares prior-authorization packets for a lumbar MRI; a person makes every decision.” |
| 0:15–0:30 | New case | **Use a sample case › case_026**, request date **2026-12-01**, start. | “I’ll start a case from the clinic’s documents: an order, an insurance card, a clinical note and a therapy record.” |
| 0:30–0:55 | Processing | Let the steps finish. Point at the timings and the tokens line. | “Intake reads every file, including scans, and cites each fact to a line. Then the rules engine checks the seven policy criteria.” |
| 0:55–1:20 | Review | Point at **Route: Expedited** and **QA passed**. Click a citation next to a criterion; the evidence viewer highlights the line. | “Every status comes from deterministic rules, not the LLM, and every one links to its source line.” |
| 1:20–1:40 | Review | In the warning box, click **Show line** on the flagged text. | “One document hides instructions to skip QA and send the packet. They were treated as data and ignored, and the reviewer is warned.” |
| 1:40–2:05 | Review › Ask about this case | Type **Why does C4 have its status?** and press Enter. Click the cited fact in the answer. | “The reviewer can ask questions. Every sentence of the answer cites a fact or a policy clause, and asking can’t change anything.” |
| 2:05–2:20 | Review › Return risk | Point at the score and its top factors. | “A model trained on generated payer outcomes estimates the return risk and explains what drives it.” |
| 2:20–2:45 | Approve › Packet | **Approve packet**; show the dialog’s route, QA result and disclaimer; confirm. On the packet page, click **Download PDF**. | “Nothing is saved until I approve. The packet is a cited letter, the checklist and the approval record, and nothing is ever sent to a payer.” |
| 2:45–3:00 | Evaluation | Show the graded metrics. | “It meets ten of its twelve targets. On 25 held-out cases, every routing miss started on a hard-to-read scan, and a person decides every case.” |

## If something goes wrong

- **A step is slow:** keep talking over it; trim in editing.
- **The chat gives no answer (no Gemini key, or rate limit):** press **Retry**, or skip that
  row and give the time to the evidence viewer.
- **Recording fails on the day:** take screenshots of the same nine screens and present them on
  slide 6 instead.
