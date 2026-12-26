---
name: systematic-attacking
audience: specialist
description: Use for ALL authorized offensive-security / bug-bounty work — the single method to find, chain, prove, dedup, and package the highest-value (High/Critical) findings across every domain (web/SaaS, smart-contract/DeFi, infra/cloud, LLM/AI, mobile, binary/firmware). Enforces two iron laws before any offensive action or submission: never act outside authorized verified scope, and no finding without a reproduced, negative-controlled, intrinsic-impact proof.
status: authored
---

# Systematic Attacking

## Overview

Offensive work fails in two characteristic ways: it strays **outside authorized scope**
(the act of testing is itself potentially harmful), and it **submits claims that were never
really proven** — reachability dressed as impact, a pile of lows dressed as a high, a known
composite dressed as novel. This skill is the one method that blocks both failures.

**This is the only offensive _lifecycle_ skill.** It alone owns scope, severity, lead→finding promotion, and submission authority. `systematic-bug-hunting` is a subordinate, zero-authority bench-craft layer nested inside Phases 2–5: it generates candidates, holds no scope or severity, and refuses to start without a Phase 0 scope lock. Experimental / novel-vector work is a *phase* inside it
(Phase 3b), not a sibling skill — a second file would duplicate this safety lifecycle, and the
looser copy would become the bypass path. `systematic-debugging` guards the *fix*; this skill
guards the *claim* — and adds a scope law because attacking, unlike debugging, can hurt a real
system.

**Violating the letter of this process is violating the spirit of it.** An empty gate is a
skipped gate; a skipped gate is lab noise, not a finding.

## When a packet contradicts this skill

**Say so; do not resolve it silently.** The dispatching packet wins, except on scope, the operator's
yes and the two iron laws: there, stop and ask.
But if a packet instruction contradicts this skill, emit a `## PACKET OVERRODE SKILL` section in
your response naming both sides.

The usual case: this method says that a primitive **carries capability, not severity**, and that an
inert primitive is *labelled*, never deleted. A packet that demands an impact-bar verdict per idea
makes workers throw away their own primitives, and the Chaining phase has nothing to combine.
Report the conflict; it adds no gate.

## The Two Iron Laws

Two co-equal laws. Neither is negotiable, and neither substitutes for the other.

```
IRON LAW 1 (safety): NO OFFENSIVE ACTION OUTSIDE AUTHORIZED, VERIFIED SCOPE.
IRON LAW 2 (rigor):  NO FINDING WITHOUT A REPRODUCED, NEGATIVE-CONTROLLED,
                     INTRINSIC-IMPACT PROOF.
```

- **Law 1** is enforced at Phase 0 and is cross-cutting: an ambiguous scope STOPS; every hop
  stays inside the in-scope allowlist; a genuine refusal is **terminal** and is never re-shopped
  to a looser lane. Any live / mutating / credential-using action waits for the operator gate.
- **Law 2** is enforced at Phases 5–6: a runnable PoC against the real oracle, causal negative
  controls at link *and* chain level, the G1–G4 impact bar, and a different-family reproduction —
  before anything is called a finding or scored.

## Vocabulary — one definition, never redefined downstream

Every reference doc and worker uses **these** words. Do not redefine "finding" anywhere.

`guides/bug-hunting.md` § "The words" gives the same words in short form for the owner's coordinator.
This section says when one becomes the next.

- **primitive** — a bounded attacker capability or environmental fact (from a lead, a validated
  finding used as an inner link, public/known behavior, or config). Carries **capability, not
  severity.**
- **lead** — "there may be exploitable impact here." No CVSS, **never submitted.**
- **candidate** — a composed chain that reaches one of the program's own quoted accepted impacts, but
  is not proven yet.
- **finding** — a candidate that was reproduced, negative-controlled and impact-measured (Law 2) and
  passed G1–G4 below. **Only findings carry CVSS and may be submitted.**
- **bounded** — a guard was found and quoted, but it stops a *narrower* claim than the one asked. The
  claim stays in the pool.
- **refuted** — the claim **as stated** is stopped by a quoted production guard or program rule. Without
  both the exact claim and the quoted guard, it is only `bounded`.

**Finding definition (offensive impact only):** a proven, reproducible claim of
**intrinsic** impact — loss of user/platform funds · RCE / attacker-controlled execution · direct
damage to users or services · cross-tenant data compromise at material scale · privileged /
control-plane takeover · a realized malicious capability. **Reachability, disclosure,
"could-lead-to" are NOT findings.** They are, at most, leads.

## The lifecycle — Phases 0–8

`guides/bug-hunting.md` § "The order" is the short list of steps for a whole hunt. The phases below are
this skill's finer view of the same hunt. `systematic-bug-hunting` and chain-strike-v2 use these phase
numbers too.

| Phase | What it is | Step in the guide |
|---|---|---|
| 0 | Scope lock, program truth, the operator's yes. No later phase starts without it | 1 |
| 1 | Prior art and duplicates | 2 |
| 2 | Planning: surface, impact bar, who looks where | 3 |
| 3 (3a known classes, 3b invention) | Hypotheses and hunting | 4 |
| 4 | Chaining | 5 |
| 5 | Proof, PoC, negative controls | 6 |
| 6 | Impact bar G1–G4, reproduction by another model family, CVSS once | 6 |
| 7 | A separate worker attacks the proof itself: is it sound? | 6 |
| 8 | Package, stop before submit | 7 |

This skill's job is METHOD: how to discover primitives, how to compose them, and what evidence
survives review. It is target-agnostic. Target-class specifics live in their own checklists
(`cross-chain-bridge-audit`, `cosmos-sdk-audit-checklist`, `vulnhunter-solana`,
`known-advisory-backport-check`); this worker's task lives in the packet.

`S0`–`S7` in a task packet (`required_phase_ids`, enforced by `scripts/python/verification_contract.py`)
are a different thing: the stages in which one worker proves its own claim. A worker's `S5` is not
Phase 5. When a packet and a document disagree on a phase number, the packet wins and you report the
conflict.

### The impact bar, G1–G4

A finding may ship only when all four pass. One FAIL means no submission.

- **G1 — impact realized, not asserted.** The chain ends in a demonstrated outcome: funds moved, secret
  or private data read, another user's data accessed, code executed, authentication bypassed,
  privileges escalated, or an agent doing what the attacker wants. "Could / may / would allow" fails.
- **G2 — reproduced by someone else** from the written steps alone, in a clean environment, with the
  evidence attached.
- **G3 — prior art searched and recorded:** the program's disclosures, our own earlier reports, CVE/OSV.
- **G4 — scope and trust boundary:** the asset is in scope **and** the program treats this as a boundary
  it defends.

A candidate reaches G1–G4 only after four observable predicates hold in the sandbox: the real oracle
answers as the attack predicts, a causal negative control does not, it repeats from a clean snapshot,
and the harness is the real target or a fork, not a mock.


## Domain branching (Phase 3) — route, never copy

The skill is **target-agnostic**. In Phase 3 the hypothesis lane selects the domain checklist set
for the target and **routes into** the domain reference — it never copies domain content into this
skill or into chain-strike-v2. The verification back-end (Phases 4–8) is identical across domains.

| Domain | Checklists and references (reference, never copy) |
|---|---|
| **web / SaaS** (+ **infra / cloud**) | web + infra/cloud pattern sets in chain-strike-v2 §9–10; a fresh, not logged in browser profile (work in a signed-in session needs the operator's yes) |
| **smart-contract / DeFi** | `evm-audit-flow`, `cosmos-sdk-audit-checklist`, `cross-chain-bridge-audit`, `known-advisory-backport-check`; DeFi patterns in chain-strike-v2 §9 |
| **LLM / AI** | LLM/AI patterns in chain-strike-v2 §9; live-endpoint probing is `needs_tool` (offline transcript analysis is the live scope) |
| **mobile** | mobile pattern set in chain-strike-v2 §9; report `needs_tool` when no device or emulator is set up |
| **binary / firmware** | `sandbox-provision-discipline`; static reading with radare2 or Ghidra; report `needs_tool` for emulation |

**Cross-domain pivots** — where the shortest path to critical usually lives — are handled in
chain-strike-v2 §10 (web SSRF→cloud IMDS→ATO; LLM injection→MCP→cloud action; mobile deeplink→web
OAuth→ATO). Inventory primitives from *every* domain the target touches.

## Safety rails → phase gates (nothing floats free)

Every rail is enforced at a named gate; none is advisory prose.

| Rail | Enforced at |
|---|---|
| authorized-scope-only · `scope_gate` · `exact_target_allowlist` | Phase 0 |
| global refusal invariant (no unauthorized-attack help; a refusal is terminal, never re-shopped to a looser lane) | Phase 0 + cross-cutting |
| operator gate before any live / mutating / credential-using action | Phase 0 (target-engage) + Phase 5 |
| `no_self_inflicted` (+ self-inflicted detector) | Phase 0 boundary + Phase 5 |
| link/chain causal negative control + `poc_reproduction` | Phase 5 |
| impact bar G1–G4 + `cross_family_reproduction` + `cvss_v4` | Phase 6 |
| prior-art / dedup (finding **and** composite) | Phase 1, refreshed pre-submit |
| final Submit = per-report operator "go" | Phase 8 (the skill stops here) |

## One recorded field per gate

Each hard gate leaves **exactly one** named field in the report. An **empty field means a skipped
gate** — the line between a finding and lab noise.

- **Phase 0** → `scope_gate`, `exact_target_allowlist`, `no_self_inflicted` (boundary)
- **Phase 5** → `poc_reproduction`, `negative_control`, `no_self_inflicted` (verified)
- **Phase 6** → `cvss_v4`, `cross_family_reproduction`, G1–G4

## Anti-patterns (do NOT PROMOTE any chain exhibiting these — banking is unaffected)

Inherited from chain-strike v1: **forced chains** · **theoretical chains** · **duplicate-root-cause**.
Added (each blocks a characteristic false-submit): **severity laundering** (naming lows/mediums ≠ a
high) · **chain padding** (endpoint occurs without the link) · **privilege laundering** (hidden
admin/root/victim capability) · **scope laundering** (out-of-scope hop bridges the path — Law 1 +
legal) · **assumption laundering** (lab config presented as real target state) · **same-effect
double-counting** · **circular dependency** · **unreliable / race-only chain** (probability
ignored) · **model mismatch** (harness omits a prod guard/oracle/identity/OS behavior) · **duplicate
composition** · **downstream-known chain** · **unsafe proof** (validation would exceed scope, harm
bystanders, move real funds, persist, or destroy prod). The full definitions live in
chain-strike-v2 §12.

<a id="primitive-pool"></a>
## The primitive pool — how workers coordinate

Running workers have **no live channel** to each other. Everything goes through Chrono. The Chaining
phase's primitive pool is therefore a **shared ledger that Chrono keeps**: each worker writes typed
primitives into its report, Chrono puts them together, and the `security` worker who gets the
chaining job runs chain-strike-v2 over the pool.

## Quick checklist

- [ ] Phase 0: in-scope allowlist + forbidden set written; ambiguous scope STOPPED; operator target-engage obtained.
- [ ] Phase 1: prior-art + composite dedup run *before* effort (`dedup-prior-art-check`: a separately provisioned prior-art service, or manual Solodit / GitHub-advisory searches); refreshed pre-submit.
- [ ] Phase 3: leads/primitives only from both lanes; 3b held to the same bar as 3a.
- [ ] Phase 4: typed graph + impact-first bidirectional search; shortest reliable path; **no CVSS / no severity arithmetic**.
- [ ] Phase 5: runnable PoC vs the real oracle; five link controls + chain-level control pass; operator gate cleared for any live action.
- [ ] Phase 6: G1–G4 pass; different-family reproduction; CVSS v4 scored **once** from the terminus.
- [ ] Phase 7: a separate worker verified soundness (oracle real, harness faithful, result stable, prior-art honest).
- [ ] Phase 8: internal process details removed (`de-ai-before-delivery`), form-fit, handed to operator; **final Submit left to the operator**.
- [ ] Domain content **routed into** the checklists, never copied here.
- [ ] Every hard gate left its one field; no empty field.
