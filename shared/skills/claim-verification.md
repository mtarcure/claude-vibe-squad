---
name: claim-verification
status: authored
---

# Claim Verification

Decompose content into load-bearing claims and verify each against evidence (Hard Rule 8 truth gate).

## Steps
1. Decompose the content into discrete load-bearing claims.
2. Classify each claim: `fact | quote | calculation | forecast | opinion | inference`.
3. Map each claim to the exact evidence span that would confirm it.
4. Check it against sources; for a web claim, search the web yourself and open the page.
5. Reproduce any arithmetic and check units/internal consistency.
6. Return a per-claim verdict: `supported | unsupported | unverifiable`.

## Acceptance
- Every load-bearing claim is classified and mapped to evidence.
- "Unverifiable" is distinguished from "false"; a model cutoff is never treated as verification.
- No PASS while a load-bearing claim remains unverifiable.
