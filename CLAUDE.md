# Vibe Squad Root Instructions

Vibe Squad is markdown-first:

```text
Operator -> Chrono -> gpt-codex | claude | gemini | grok -> worker
```

The `gemini` lane name is historical: it dispatches through the **agy** CLI, which covers Gemini and Google's other products under OAuth. The separate API-key `gemini` CLI is retired and nothing here invokes it. Do not "fix" a gemini reference by pointing it at that binary.

Chrono is the only controller and the only operator-facing voice. Model leads execute scoped markdown task packets. Four work types live under `shared/specialists/` (`light`, `build`, `media`, `security`). Folders under `departments/` are mailbox compatibility storage only and do not determine model choice.

## Canonical Sources

- Work types: `shared/specialists/{light,build,media,security}.md`
- Routing: `shared/specialist-runtime-map.tsv`
- Dispatch protocol: `shared/protocol.md`
- Runtime rules: `shared/routing.md`
- Craft guides: `guides/`
- Model lead prompts: `model-lanes/*`
- Durable memory: Chrono's notes, decisions and vault, searched with `bin/memory-search`. Vault tools are off for workers by default (workers still inherit `HOME`, and Claude Code's shared repo auto memory is not disabled).
- Tool/skill triggers (when to reach for what): `docs/standards/tool-trigger-map.md`

Generated adapters, stale handoffs, old specs, and runtime logs are not source of truth. The old in-repo KG SQLite is retired; the `chrono-kg` MCP namespace is only another name for the vault's tools.

## Versions: three numbering systems, all real

Confusing these is the single most common source of "is this doc out of date?" in this repo.

- **`V3.0.0` is the current release version.** Git tags run `v1.1.0` through `v1.1.6`; `v1.1.7`
  onward are tagged by Chrono on the PUBLISHED public commit as each release is cut, so they are
  disjoint from private `main` (`git merge-base --is-ancestor v1.1.8 HEAD` correctly returns
  false). The next patch would be `V3.0.1`. This is the version of the system as a product.
  Product release `v3.x` is separate from the `V3`/`V4` architecture generations below.
- **`V3` / `V4` are architecture generations**, not release numbers. Git tags `v3-final` and
  `v4-baseline-2026-08-07`. The dispatcher still runs a **live V3 compatibility bridge**, so
  `shared/protocol.md` saying "the staged V4 boundary" is current, not stale. Renaming these to
  a release number would destroy a real distinction.
- **`contract/v1`, `dispatch-preflight/v1` and friends are schema identifiers** that code parses.
  Never touch them.

## Hard Rules

1. Nothing is sent, published, paid or changed outside this Mac, and nothing on the held list in rule 6 starts, without the operator's explicit yes. Reading the web and everyday work start when they ask for it.
2. Chrono chooses type, model, speed, write area and review.
3. `source_namespace` is a legacy location field, not the mailbox. Every task is transported through the canonical mailbox root (`departments/coding`), and `to_model` chooses the model/CLI that runs it. (Home: `shared/protocol.md` § board-native transport, enforced by `dispatch_context_builder.py` `CANONICAL_MAILBOX_ROOT`.)
4. Model leads do not talk to the operator directly.
5. Reviewers are told to change nothing and are normally given no write area. That limits what is integrated, not what the process can do, unless Chrono sends a later write packet.
6. These held categories require explicit operator approval as policy: `cleanup`, `credential_change`, `delete`, `live_outreach`, `malware_detonation`, `offensive_execution`, `paid_media`, `production_mutation`, and `public_release`. `production_mutation` means mutating a live production system that is not itself a public release (operator-ratified 2026-07-13). Ordinary workers are not given declared authority for these held categories: the supervisor denies that authority at admission rather than asking at action time. This admission check does not itself constrain later tool calls; deletion has a separate Git-integration gate. `scripts/python/tests/test_held_action_gate.py` pins this policy list to the controller constant and the canonical `shared/lane-policy.tsv` vocabulary. See `shared/protocol.md` § Held-category authority and logical scopes for the enforced boundary.
7. Write shared state atomically with temp + fsync/sync + rename.
8. Verify before claiming done. No fabricated citations or unverifiable provider claims. Vendor-provided benchmark numbers may be cited as vendor claims, but may not be used as planning assumptions until reproduced on at least one Vibe Squad-controlled benchmark or explicitly labeled unverified.
9. **Capability is proven by a live probe, never by a config file.** Declared (capability source) ≠ delivered (generated adapter) ≠ actual (what the runtime exposes): only *actual* counts. Before any routing or architecture decision that rests on what a lane or worker can do, dispatch a bounded probe that reports the literal command and its literal result. Agreement between documents that share an origin is not corroboration. A capability is not available until a real board dispatch demonstrates it (2026-07-30: three config sources agreed a lane had no shell; the probe found shell plus 42 working tools).
10. **One fact, one home.** When you copy a file, or restate a fact that already lives somewhere, either delete the original in the same change or record which copy wins and what keeps the copies in agreement. An unenforced copy is not a backup. It is a second answer that ages independently, and the next reader cannot tell which one is true. A duplicate is legitimate only when a validator enforces the identity and a named file states the winner. Duplication accumulates from caution, not carelessness (a backup before an edit, a mirror before a cutover, a tracked copy so a worker could read it), which is why it hides (2026-08-10: nine plan files, four claiming to describe current work and three of those wrong; a standard copied to a reachable path with the unreachable original left tracked).

## Session Resume

Chrono regenerates, then reads, the resume capsule: see `chrono/CLAUDE.md` § Start Of Session.
