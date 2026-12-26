# Vibe Squad Routing

Chrono is the only controller and the only operator-facing voice.

```text
Operator -> Chrono -> gpt-codex | claude | gemini | grok -> specialists
```

The packet field `specialist` names one of four kinds of work. Chrono writes a fresh brief for the job, selects the lane and speed, and records the reason for any override. The runtime map and profile registries determine which model and effort the lane receives.

## 1. Choose the work

| Work type | Use it for |
|---|---|
| `light` | Research, planning, writing and independent review |
| `build` | Code and anything that compiles or runs tests |
| `media` | Pictures, video, sound and posts that need them |
| `security` | Audits, hostile inputs and work that needs the security instructions |

Every type has a brief under `shared/specialists/` and a native adapter on each of the four lanes. All packets use `source_namespace: shared` and the canonical `departments/coding` mailbox. Folder location never selects a model. Omit the mode. If a packet uses a retired name, choose the kind of work again before retrying.

## 2. Lane selection

Each work type has a full chain, resolved from the profile registry:

- `primary_lane` + `primary_profile` — the best-fit lane for the work.
- `backup_lane` + `backup_profile` — a genuine second-best, **cross-family** on capability (different provider from primary).
- `escalate_lane` + `escalate_profile` — the stronger variant/effort, engaged by `escalation_policy`.
- `review_lane` + `review_profile` — a separate provider-family reviewer lane. Every `mandatory_review: true` packet must preserve `anti_affinity: author_family`; same-lane self-review never satisfies it.
- `throughput_lane` + `throughput_profile` + `throughput_policy` — the bulk/downshift route, gated (see §5).
- `failover_policy`, `escalation_policy` — versioned policy IDs (see §5–§6), not per-row prose.

`*_profile` values resolve through the **profile registry** to an exact model + effort + flags — e.g. `codex.astra.max`, `codex.sol.high`, `codex.sol.ultra`, `claude.opus56.xhigh`, `claude.fable.max`, `gemini.neon.high`, `codex.terra.default`. Claude also keeps `claude.sonnet.default` as **native in-lane fallback only** (`--fallback-model`), not standing lanes.

## 3. Lanes, models, and capability fit

Use the table for capability fit. Resolve each specialist's primary, backup, escalation, and review models
from its route columns and `shared/registries/profiles.tsv`; a lane can host several models and effort levels.
Current primary membership comes from the runtime map's `primary_profile` column.
Derive model membership and roster counts from the repository root instead of recording a static snapshot:

```sh
python3 -B - <<'PY'
import csv
from collections import Counter

with open("shared/registries/profiles.tsv", newline="") as handle:
    profiles = {row["profile_id"]: row for row in csv.DictReader(handle, delimiter="\t")}
with open("shared/specialist-runtime-map.tsv", newline="") as handle:
    specialists = list(csv.DictReader(handle, delimiter="\t"))
counts = Counter(
    (row["primary_lane"], profiles[row["primary_profile"]]["model_id"],
     profiles[row["primary_profile"]]["effort"])
    for row in specialists
)
print("lane\tprimary model\teffort\tspecialists")
for (lane, model, effort), count in sorted(counts.items()):
    print(f"{lane}\t{model}\t{effort}\t{count}")
print(f"Total specialists: {len(specialists)}")
PY
```

| lane | best-fit capability |
|------|---------------------|
| codex | implementation · tests · PoC · experimental probing · code review mechanics · graphics/runtime |
| claude | judgment · planning · safety/security reasoning · security defense · research/synthesis/long-context · developmental content · game/level/audio design |
| gemini | content/text · design · media/multimodal · large-context analysis · Google Search grounding; see `model-lanes/lane-capabilities.tsv` for grounding and authentication declarations |
| grok | advisory work and mapped research escalation; board launch constraints are described below. `read_file` ceiling ~25k tokens — use shell or paged ingest for large documents |

**Grok board launch constraints.** `scripts/python/dispatch_context_builder.py` always passes Grok
`--no-memory`, adds `--disable-web-search` for blind and security roles
(`_grok_web_search_allowed`), and requires `subscription` authority with `xai-subscription` network scope;
`model-lanes/lane-capabilities.tsv` declares `subscription-drop-provider-keys`. The supervisor removes
`XAI_API_KEY` from the worker and probe environments and never loads it from the secret store.
Before launch, key-free `grok models` checks only for key mode: an API-key or deployment-key banner,
a missing CLI, a nonzero exit or a timeout denies admission. Other output admits the lane, including
`You are not authenticated.`; a working SuperGrok session can print that banner. It is not a sign-in signal.
A missing, expired or rejected session fails at the worker's first request, still with no key present.
The CLI's authentication errors become one receipt reason: "Grok sign-in needed: run `grok login` on the host".
There is no key fallback. No board worker initiates login; the owner supplies the SuperGrok sign-in.
Doctor warns on key-mode banners and otherwise reports sign-in as UNKNOWN. An authorized key-free
one-word request proves session validity; doctor makes no inference request. Grok workers are also
notified that chrono-media-studio's xAI image/video routes lack `XAI_API_KEY` and are unavailable.
Where the web-search flag is present it removes only general web search/fetch; native X search via
`x_keyword_search` and `x_thread_fetch` remains permitted by the launcher contract. Blind and security roles
always keep the flag; the packet's memory setting does not matter. A current authorized inference probe must
confirm its availability. Any separate search tool requires its own role-scoped availability and authorization check.

**Live-launcher model binding.** For every lane, the board attests the resolved
`shared/registries/profiles.tsv` row and passes that row's `model_id` as the native CLI's exact `--model`
argument. There is no lane-specific alternate model pin: selected profile, attested model, and launched model
remain aligned for Codex, Claude, Gemini, and Grok.

**Codex budget selection.** Prefer the budget profiles for eligible routine work, with the task's
scope and verification method deciding the choice:

- `codex.terra.default`: prefer Terra for small mechanical tasks with a clear, cheap oracle, and for
  routine implementation or transformations.
- `codex.sol.high`: prefer Sol for debugging, ambiguous requirements, and implementation that needs
  sustained reasoning or carries a wider blast radius.

These are routing defaults, not measured price or quality rankings. Use the exact model ID in the
profile registry; do not infer one model name from another's version. Select an optional
routine profile with `ROUTE_PROFILE` and an explanatory `MODEL_OVERRIDE_REASON` (§7). Registration
does not change any specialist's mapped route or grant a throughput slot; the safety floor and
explicit bulk-work conjunction in §5 still govern downshifts. Escalate when the chosen model fails
the task's acceptance checks.

**A folder outside the project.** Codex's sandbox refuses it. Send a job whose brief names one (pictures,
films, test builds) to another lane.

**Vault work.** Workers start with memory off. For a `light` job that explicitly needs permitted notes, set `MEMORY_APERTURE=default` on `scripts/send-task.sh`. Blind work retains its read restrictions.

**Independent research.** For a comparison, give separate workers the same question and ask each to cite evidence. The brief says who will compare the answers. Keep the review independent of the author.

## 4. Media tools

Check the required tools on the selected lane. A configured plugin alone does not prove it works. A missing tool belongs under `needs_tool` with the call and its error. If the brief permits a plan, hand off the storyboard or production notes and say which media remain unrendered. Paid work and public release still require separate approval.

## 5. Safety model

- **`safety_level`** (`low | medium | high`) is a **quality floor, not a change-level review detector.** `high` forces the strongest profile for the high-safety work; a budget slot never authorizes downshifting that work; packet review is derived separately from `review_triggers`. Complexity escalation is separate and signal-based.
- **`heightened_risk`** marks security work in `shared/lane-policy.tsv`. It requires the high safety floor and has no throughput slot.
- **GLOBAL safety-refusal invariant.** A genuine safety refusal on **any** lane surfaces to the operator; the same request is **never cross-family re-dispatched in either direction** (Fable-refuses → do not shop to Sol; Sol-refuses → do not shop to Fable/Gemini). An operational block (overload/down/timeout) may inform a later, manually authored operator/Chrono board packet to the backup lane; no automatic redispatch exists. Refusals are classified by (1) structured provider/wrapper policy event, (2) typed terminal status, then (3) content heuristic **only to downgrade certainty** to `possible_refusal` + surface. A schema-valid 200-style response is terminal; short output is never treated as an operational failure.
- **`operator_gate`** — closed policy enum whose machine vocabulary lives in `shared/lane-policy.tsv`; Hard Rule 6 in `CLAUDE.md` states the corresponding policy set, and `scripts/python/tests/test_held_action_gate.py` requires both to equal the admission-time controller set. `production_mutation` (mutating a live production system that is not itself a public release) is **operator-ratified (2026-07-13)**. `requires_approval` in a brief is **harness tool names only** (`Write`, `Bash`, `WebFetch`, …) — domain gates live in `operator_gate`, never in `requires_approval`. Ordinary worker admission keeps all controller-held category tokens out of `action_scope`; this is not a per-tool-call approval mechanism. See `shared/protocol.md` § Held-category authority and logical scopes.
- **Downshift conjunction gate.** `throughput.downshift_gated.v1` permits a mapped cheap tier ONLY for sub-work whose task `safety_level == low` AND which contains no security/privacy/financial content AND carries the explicit per-task Chrono bulk flag `route_tier: throughput` (set via `ROUTE_TIER`). Slot availability is not per-task eligibility and never creates a per-specialist default. Preserve every row's safety level, safety tags, and heightened-risk metadata: sensitive or higher-safety work remains on its normal quality route. Chrono must isolate and classify eligible sub-work before downshifting; neither a filled slot nor the bulk flag lowers the parent work's safety floor. `throughput.never.v1` pairs with `none` lane/profile slots and forbids downshifting. Heightened-risk specialists retain no budget slot. Rows tagged `privacy`, `financial` or `dual_use` carry no budget slot unless `shared/lane-policy.tsv` names a `throughput_exception` for that tag and specialist; an excepted slot must stay on the row's primary lane. On `live_target` rows, budget sub-work is read-only.

Policy IDs (versioned): `failover.conservative.v1` · `escalation.signal.v1` · `escalation.safety_floor.v1` (mandatory for high/heightened) · `throughput.never.v1` · `throughput.downshift_gated.v1`.

Deterministic assignment and use rules:
```
if row.safety_level==high OR row.heightened_risk: escalation.safety_floor.v1
else:                                           escalation.signal.v1
if no budget slot:                              none / none / throughput.never.v1
else:                                           mapped lane / profile / throughput.downshift_gated.v1
if row.heightened_risk:                          no budget slot
use budget slot ONLY if task.safety_level==low AND no security/privacy/financial content AND Chrono bulk flag
failover_policy = failover.conservative.v1   (all rows)
```

## 6. Failover — signal and surface; redispatch is manual

`failover.conservative.v1` names the backup choice and conservative signal policy. The dormant automatic-failover subsystem is retired; there is no enable flag, sentinel, watcher, or alternate dispatch route.

- HARD signals (`dispatch_ack` failure, confirmed process exit, or a typed provider error) are evidence to surface, not a dispatch trigger. Ambiguous / slow / silent / missed-heartbeat / deadline observations also surface and never select or launch a backup.
- The ordinary board descriptor, receipt, and registry fences retain process and publication evidence; no parallel attempt ledger exists.
- After the native Claude fallback chain is observed terminal, the operator may direct Chrono to author a new ordinary board packet using the mapped backup. That packet passes the same dispatch, scope, gate, and review checks as any other task.
- **Opus** profiles are `claude.opus56.medium` / `.high` / `.xhigh` / `.max`. Resolve standing primary membership from the runtime map's `primary_profile` column. Carve-out/heightened work exhausted on the in-family chain **surfaces** rather than laundering cross-family.

## 7. Dispatch contract

Every non-trivial task packet names:

- `to_model`: `gpt-codex | claude | gemini | grok`
- `specialist`: `light | build | media | security`
- `source_namespace`: `shared`
- `compatibility_namespace`: legacy label; the packet is always stored in the canonical `departments/coding` mailbox (see § 1)
- `write_scope`: exact writable paths, or `[]`
- `review_model`: read-only reviewer lane, or `none`
- `reviews`: `none` for ordinary work, or the canonical `TASK-YYYY-MM-DD-HHMM-<suffix>` ID this packet reviews (`shared/protocol.md` § Task Packet Frontmatter)
- `mandatory_review`: `true | false`
- `review_triggers`: explicit subset of `blast_radius | adversarial_claim | deciding_measurement | architecture` (the gate that defines these is `shared/protocol.md` § Mandatory Review Behavior — its one home)
- `parallel_safe`: `true | false`
- `direct_lane_work_allowed`: default `false`
- `operator_approved`: `true | false` (must be `true` for any `operator_gate` work)

`ROUTE_PROFILE=<profile_id>` on `scripts/send-task.sh` writes optional `route_profile`
frontmatter for one dispatch. It overrides the selected tier's profile without changing the
runtime map; omission preserves existing selection. The profile must exist in
`shared/registries/profiles.tsv` and belong to the packet's `to_model` lane. Registry
rows with `usage: native-fallback-only` are refused as standing dispatch profiles
by the shared profile resolver used by the wrapper, dispatcher, and supervisor. A profile
that differs from the map's resolved profile requires an explanatory, non-`none`
`model_override_reason` (`MODEL_OVERRIDE_REASON` in the wrapper). Tier, adapter,
anti-affinity, and reviewer guards still apply.

### Dispatch is blocked when

- specialist is unknown or missing from the runtime map
- `to_model` or `review_model` is invalid
- `to_model` differs from the map without `model_override_reason`
- `mandatory_review` disagrees with the packet's validated `review_triggers`
- `mandatory_review: true` has `review_model: none`
- normalized `review_model` equals `to_model` for mandatory review, or otherwise violates distinct-family `anti_affinity`
- a deletion manifest is present without `operator_approved: true`; for other held categories, `operator_approved` records policy consent but does not grant ordinary worker action-time authority
- write scopes overlap in-flight work

Explicit operator approval is required by policy for every `operator_gate` action enumerated by Hard Rule 6. Ordinary worker admission denies declared held-category authority; deletion alone also has the file-exact integration gate described in `shared/protocol.md`.

## 8. Pointers

- Work types: `shared/specialist-runtime-map.tsv` (machine source of truth).
- Packet fields and review policy live in `shared/protocol.md`.

## 9. Dispatch shape

- **Single:** one specialist, one lane, one task and artifact.

Every board dispatch is a single packet with its own registry record, artifact, response, and verification
contract. Cross-lane comparison is controller-authored as multiple ordinary single packets. When those packets
must prove they answered the same frozen question, the controller may stamp the same general
`swarm_spec_sha256` provenance pin on each; the pin creates no parent record, child transport, or synthetic diff.

## 10. Review and risk

A build packet declares `risk: []` for work that touches neither money nor a live system. Otherwise list `money`, `live_system`, or both. The dispatcher also checks the write scope. Security, money and live-system work require a second opinion at every speed. Assign it to a different model family and declare the relevant review triggers. A worker cannot approve its own work.
