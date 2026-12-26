# The Instruction-Layer Standard and Audit Rubric

Scope: standard and checklist for authoring and auditing instruction files in
Vibe Squad.

Governing principle: **one fact lives at exactly one level.** Lower levels point
up to the canonical statement; they never restate it. A fact that appears at two
levels is redundant at best and contradictory at worst. The only exception is
root `CLAUDE.md` Hard Rule 10: an enforced duplicate, where a validator pins the
copies identical and a named file states which wins, is legitimate.

---

## Part 0: The invariance test

Before placing a fact, ask: across what set is this fact constant?

| The fact is constant across... | So it belongs at | And varies by |
|---|---|---|
| every work type, lane, and dispatch | **L1** root policy | nothing |
| every job inside one compatibility mailbox | **L2** mailbox context | mailbox |
| every lane a work type runs on, but differs between work types | **L3** work-type brief | work type |
| a single work type on one model family, differing on other families | **L4** lane overlay | model family |
| only this one task | **L5** dispatch injection | per task |

Two corollaries follow:

1. **Exception means demote.** If a fact is almost always true at a level but
   has an exception there, it does not belong at that level. Move it down to the
   level where it is exceptionless, or split the general rule (higher) from the
   exception (lower). The enforced capability pointer in
   `model-lanes/adapter-capability-policy.json` (checked by
   `scripts/python/validate_capability_homes.py`) is an example of a legitimate
   enforced pointer under Hard Rule 10.
2. **Reusable plus inlined means pointer.** If a block is constant across
   dispatches yet injected on every dispatch, it is misplaced at L5. Give it one
   canonical file at a higher level and inject a one-line pointer instead.

An extra boot stratum sits above L1 for Codex and Gemini (`AGENTS.md` and
`GEMINI.md`, call it L0). It is a loader, not a fact home: it names root
`CLAUDE.md` canonical and carries no policy of its own.

---

## Deliverable 1: The standard

### L1: root `CLAUDE.md` (project policy)

- **Belongs:** system-wide invariants true for every work type, lane, and
  dispatch (the Hard Rules, the single-controller model, the operator-gate
  principle, the canonical-source pointer list, and the session-resume pointer).
- **Never:** work-type behavior, tool inventories, lane-specific flags, or
  procedures already encoded by validators or routing tables.
- **Deciding rule:** would this still be true if any single work type or lane
  changed? If yes, it belongs at L1.

### L2: mailbox compatibility context

- **Belongs:** minimal mailbox storage context (`departments/coding` is the
  canonical mailbox path for compatibility only, never model choice).
- **Never:** model or lane bindings, work-type behavior, or system policy.

### L3: work-type brief (`shared/specialists/{light,build,media,security}.md`)

- **Belongs:** the work type's identity, judgment, fan-out guidance, escalation
  rules, do-not list, and safety rules that hold across every lane.
- **Never:** lane-specific capability projections (those belong in L4),
  model/lane routing tables (`shared/specialist-runtime-map.tsv`), or system
  policy (L1).
- **Deciding rule:** is this true for this work type on every lane, and false
  for at least one other work type? If yes, it belongs at L3.

### L4: per-model lane overlay / adapter (`model-lanes/*`)

- **Belongs:** the lane binding, the generated capability projection block
  (`# BEGIN SPECIALIST CAPABILITY PROJECTION`), a pointer to the canonical L3
  brief, and lane-specific runtime notes.
- **Never:** a forked restatement of the L3 brief, system policy, or per-task
  rails.

### L5: dispatch-time injection (`shared/dispatch-toolkit.sh`, completion contract, packet)

- **Belongs:** only what is both universal to dispatch and genuinely per-task:
  the task packet, delivery contract, write-scope and no-delete rails, and the
  read-only runtime envelope.
- **Never:** dispatch-invariant essays or repeated policy prose that belong
  behind a pointer.

---

## Deliverable 2: The audit rubric

Walk a file top to bottom, one line or block at a time, after running Pass 0.

### Pass 0: Establish ground truth

- **0a.** Fix the file's level (L0 through L5) from its path.
- **0b.** Note the canonical home for each fact type: routing in
  `shared/specialist-runtime-map.tsv` and `shared/routing.md`; packet and
  approval contracts in `shared/protocol.md`; operator gates in
  `shared/lane-policy.tsv`; lane capabilities in
  `model-lanes/lane-capabilities.tsv`; system policy in root `CLAUDE.md`.
- **0c.** Prove your search works with a positive control before claiming a
  symbol or file is absent.

### Pass 1: OUTDATED

- **Check:** resolve every path, filename, tool, flag, or behavioral claim
  against the current repository and code.
- **Decision test:** if the referent is absent, moved, renamed, or behaves
  differently, file OUTDATED and update or delete it.
- **Example:** a brief pointing at a retired config file with zero live readers
  in code, or a comment that describes an old field name after the emitted text
  changed.

### Pass 2: REDUNDANT

- **Check:** compare each assertion against its canonical home level (Pass 0b)
  and against earlier sections of the same file.
- **Decision test:** if the fact is fully determined elsewhere and restated in
  prose rather than linked, file REDUNDANT and replace with a pointer or delete.

### Pass 3: CONFLICTING

- **Check:** compare each assertion against canonical sources, dispatch rails,
  and other rules in the same file sharing a trigger.
- **Decision test:** if two active rules cannot both be satisfied at once, file
  CONFLICTING, cite both sides, name the authoritative side, and fix the other.
- **Example:** a worker brief instructing a worker to run a multi-model council
  itself or create board tasks, which contradicts the dispatch rail that only
  Chrono dispatches board tasks.

### Pass 4: UNCLEAR

- **Check:** apply the two-worker test. Could two competent workers read this
  line and legitimately take different actions?
- **Decision test:** ambiguous terms with two live referents, dangling pronouns,
  or instructions without an observable check fail as UNCLEAR.
- **Example:** using the word "lane" to mean both a model family (`claude`,
  `codex`, `gemini`, `grok`) and an individual running worker attempt. Reserve
  "lane" for the model family and "worker" or "attempt" for a running instance.

### Pass 5: UNEARNED COST

- **Check:** ask whether finishing the current task requires this block inline,
  and whether every named tool or mechanism actually exists on the target lane.
- **Decision test:** reusable, dispatch-invariant prose inlined at L5, or
  instructions pointing to a capability no board worker has, fail as
  UNEARNED-COST. Move reusable text behind a pointer and remove impossible
  instructions.

### Finding schema

```text
[CLASS] path:line: <one-line claim of the defect>
  Quote:  "<exact offending text>"
  Ground: <canonical fact, absent referent, or contradicting path:line>
  Fix:    <delete | replace-with-pointer(<target>) | reword to "<text>">
  Conf:   CONFIRMED | PLAUSIBLE
```

`CLASS` is one of `OUTDATED`, `REDUNDANT`, `CONFLICTING`, `UNCLEAR`, or
`UNEARNED-COST`. Report `CONFLICTING` and `OUTDATED` first, then `UNCLEAR`,
then `REDUNDANT` and `UNEARNED-COST`. Every confirmed finding must quote its
grounding evidence.
