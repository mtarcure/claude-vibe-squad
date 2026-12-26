---
name: de-ai-before-delivery
audience: chrono
description: Use right before anything leaves the house—a bounty submission, PR, published doc, or client deliverable—to strip internal process details (phase names, task IDs, `_state/`/worktree paths, worker names) and filler wording while keeping every technical claim and its evidence intact. A last cleanup at the boundary, not `copy-refinement`'s in-house voice revision. Never used to hide that a model helped write the text.
---

# De-AI Before Delivery

The last pass before a deliverable reaches an outside reader. Two things leak into a finished text: our
internal process, and filler that helps nobody. Take out both without touching a single technical
claim. This runs on the finished text, not while writing it.

**What this is not.** It does not hide who or what wrote the text. Where a program, platform, client or
law asks whether AI was used, say so truthfully. Never vary, delay or reshape texts so that the reader
does not notice that a model wrote them.

## Take out the process details
- Internal phase names (`Phase 3`, `S2`, `lane`), task IDs, run IDs, `_state/` and `/tmp/` paths,
  worktree paths and worker names. A triager who reads "handed to the security worker in Phase 4"
  learns about our process, not about their bug.
- Anything that only makes sense inside the squad: reviewer routing, registry words, internal file
  layout, lane names.

## Take out the filler
- Openers: "I'll help you", "Certainly", "Let me", "Great question". Stacked hedges ("it may be possible
  that this could potentially").
- Match the destination: short and factual for a bug tracker, plain sentences for a public document.
  Repeated "not X, but Y" sentences and strings of dashes make a text harder to read.

## Never cut content
- Keep every technical claim and all of its evidence: reproduction steps, addresses, line numbers,
  CVSS, PoC. A shorter report without the reproduction is worse than an unpolished one.
- Do not "clean up" by summarizing detail away.
- Open with what happened (the balance that moved, the entry that cannot be added again). "N/N tests
  pass" is our own harness grading itself; it comes after the state change.

## The acceptance test
- Read the result cold: does every sentence help this reader understand, reproduce or decide? One that
  only tells about our process fails.
- Every claim and number of the original is still there. Compare the two versions.
- Distinct from `copy-refinement`, which revises an in-house draft for voice and structure; here the
  content is final.
