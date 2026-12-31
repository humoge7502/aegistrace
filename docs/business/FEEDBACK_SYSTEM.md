# Customer Feedback Collection System

Lightweight, honest process to collect and use feedback during pilots and early usage.

## Channels

1. **In-product feedback on detections** — `POST /api/v1/detections/{id}/feedback`
   (`acknowledged | false_positive | resolved | open` + note). Stored on the detection and
   audited; this is the tuning dataset.
2. **Pilot check-in log** — one shared document per pilot; entries at weeks 1, 3, 6 with
   questions below. Owned by the pilot lead.
3. **Feature request / issue form** — repository issue template with fields: problem
   statement, workflow, current workaround, urgency, would-you-pay (optional).
4. **Structured interview at pilot end** (30 min) — recorded notes, quotes only with consent.

## Questions that produce useful answers

- What question were you trying to answer when you opened AegisTrace today? Did you find it?
- What did you do because of a detection/verdict? (A decision changed is real value.)
- Which finding did you disagree with, and why? (Precision feedback)
- What was confusing in the console/API on first use?
- What would have to be true for you to deploy this on another workflow? To pay for it?
- What is missing that made you fall back to another tool/manual process?

## Storage & use

- Keep feedback in `docs/feedback/` (per pilot, anonymised as agreed) or the customer's own
  tracker; do not publish customer names without written permission.
- Review cadence: weekly during a pilot. For each item classify: bug / tuning / feature /
  out-of-scope; link to a task id in `docs/tasks/TASK-BOARD.md`.
- Detection false positives: aggregate counts by rule id monthly; adjust rule
  confidence/thresholds with a test change, never by silently ignoring feedback.
- Metric for the process: % of feedback items that receive a written disposition within
  10 business days.

## What NOT to do

- No fabricated testimonials, logos, "trusted by", or case studies.
- No emailing contacts, publishing quotes, or signing references without founder approval.
- No NPS-style metrics reported without sample size and method.
