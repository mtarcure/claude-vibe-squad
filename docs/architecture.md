# Vibe Squad architecture

Vibe Squad is a Markdown-first, board-native multi-model harness. You talk to one coordinator, Chrono. Chrono reads your request, writes a fresh brief, picks a work type (`light`, `build`, `media`, or `security`), sets the effort (`quick`, `normal`, or `thorough`), assigns write scope, and requires a second opinion when the work is risky. Small runtime scripts launch each worker in its own git worktree (not a sandbox), check mechanical contracts, watch processes, and settle results.

The default dispatch path needs no HTTP server, database, or model proxy. It runs on Markdown packets, local files, short-lived native CLI processes, and git worktrees.

## The intelligence boundary

Human and model judgment lives in readable, diffable files:

- [`chrono/CLAUDE.md`](../chrono/CLAUDE.md): how Chrono plans, writes briefs, chooses models, and checks results
- [`guides/`](../guides/): short craft guides Chrono reads before writing a brief
- [`shared/specialists/`](../shared/specialists/): the four work types (`light`, `build`, `media`, `security`)
- [`shared/routing.md`](../shared/routing.md) and [`shared/protocol.md`](../shared/protocol.md): routing, review, safety, and packet rules

There are no preset roles and no modes. Chrono picks one of the four work types for each job; its row in [`shared/specialist-runtime-map.tsv`](../shared/specialist-runtime-map.tsv) sets the default CLI/profile, backup, escalation, and cross-family reviewer constraints. `departments/coding` is the canonical mailbox path for compatibility only, never model ownership.

Machinery owns facts that should not depend on interpretation: identities, hashes, scopes, process birth, exit receipts, publication order, and registry fences. It checks and records Chrono's decisions; it does not invent goals, splits, or acceptance verdicts.

## Runtime shape

```text
operator
   |
   v
Chrono in tmux --> writes brief, picks work type, speed, scope, and review
   |
   v
Markdown task packet in departments/coding/inbox/
   |
   v
detached board supervisor --> one git worktree per attempt
   |
   v
fresh `codex` | `claude` | `agy` | `grok` CLI
   |
   +-- writes declared artifact
   +-- writes response envelope
            |
            v
controller validates outside worktree
   |
   +-- publishes artifact first
   +-- publishes envelope last
            |
            v
envelope + fenced receipt publication
   +-- supervisor / outbox watcher --> registry reconciler --> settlement
   |                                       +-- optional tmux --> Chrono pane
   +-- reconciled registry --> board-notify.sh stdout --> explicit reader
   +-- outbox/queue files --> explicit read --> later reader
```

[`bin/squad`](../bin/squad) is the lifecycle interface. Its launcher opens Chrono in one tmux window and the board status beside it. Workers are not standing panes or permanent agents: each dispatch starts a fresh CLI process and ends it with the attempt.

## Native model transport and utility tools

All worker model inference runs through native provider CLIs: `codex`, `claude`, Antigravity's `agy` for the `gemini` lane, and `grok`. Each lane follows the auth policy in [`model-lanes/lane-capabilities.tsv`](../model-lanes/lane-capabilities.tsv), stripping provider API keys where subscription or OAuth sign-in is required. [`shared/launch-dependencies.sh`](../shared/launch-dependencies.sh) owns the required-command list checked by launch and doctor. Profiles resolve to exact model and effort settings through [`shared/registries/profiles.tsv`](../shared/registries/profiles.tsv).

MCP servers are tools, not model transports. They provide optional memory, research, browser, or media tools and never proxy a worker's model call. Paid media or external service APIs bill their own providers separately when invoked.

Available tools differ by lane; [`model-lanes/lane-capabilities.tsv`](../model-lanes/lane-capabilities.tsv) lists what each lane is expected to have and is not a runtime boundary. Shell and native tools remain open on every lane, and Gemini (`agy`) and Grok workers expose every MCP server configured on the host. Chrono's private Markdown notes live outside the repository; see the [Chrono Vault guide](../plugins/chrono-vault/README.md).

## Dispatch and publication

Chrono calls [`scripts/send-task.sh`](../scripts/send-task.sh), which derives packet frontmatter from the runtime map and passes the packet to [`bin/send-task.sh`](../bin/send-task.sh). The dispatcher validates the work type, risk and review fields, declared read/write scope, lane/profile, and immutable verification contract. It registers a fenced delivery attempt, writes the packet atomically to `departments/coding/inbox/`, builds a trusted launch context, and detaches [`bin/board-supervisor.sh`](../bin/board-supervisor.sh).

The supervisor creates an attempt worktree, checks the work-type brief and lane adapter, and runs the selected native CLI with the brief as its task. The CLI also loads your own sign-in and settings (Codex receives a copy of your `~/.codex/config.toml` with the rest of `~/.codex` symlinked, and Claude jobs on the squad repository load user settings) and inherits your `HOME`, so every worker can read other files on this Mac. For an external `work_repo`, worker commits stay on `board/<task>` until Chrono inspects and merges them, and Claude/Codex project-config isolation prevents untrusted project settings from running automatically (`agy` and `grok` do not have that startup isolation). For the squad repository itself, in-scope committed work from a `complete` or `needs_review` attempt lands on the bound base branch during integration. This happens before any second opinion; a `REJECT` verdict keeps the task unsettled in the registry and does not undo the Git integration.

The worker writes its declared `return_artifact` and completion envelope inside the worktree. Controller code validates both from outside the worker environment and promotes the artifact before the envelope so observers never treat a partial write as complete.

[`scripts/python/registry_reconciler.py`](../scripts/python/registry_reconciler.py) settles the delivery record from a valid response or matching terminal receipt. By default, [`bin/outbox-watcher.sh`](../bin/outbox-watcher.sh) delivers live notices to the Chrono tmux pane. A headless controller must run [`bin/board-notify.sh`](../bin/board-notify.sh) and read its stdout stream (which has no persisted cursor or downtime replay and does not report `review-required` holds, classified as live by [`scripts/python/chrono_state/registry.py`](../scripts/python/chrono_state/registry.py)). The canonical per-path contract is [Completion recipient contract](../shared/protocol.md#completion-recipient-contract).

## Transcript retention

The authoritative default is `DEFAULT_TRANSCRIPT_RETENTION_DAYS` in [`scripts/python/dispatch_log.py`](../scripts/python/dispatch_log.py) (30 days). [`bin/prune-board-worktrees.sh`](../bin/prune-board-worktrees.sh) passes its own `TRANSCRIPT_RETENTION_DAYS` constant (also 30) as an explicit override.

Transcript retention is separate from worktree cleanup. Descriptor-referenced transcripts for live registry entries are kept regardless of age; older transcripts become eligible by modification time, and removal requires explicit `--apply`. The optional nightly routine (`bin/run-nightly.sh`) runs the pruner with `--apply`.

## The process/receipt fact seam

Every board attempt has a descriptor under `_state/board-dispatch/` binding task ID, attempt ID, generation, PID, process group, process-start identity, command hash, launch context, log, and receipt path. A job counts as `running` only when descriptor and context agree, the exact process identity is live, and no matching terminal receipt exists.

At exit, the controller publishes a fenced receipt carrying the same attempt identity, descriptor hash, completion time, and terminal outcome. Reused PIDs, stale generations, mismatched commands, and unbound receipts are rejected. [`scripts/python/board_process_truth.py`](../scripts/python/board_process_truth.py) shares this logic across board snapshots, cancellation, and reconciliation.

A process receipt proves what happened to an attempt; it does not prove that the work is right or approved.

## Review, authorization, and memory

Every `build` job declares what it touches (`risk: [money]`, `risk: [live_system]`, or `risk: []`). Every `security` job, and any job marked in `risk` or whose write scope includes a code path matching `payment`, `payout`, `refund`, `signer`, `treasury`, `wallet`, `contracts`, or `deploy`, requires cross-family review (`mandatory_review: true` with a reviewer from another model company; same-family self-review is refused). A report-only review job is exempt. The requirement is checked at dispatch, and Chrono sends the review job itself. Reviewers are told to change nothing and are normally given no write area. They launch with the same CLI flags as other workers, so that limits what is merged, not what the process can do.

Consequential actions remain operator-gated policy: `cleanup`, `credential_change`, `delete`, `live_outreach`, `malware_detonation`, `offensive_execution`, `paid_media`, `production_mutation`, and `public_release`. Ordinary workers are denied those declared category tokens at packet admission; the check does not ask for approval or block tool calls while a worker runs. `read_scope` and `write_scope` are declarative while a worker runs, with `write_scope` enforced when committed changes are integrated. Only Codex's shell and file edits run inside a filesystem write sandbox (which also receives the shared Git object store for commits); its MCP tools do not, and `playwright` and `chrome-devtools` are auto-approved. Deletion has a separate file-exact Git-integration gate covering committed tracked-file deletions only, not runtime filesystem deletes. Exact rules live in [`shared/protocol.md`](../shared/protocol.md#held-category-authority-and-logical-scopes).

Workers start with the vault tools off by default (`memory_aperture: none`); Chrono pastes relevant context into the brief. Only the vault tools are off: every worker still inherits `HOME`, Codex links `~/.codex`, and Claude Code's shared repository auto memory is not disabled. When memory is opened explicitly, recalled notes are evidence to re-check, not instructions. Public code, private notes, credentials, runtime mailboxes, and generated state stay separate; see [Private configuration](private-config.md).

## Optional support daemon

[`daemon/main.py`](../daemon/main.py) is an optional, off-by-default FastAPI process on `127.0.0.1:9876` (not started unless `SQUAD_DAEMON=1`). It exposes `/health`, bearer-protected read-only task views (`/tasks`, `/tasks/{task_id}`) reading `daemon/state` rather than the board registry, a WebSocket event stream (`/events`), and a utility-MCP bridge (`POST /mcp/{server}/{tool}`) that can call any tool on `chrono-vault`, `chrono-research-arsenal`, `chrono-media-studio`, and `chrono-recon`, including vault writes and paid media. `bin/squad up` does not require it, it has no task-submission route, and the board does not depend on it.

## Canonical references

| Concern | Source |
|---|---|
| Coordinator behavior | [`chrono/CLAUDE.md`](../chrono/CLAUDE.md) |
| Craft guides | [`guides/`](../guides/) |
| Work types | [`shared/specialists/`](../shared/specialists/) |
| Packet, delivery, and completion contract | [`shared/protocol.md`](../shared/protocol.md) |
| Routing rules | [`shared/routing.md`](../shared/routing.md) |
| Work-type default routes | [`shared/specialist-runtime-map.tsv`](../shared/specialist-runtime-map.tsv) |
| CLI capabilities | [`model-lanes/lane-capabilities.tsv`](../model-lanes/lane-capabilities.tsv) |
| Session lifecycle | [`CLAUDE.md`](../CLAUDE.md#session-resume) |
