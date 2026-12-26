---
name: dedup-prior-art-check
audience: specialist
description: Use before spending real effort on a bug-bounty lead, and again immediately before submitting a finding, to prove the vulnerability and its specific composite chain are not already known — public advisories, prior audits, Solodit, and our own past submissions — so the squad never burns a report on a duplicate. Fires at systematic-attacking Phase 1 and its pre-submit refresh.
---

# Dedup / Prior-Art / Novelty Check

Before spending effort on a lead and again immediately before submitting a finding, prove the
vulnerability (and the specific composite chain) is not already known — so no report is
spent on a duplicate. This operationalizes `systematic-attacking` Phase 1 and its pre-submit refresh
into a concrete, evidence-producing gate.

**Sources:** Cyfrin **Solodit** (aggregated public smart-contract findings), public advisory databases
(GHSA, CVE, OSV) and the program's disclosure history.
A `duplicate`/`likely-duplicate` verdict sends a lead back to find what is different about it. This
check drops nothing itself: a candidate is dropped only at the proof stage (Phases 5–6 of
`systematic-attacking`), for a quoted reason.
**Governing method:** the dedup gate of `systematic-attacking` (Phase 1 + pre-submit).

## Method
1. Build the search key from the lead: root-cause class, affected contract/endpoint/component,
   protocol + version, and the specific chain shape (not just the vuln class).
2. Query the prior-art surfaces: program disclosure history (HackerOne/Immunefi), GHSA/CVE/OSV,
   and — for web3 — the Solodit corpus. Use a separately provisioned prior-art service when one is
   configured for this lane; otherwise search Solodit and the GitHub advisory database by hand.
   Log a prior-art service attempt that fails as `needs_tool`, even when the manual search then
   succeeds. Search our own `chrono-vault` for prior squad work on the target.
3. Classify: `novel` / `variant-of-known` (cite the closest prior finding + what differs) /
   `likely-duplicate` / `duplicate`. Composite chains get a *separate* verdict — a chain of known
   primitives can still be a novel composition, and a novel-looking chain can be a known composite.
4. Return the novelty verdict with evidence; do not drop the lead yourself. An exact collision leaves the active queue but is preserved
   as an inner-link primitive for the chainer ('differentiate, don't veto'). For `variant-of-known`,
   document the delta that makes it independently submittable.
5. Refresh the check immediately before submission (new disclosures land daily); attach the dated
   query evidence to the report.

## Acceptance
- Every lead carries a dated novelty verdict with the prior-art sources queried named.
- Every lead carries a dated novelty verdict before deep effort; whether to drop it is
  decided at the proof stage, not here, and exact collisions are preserved as chain primitives.
- The pre-submit refresh is recorded with its date; a failed prior-art service attempt is logged as
  `needs_tool` — even when the manual search succeeded — never silently skipped.
