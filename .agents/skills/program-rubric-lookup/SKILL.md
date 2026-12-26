---
name: program-rubric-lookup
audience: specialist
description: Use when you have a candidate finding and must map it to the bounty program's own accepted vulnerability classes, severity language, payout tiers, and submission requirements — confirm the asset is in scope, cite the exact governing policy clause for each claimed impact, and score conservatively where program rules override generic scoring.
---

# Program Rubric Lookup

Map a finding to the target program's accepted vulnerability classes, severity language, payout rubric, and submission requirements.

## Inputs

- The exact program policy or ruleset, with retrieval date and provenance.
- A concise finding statement, affected asset, impact, and prerequisites.
- Any explicit exclusions, safe-harbor conditions, or severity overrides.

## Method

1. Confirm the asset and vulnerability class are in scope before scoring.
2. Extract the program's controlling severity rubric and any class-specific caps.
3. Map each claimed impact to one quoted or precisely cited rubric clause.
4. Record exclusions, prerequisites, and ambiguity separately from the score.
5. Produce a conservative classification and identify what evidence would raise or lower it.

## Acceptance

- Every classification cites the governing policy text and retrieval date.
- Scope, severity, payout eligibility, and submission requirements are distinct fields.
- Unsupported impact is marked unproven rather than inferred.
- Conflicts between generic scoring and program-specific rules resolve in favor of the program rules.
- **The evidence contract is an output, not an assumption.** Record, as separate fields: the
  program type and payout model; the authoritative target and what makes it authoritative
  (repo@commit, deployed address, host or build, binary hash); the PoC forms the program's own text
  accepts; and the forms it explicitly forbids, each tied to the clause that says so.
- **Where the program is silent, write "not stated" — never infer a restriction.** A generic or
  internal grading heuristic is not a program rule.

## Payout topology

There is **no universal severity-to-dollar table** — rewards are program-specific. Record, alongside
the rubric:

```
payout_model: fixed_per_severity | range_per_severity | critical_only | contest_pool | unknown
payout_source: exact program clause + retrieval date
marginal_reward_notes: duplicate handling, pool dilution/uniqueness rules, PoC eligibility conditions
```

**Payout topology is an operator SELECTION fact, never a pre-hunt kill list.** It informs which
program to enter; it never prunes what may be hunted, chained, or banked inside one.

### `critical_only` programs — the disqualifier checklist

A `critical_only` program pays nothing for a real bug below Critical. Read its own text for what does
not count, and make a checklist before the hunt starts, not at submission time. Write one line per exclusion that the
program itself lists, and test the finding against every line. Two questions fit any program: does an
unprivileged attacker trigger it, and does the loss the program pays for really happen in the PoC?

This is G1 of the impact bar in `systematic-attacking`, applied with the program's own
words. It sets what a hunt aims at; it never removes a banked primitive.
