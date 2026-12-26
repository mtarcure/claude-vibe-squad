# Squad API & Feature Catalog

Verified-from-Capability-Inventory list of every API, native CLI feature, and MCP available to the squad. The four work type briefs (`shared/specialists/*.md`) may only cite entries marked `verified: yes` here. Entries marked `needs-research` are a research backlog and block nothing.

> **Authoritative catalog.** This file (`shared/api-catalog.md`) is the **single source of truth** for tool/MCP/API citations — `bin/validate-specialists.sh` gates `required_tools` / `preferred_tools` against the `verified: yes` entries here. `shared/tool-catalog.md` is a convenience quick-reference index only; **if the two disagree, this file wins** and the index must be corrected to match.

Last full inventory: 2026-05-02. A date and version show what the maintainer saw on one Mac; check them on yours.

---

## Schema

Every entry in this catalog uses this shape:

```markdown
### <feature/MCP/API name>
- url: <URL or N/A>
- access: <Pro/Max/Team/Enterprise/Public/Subscription>
- specialists: <work types: light, build, media, security>
- verified: yes / no / needs-research
- last_checked: <YYYY-MM-DD>
- test_reference: <command or doc-citation that proves this works — REQUIRED if verified: yes>
- notes: <brief usage notes>
- research_task: <if needs-research, what investigation is needed>
```

### Capsource availability vocabulary

This catalog's `verified:` field is for human-readable API/CLI/MCP entries. The
machine-readable source per work type (`model-lanes/specialist-lane-capabilities.v1.json`)
uses a separate `availability` field, defined authoritatively in
`scripts/python/specialist_capability_source.py` (`AVAILABILITY_SEMANTICS`). The
Wave 1 registry-accuracy pass (2026-07-26) split the old catch-all `uninstalled`
bucket — which conflated five unrelated conditions — into typed states. Only the
first two are *usable-as-live* (projected into adapters and the runtime-map tool
summary and required to pass the live existence gate); every other state is
tracked but never projected.

| availability | usable | meaning |
|---|---|---|
| `available` | yes | live on this lane; existence-proven (inventory / registry / this catalog / PATH) |
| `installed-skill-root` | yes | skill present in an installed skill root (skills only) |
| `mcp-operation` | no (projected via provider) | an MCP tool operation; usable only through its provider MCP |
| `harness-only` | no | harness capability behind a runtime-map approval gate |
| `pending-restart-activation` | no | staged MCP awaiting a lane restart |
| `probe-failed` | no | a real liveness probe failed; not usable until re-probed |
| `uninstalled` | no | genuinely absent on this lane and installable in principle |
| `authored:stub` | no | a real `shared/skills/` markdown file exists but is a `status:stub` draft; author it before it is invokable |
| `needs-operator-install` | no | installable only by an explicit operator action (large/GUI/licensed/credentialed) |
| `platform-unavailable` | no | OS-impossible on this host (e.g. Linux-only `perf` on darwin); can never be installed here |
| `project-dependency` | no | a language/stdlib/manifest dependency resolved inside a target project's runtime, not a squad host tool |
| `superseded` | no | dead or duplicated; a live capability already covers it — do not install |

The paired `evidence` field records the basis (e.g. `shared-skills:stub`,
`platform-incompatible`, `project-dependency`, `superseded`,
`operator-install-required`, `lane-not-wired`, `pending-reprobe`, `host-PATH`).

Wave 3 (2026-07-26) added two **invocation-contract** evidence kinds. `host-PATH`
asserts that a binary spelled like the capability id answers on the shell PATH;
for capabilities that are installed and usable but *not* reachable that way,
claiming `host-PATH` would be the same class of mislabel Wave 1 removed. The
evidence kind therefore names the only interface that actually reaches them, and
the matching §12 entry carries the literal command:

| evidence | meaning | §12 subsection |
|---|---|---|
| `repo-venv-interpreter` | a Python library importable **only** via `<repo>/.venv/bin/python`; host `python3` cannot import it and no binary of the id's name exists | *Repo-venv data/extraction stack* |
| `host-app-bundle` | a macOS `.app` bundle with no PATH-resolvable binary of the id's name; launched via `open -a` | *Host-resolved dev/ops tools* |

---

## 1. Anthropic / Claude

Claude Code CLI flags — verified live via `claude --help` capture and targeted live-flag tests on 2026-05-02. Subscription (OAuth) auth via the env-drop pattern (`env -u ANTHROPIC_API_KEY`).

### claude --effort {low,medium,high,xhigh,max}
- url: N/A (CLI flag)
- access: Max
- specialists: all four work types on the Claude lane
- verified: yes
- last_checked: 2026-05-02
- test_reference: `env -u ANTHROPIC_API_KEY claude --effort xhigh -p "echo test"` returned exit 0 with successful prompt completion (model produced an "★ Insight" block)
- notes: Reasoning-effort selector. `xhigh` and `max` reserved for hardest work; `medium` is sane default for routine.

### claude --model <model>
- url: N/A (CLI flag)
- access: Max
- specialists: all four work types on the Claude lane
- verified: yes
- last_checked: 2026-05-02
- test_reference: `env -u ANTHROPIC_API_KEY claude --model opus -p "ok"` returned exit 0 with model output
- notes: Accepts aliases (`opus` / `sonnet` / `haiku`) and full names (e.g. `claude-sonnet-4-6`).

### claude --mcp-config <configs...>
- url: N/A (CLI flag)
- access: Max
- specialists: board dispatch harness (per-spawn MCP scoping)
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` lines describing flag accept JSON files OR JSON strings, space-separated
- notes: Used to scope MCP set per-launch. Combine with `--strict-mcp-config` to ignore other configs.

### claude --strict-mcp-config
- url: N/A (CLI flag)
- access: Max
- specialists: board dispatch harness
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` text "Only use MCP servers from --mcp-config, ignoring all other MCP configurations"
- notes: Pairs with `--mcp-config`. Use when a worker must be deterministically scoped to a tool subset.

### claude --permission-mode {acceptEdits,auto,bypassPermissions,default,dontAsk,plan}
- url: N/A (CLI flag)
- access: Max
- specialists: board dispatch harness, all headless invocations
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` enum capture
- notes: Headless writes need `acceptEdits` (or `bypassPermissions` for fully unattended).

### claude --add-dir <directories...>
- url: N/A (CLI flag)
- access: Max
- specialists: any worker that needs filesystem access outside cwd
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture
- notes: Whitelist additional directories for file access.

### claude --worktree [name] (alias -w)
- url: N/A (CLI flag)
- access: Max
- specialists: build (feature work, plans, refactors)
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` text "Create a new git worktree for this session"
- notes: Native worktree spawn — preferred over manual `git worktree add` for isolated work.

### claude -p / --print
- url: N/A (CLI flag)
- access: Max
- specialists: all headless dispatch (board-supervisor.sh, dispatch-toolkit.sh)
- verified: yes
- last_checked: 2026-05-02
- test_reference: Used in test invocations above (`claude -p "ok"`)
- notes: Non-interactive mode. Required for any subprocess dispatch.

### claude --append-system-prompt <prompt>
- url: N/A (CLI flag)
- access: Max
- specialists: board dispatch harness (used to inject the work type brief)
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture
- notes: How each worker gets its work type brief.

### claude --allowedTools / --allowed-tools <tools...>
- url: N/A (CLI flag)
- access: Max
- specialists: board dispatch harness (least privilege per job)
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture
- notes: Restrict tool set for a launch. Pair with `--strict-mcp-config` for deterministic sandboxing.

### claude --agents <json>
- url: N/A (CLI flag)
- access: Max
- specialists: dispatching-parallel-agents harness
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture; "Defines custom agents"
- notes: Inline agent definitions. Useful for fan-out where roles aren't already on disk.

### claude --bare
- url: N/A (CLI flag)
- access: Max
- specialists: minimal-mode probes (parity-probe), capability inventory
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture; "Minimal mode skipping hooks/LSP/plugins/keychain/CLAUDE.md auto-discovery"
- notes: Reproducibility tool — strips host config to isolate behavior under test.

### claude --json-schema
- url: N/A (CLI flag)
- access: Max
- specialists: structured-output workflows, validators
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture
- notes: Constrain headless output to a schema for downstream parsing.

### claude --from-pr
- url: N/A (CLI flag)
- access: Max
- specialists: light (code review), ultrareview workflow
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture
- notes: Seed session from a PR diff.

### claude --ide
- url: N/A (CLI flag)
- access: Max
- specialists: IDE-bound interactive sessions only
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` text "Auto-connect to IDE if exactly one available"
- notes: Not used in headless squad pipelines.

### claude --chrome / --no-chrome
- url: N/A (CLI flag)
- access: Max
- specialists: claude-in-chrome integration only
- verified: yes
- last_checked: 2026-05-02
- test_reference: `claude --help` capture
- notes: Toggles Claude-in-Chrome bridge per session.

### claude ultrareview (subcommand, NOT a flag)
- url: N/A (subcommand)
- access: Max (cloud-hosted, requires auth)
- specialists: light (code review)
- verified: yes-as-subcommand
- last_checked: 2026-05-02
- test_reference: `claude --help` Commands block lists `ultrareview` — "Run a cloud-hosted multi-agent code review of the current branch (or a PR number / base branch) and print the findings"
- notes: It is a SUBCOMMAND (`claude ultrareview ...`), not a `--ultrareview` flag. Spec drift fixed during Capability Inventory.

### claude mcp / claude plugin / claude doctor / claude install / claude auth / claude agents
- url: N/A (subcommands)
- access: Max
- specialists: build (harness audits), bootstrap helpers
- verified: yes-as-subcommand
- last_checked: 2026-05-02
- test_reference: `claude --help` Commands block
- notes: Management surface — generally invoked by harness scripts, not by workers directly.

### Claude Design (claude.ai/design)
- url: https://claude.ai/design
- access: Max
- specialists: build, media
- verified: yes
- last_checked: 2026-05-02
- test_reference: claude.ai/design opened with a subscription
- notes: Web-app surface for design generation.

### Claude Computer Use API
- url: https://docs.anthropic.com/en/docs/build-with-claude/computer-use
- access: API-only, metered
- specialists: build
- verified: needs_tool
- last_checked: 2026-07-17
- test_reference: a lane probe found no Claude CLI flag and no live computer-use tool in the lane surface.
- notes: API-only and metered. Browser MCP verification does not establish Computer Use API access; configure and authorize a distinct API route before use.

---

## 2. OpenAI / Codex

Codex CLI flags — verified live via `codex --help` capture and targeted live-flag tests on 2026-05-02. Subscription (ChatGPT login) auth via the env-drop pattern (`env -u OPENAI_API_KEY`).

### codex -c <key=value>
- url: N/A (CLI flag)
- access: Subscription (ChatGPT login)
- specialists: all four work types on the Codex lane
- verified: yes
- last_checked: 2026-05-02
- test_reference: `codex --help` capture; dotted-path nested override; value parsed as TOML with literal-string fallback
- notes: Generic config override. Most-used: `-c model_reasoning_effort=<level>`.

### codex -c model_reasoning_effort=high
- url: N/A (CLI config override)
- access: Subscription
- specialists: build and light jobs that need high effort
- verified: yes
- last_checked: 2026-05-02
- test_reference: `env -u OPENAI_API_KEY codex exec -c model_reasoning_effort=high "echo test"` printed `reasoning effort: high` in startup banner and returned exit 0
- notes: This is the codex equivalent of claude's `--effort`. Confirmed via banner output.

### codex -m / --model <MODEL>
- url: N/A (CLI flag)
- access: Subscription
- specialists: all four work types on the Codex lane
- verified: yes
- last_checked: 2026-05-02
- test_reference: `codex --help` capture
- notes: Model selector.

### codex -s / --sandbox <SANDBOX_MODE> {read-only,workspace-write,danger-full-access}
- url: N/A (CLI flag)
- access: Subscription
- specialists: any Codex worker that writes files
- verified: yes
- last_checked: 2026-07-17
- test_reference: a lane probe verified all three enum values and a live `-s read-only` run; the sandbox denied cache creation while permitting scoped reads.
- notes: This is the canonical Codex sandbox-policy flag entry (around this section); line 52 is a Claude MCP-config flag and is not a Codex sandbox reference. Mode selection does not waive task scope or approval gates.

### codex -a / --ask-for-approval <APPROVAL_POLICY> {untrusted,on-request,never}
- url: N/A (CLI flag)
- access: Subscription
- specialists: headless dispatch
- verified: yes
- last_checked: 2026-05-02
- test_reference: `codex --help` enum capture
- notes: `on-failure` is deprecated. Use `never` for fully unattended runs.

### codex --add-dir <DIR> / -C / --cd <DIR>
- url: N/A (CLI flags)
- access: Subscription
- specialists: Codex workers that need several directories
- verified: yes
- last_checked: 2026-05-02
- test_reference: `codex --help` capture
- notes: Filesystem-scope expansion.

### codex --search
- url: N/A (CLI flag)
- access: Subscription
- specialists: light
- verified: yes
- last_checked: 2026-07-17
- test_reference: a lane probe ran a read-only official-source query, emitted a real `web_search` action, and returned the matching Python.org release URL.
- notes: Native web search via OpenAI Responses API; verified for the scoped read route.

### codex --enable <FEATURE> / --disable <FEATURE>
- url: N/A (CLI flag)
- access: Subscription
- specialists: feature-toggle harness
- verified: yes
- last_checked: 2026-05-02
- test_reference: `codex --help` capture; equivalent to `-c features.<name>=true|false`
- notes: Feature flag toggles.

### codex exec (alias e)
- url: N/A (subcommand)
- access: Subscription
- specialists: all headless codex dispatch
- verified: yes-as-subcommand
- last_checked: 2026-05-02
- test_reference: `codex --help` Commands block "Run Codex non-interactively"
- notes: Primary subcommand for the board-supervisor codex path.

### codex review
- url: N/A (subcommand)
- access: Subscription
- specialists: light (code review)
- verified: yes-as-subcommand
- last_checked: 2026-07-17
- test_reference: a lane probe ran a live read-only commit review and returned structured inspection events with no findings.
- notes: Native code-review subcommand. It is a mechanics overlay, not a substitute for an independent reviewer. Current parser caveat: `--commit SHA` plus a custom prompt is rejected, so commit-target review must omit custom instructions.

### codex mcp / codex mcp-server
- url: N/A (subcommands)
- access: Subscription
- specialists: build (harness audits), bootstrap helpers
- verified: yes-as-subcommand
- last_checked: 2026-05-02
- test_reference: `codex --help` Commands block; `codex mcp-server` = "Start Codex as an MCP server (stdio)"
- notes: Codex can also act as an MCP server.

### codex plugin
- url: N/A (subcommand)
- access: Subscription
- specialists: build
- verified: yes-as-subcommand
- last_checked: 2026-05-02
- test_reference: `codex --help` Commands block "Manage Codex plugins"
- notes: Codex plugin management surface.

### codex resume / codex fork
- url: N/A (subcommands)
- access: Subscription
- specialists: any Codex worker resuming a long task
- verified: yes-as-subcommand
- last_checked: 2026-05-02
- test_reference: `codex --help` Commands block (session continuation)
- notes: Session continuation primitives.

### codex sandbox
- url: N/A (subcommand)
- access: Subscription
- specialists: security (sandbox provisioning)
- verified: partial
- last_checked: 2026-07-17
- test_reference: a lane probe verified the wrapper schema, but a smoke test failed closed because the active configuration has no required permissions profile.
- notes: Wrapper existence is verified; enforcement is not. Configure a named permissions profile and run a denial smoke before relying on this route. The top-level `codex -s/--sandbox` runner control is independently verified above.

### codex --oss / --local-provider {lmstudio,ollama}
- url: N/A (CLI flag)
- access: Public (local provider)
- specialists: local model experiments
- verified: yes
- last_checked: 2026-05-02
- test_reference: `codex --help` capture
- notes: Routes to local OSS providers instead of OpenAI cloud.

### codex cloud (EXPERIMENTAL)
- url: N/A (subcommand)
- access: Subscription
- specialists: async-task workflows (potential)
- verified: yes for CLI interface only; entitlement needs a local authorized check
- last_checked: 2026-07-21
- test_reference: `codex cloud --help` exposed `exec/status/list/apply/diff`
- notes: Experimental async CLI interface. Entitlement and list/read access require a local authorized check; task submission and applying cloud diffs remain separately scope- and mutation-gated.

### Codex Cloud Agents (async)
- url: https://chat.openai.com/codex (web)
- access: Subscription (ChatGPT Plus or higher)
- specialists: long-running coding tasks (if available)
- verified: needs-research — entitlement requires a local authorized check
- last_checked: 2026-07-21
- test_reference: `codex cloud --help` documents the CLI interface only
- research_task: verify entitlement and read access locally under authorization, then separately authorize a bounded task submission and result/apply check before claiming end-to-end execution
- notes: CLI help does not establish account access, web UI availability, or the create/apply lifecycle.

### Codex native macOS computer use
- url: https://platform.openai.com/docs/guides/computer-use
- access: API/Plus tier (uncertain)
- specialists: build
- verified: needs-research
- last_checked: 2026-05-02
- research_task: verify access path from codex CLI; is computer use a CLI surface or API-only?
- notes: Whether the Codex CLI exposes computer use at all is unconfirmed.

### OpenAI direct API credential
- access: Metered direct API; separate from Codex subscription authentication
- specialists: build, only under an explicitly budgeted provider route
- verified: partial — requires `OPENAI_API_KEY`; no provider request has been made
- last_checked: 2026-07-21
- test_reference: name-only credential check (2026-07-21); no value printed, no provider request
- notes: Credential presence is not endpoint/model/spend authorization. Keep direct calls disabled until a task supplies an allowlist and numeric ceiling.

---

## 3. Google / Gemini

### Gemini direct API credential
- access: Metered direct API; separate from the `agy` lane's personal OAuth
- specialists: build and approved media wrappers only
- verified: partial — requires `GEMINI_API_KEY` or `GOOGLE_API_KEY`; no provider request has been made
- last_checked: 2026-07-21
- test_reference: name-only credential check (2026-07-21); no value printed, no provider request
- notes: Credential presence does not prove a model or operation. Direct calls remain behind provider/model allowlists and numeric spend ceilings.

The `gemini` routing lane runs through Antigravity's `agy` CLI under personal
OAuth. The standalone `gemini` CLI and its API-key launch path are retired.
The surface below was captured literally with
`env -u GEMINI_API_KEY -u GOOGLE_API_KEY agy --help` on 2026-09-01; `agy`
reported version 1.1.23 and the help command exited 0.

### agy --model <model>
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: all four work types on the Gemini lane
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: The board passes the literal `model_id` owned by [the profile registry](registries/profiles.tsv). The historical verification above proves the flag, not access to every model.

**Configured routing:** Gemini 4 “Neon” is bound in configuration as the standard
`gemini` model via profiles `gemini.neon.high` and `gemini.neon.medium` in
[the profile registry](registries/profiles.tsv). A configured binding does not
establish provider entitlement or role performance. Consult the
[official Antigravity CLI reference](https://antigravity.google/docs/cli/reference/)
for the provider interface and verify access with a current authorized probe.

Resolve active
bindings from the [canonical runtime map](specialist-runtime-map.tsv) and
[profile registry](registries/profiles.tsv). Role performance and cost benefits
remain unmeasured.

Activation requires a provider-advertised exact ID, a fixed-output board canary
with requested/effective-model evidence, and representative role/tool tests.
Only then update scoped profiles, runtime bindings and generated adapters, and
run validators while preserving cross-family review, backups and safety gates.
Configuration alone cannot qualify Argon.

### agy --effort {low,medium,high,xhigh,max}
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: direct Antigravity sessions
- verified: yes-as-flag
- last_checked: 2026-10-26 (agy 1.4.7)
- test_reference: `agy --help @ 2026-10-26 (agy 1.4.7): exit-0` (historical: `agy--help@2026-09-01:exit-0`)
- notes: The board rail currently selects a profile model (`--effort` is also passed when configured by the lane launcher).

### agy --print / --prompt <text>
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: headless gemini-lane dispatch
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Non-interactive single-prompt mode.

### agy --mode {accept-edits,auto,plan}
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: headless gemini-lane dispatch
- verified: yes-as-flag
- last_checked: 2026-10-26 (agy 1.4.7)
- test_reference: `agy --help @ 2026-10-26 (agy 1.4.7): exit-0` (historical: `agy--help@2026-09-01:exit-0`)
- notes: Board dispatch does not pass this flag; memory distillation uses `plan`.

### agy --add-dir <directory>
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: board dispatch harness
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Adds a workspace directory; repeatable.

### agy --dangerously-skip-permissions
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: board dispatch harness
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Suppresses provider permission prompts; repository gates remain authoritative.

### agy --sandbox
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: bounded probes and direct sessions
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Enables Antigravity terminal restrictions.

### agy --json-schema <schema>
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: structured-output workflows
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Accepts a schema string or schema-file path.

### agy --output-format {text,json,stream-json}
- url: N/A (CLI flag)
- access: Personal OAuth
- specialists: structured-output workflows
- verified: yes-as-flag
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: The board currently requests text output.

### agy mcp {add,remove,list,enable,disable}
- url: N/A (subcommand)
- access: Personal OAuth
- specialists: build
- verified: yes-as-subcommand
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Persistent MCP management; no per-invocation MCP selector is exposed.

### agy agent / agents
- url: N/A (subcommand)
- access: Personal OAuth
- specialists: build
- verified: yes-as-subcommand
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Lists available agents.

### agy plugin / plugins
- url: N/A (subcommand)
- access: Personal OAuth
- specialists: build
- verified: yes-as-subcommand
- last_checked: 2026-09-01
- test_reference: `agy--help@2026-09-01:exit-0`
- notes: Installs, removes, lists, enables, or disables plugins.

### Nano Banana Pro / Nano Banana 2
- url: https://aistudio.google.com (likely)
- access: Subscription (uncertain)
- specialists: media
- verified: needs-research
- last_checked: 2026-05-02
- research_task: identify whether accessed through an `agy` plugin, Google AI Studio web, or a direct API
- notes: Image-gen models. Access path unconfirmed.

### Veo 3
- url: https://veo.google
- access: Subscription (uncertain)
- specialists: media
- verified: needs-research
- last_checked: 2026-05-02
- research_task: identify access path — agy plugin vs API vs web only
- notes: Video generation.

### Imagen
- url: https://imagen.research.google
- access: Subscription (uncertain)
- specialists: media
- verified: needs-research
- last_checked: 2026-05-02
- research_task: identify access path
- notes: Image generation.

### Google Search grounding
- url: N/A (model-side)
- access: Subscription (likely implicit per model)
- specialists: light
- verified: yes
- last_checked: 2026-09-02
- research_task: none
- notes: Implicit and live, no flag or tool declaration required. Board probe on `gemini-3.8-flash-high`: a grounded query returned a September 1 2026 news item with real `vertexaisearch` citations, and an undeclared-capability probe in the same run failed closed. The Gemini lane's route for research with sources.

### Jules (Google coding agent)
- url: https://jules.google
- access: Subscription (uncertain)
- specialists: coding workflows (potential)
- verified: needs-research
- last_checked: 2026-05-02
- research_task: investigate — what is it, integration paths, CLI surface
- notes: Coding agent product.

### Flow (Google video tool)
- url: https://flow.google
- access: Subscription (uncertain)
- specialists: media
- verified: needs-research
- last_checked: 2026-05-02
- research_task: investigate scope and integration paths
- notes: Video tool product.

### NotebookLM
- url: https://notebooklm.google
- access: Subscription
- specialists: light
- verified: needs-research
- last_checked: 2026-05-02
- research_task: investigate programmatic access path (CLI / API / web only)
- notes: Notebook research product. Web is verified accessible; CLI/API access unconfirmed.

### Antigravity (Google IDE-agent)
- url: https://antigravity.google
- access: Subscription (uncertain)
- specialists: coding workflows (potential alt CLI)
- verified: needs-research
- last_checked: 2026-05-02
- research_task: investigate — possible alternate CLI for implementation work?
- notes: IDE-agent product.

---

## 5. xAI / Grok

### xAI direct chat/reasoning (requested `grok-4-fast` alias)
- url: https://api.x.ai/v1/chat/completions
- access: API (XAI_API_KEY)
- specialists: light (long-context fan-out)
- verified: yes for direct text/reasoning transport; partial for vision and exact-model pinning
- last_checked: 2026-07-17
- test_reference: one bounded direct chat-completions call: HTTP 200, requested `grok-4-fast`, returned `grok-4.3`, with visible text plus reasoning-token telemetry.
- notes: Direct chat/reasoning is verified only under the registry metered guard. Vision was not probed, and this call used zero sources. The requested alias remapped and must not be treated as exact-model pinning.

### Grok-X integration
- url: https://x.ai
- access: API
- specialists: light
- verified: needs-research
- last_checked: 2026-05-02
- research_task: investigate full integration surface
- notes: Beyond Grok-4-fast model access — broader xAI product surface.

### grok CLI (board lane)
- url: https://x.ai
- access: SuperGrok CLI sign-in (`auth_policy=subscription-drop-provider-keys` in `model-lanes/lane-capabilities.tsv`); no `XAI_API_KEY` in board workers
- specialists: light (what people say on X, quick checks with sources); other routes in `shared/specialist-runtime-map.tsv`
- verified: partial. A key-free request worked on the host; check board inference and native X search on yours
- last_checked: 2026-11-28; a host request returned "ok" from `grok-4.7-build` while `grok models` reported unauthenticated.
- test_reference: `model-lanes/lane-capabilities.tsv` (`grok` row: `cli=grok`, `auth_policy=subscription-drop-provider-keys`, 15 declared MCPs); `bin/board-supervisor.sh` launches `grok` with `--disable-web-search`
- notes: First-class board lane (`to_model: grok`). [shared/routing.md § Grok board launch constraints](routing.md#3-lanes-models-and-capability-fit) owns admission and authentication policy. `models` is not a sign-in signal; missing, expired or rejected sessions fail at the first request with no key fallback. chrono-media-studio's separate xAI routes require a key and are unavailable in a Grok worker.

---

## 6. DeepSeek

### DeepSeek direct chat (`deepseek-chat` returned `deepseek-v4-flash`)
- url: https://api.deepseek.com/chat/completions
- access: Direct API (`DEEPSEEK_API_KEY`)
- specialists: cost-sensitive fan-out, contrarian model voice
- verified: yes for direct text-completion transport; partial for coding/reasoning quality
- last_checked: 2026-07-17
- test_reference: one bounded direct chat-completions call: HTTP 200, requested `deepseek-chat`, returned `deepseek-v4-flash`, one completion token and nine total tokens.
- notes: The direct API text route works under the registry metered guard. A Chrono MCP wrapper remains absent, and representative coding/reasoning quality and price are unbenchmarked; do not infer either from the transport smoke.

---

## 7. ElevenLabs (chrono-media-studio)

### ElevenLabs MCP — Scribe transcription, TTS, sound effects, music composition, voice cloning
- url: https://elevenlabs.io
- access: API (ELEVENLABS_API_KEY)
- specialists: media
- verified: yes for Claude child MCP; not exposed through the current Gemini `chrono-media-studio` wrapper
- last_checked: 2026-05-02
- test_reference: `claude mcp list` shows `plugin:chrono-media-studio:elevenlabs` ✓ Connected via `uvx elevenlabs-mcp` (Capability Inventory)
- notes: Full Claude child surface includes speech-to-text, text-to-speech, sound effects, music composition, voice cloning, voice library search, and conversational agents. Do not ask Gemini for `elevenlabs__*` tools unless a live lane schema proves they exist.

---

## 8. Higgsfield (chrono-media-studio)

### Higgsfield MCP — image/video generation
- url: https://higgsfield.ai
- access: hosted HTTP MCP with OAuth on first use; there is no `HIGGSFIELD_API_KEY` path
- specialists: media
- verified: pending the operator's own OAuth login; not live before that
- last_checked: 2026-07-21
- test_reference: `claude mcp list` reports `Needs authentication` for Higgsfield until the operator logs in
- review_probe: the operator runs `cd ${VAULT_ROOT}/model-lanes/claude && env -u ANTHROPIC_API_KEY -u GEMINI_API_KEY -u GOOGLE_API_KEY claude --plugin-dir ${VAULT_ROOT}/plugins/chrono-media-studio mcp login 'plugin:chrono-media-studio:higgsfield'`. Then make one harmless call that generates nothing. That probe does not clear generation.
- notes: the Claude launcher passes `--plugin-dir ${VAULT_ROOT}/plugins/chrono-media-studio`, and `model-lanes/claude/.claude/settings.json` enables the plugin. Workers must not cite the raw child MCP until the probe after the login succeeds. Generation costs credits and stays behind the `paid_media` gate.

---

## 9. chrono MCPs squad-wide

Verification per lane for each chrono-* family MCP.

### chrono-vault MCP
- purpose: durable memory across model leads — `record`/`recall` over the markdown vault. (Formerly described as "KG read/write"; the in-repo KG SQLite store is retired, see the `chrono-kg MCP` entry below.)
- specialists: Chrono; a worker only when its packet turns memory on
- verified per pane:
  - claude lane: yes — test_reference: `claude mcp list` shows ✓ Connected
  - codex lane: yes — `codex mcp list` shows enabled in chrono-* config (ENV: CHRONO_VAULT_ROOT, OBSIDIAN_REST_API_KEY, OBSIDIAN_VAULT_ROOT)
  - gemini lane (agy): declared in `model-lanes/lane-capabilities.tsv`; current live connection status requires an `agy mcp list` probe
  - grok lane: declared in `model-lanes/lane-capabilities.tsv`; connection not probed
- last_checked: 2026-05-03 for claude; 2026-05-02 for codex; Gemini and Grok declarations reconciled 2026-09-01, live connection status not re-probed

### chrono-kg MCP
- status: live compatibility namespace backed by `chrono-vault`; no SQLite state remains
- purpose: preserve archived role-agent calls while executing canonical Markdown-vault `record_attempt`, `record_finding`, and `recall` operations
- implementation: `plugins/chrono-vault/mcp_server.py --namespace kg`
- last_checked: 2026-09-01 from the registered `FastMCP("chrono-kg")` server and namespace dispatch path

### chrono-obsidian MCP
- purpose: legacy read-only alias of `chrono-vault` (`plugins/chrono-vault/mcp_server.py --namespace obsidian`) exposing `vault_list`, `vault_get`, and `vault_search` for human-only browsing; no publish path exists here (typed durable-memory notes use `chrono-vault:record`, and arbitrary Markdown publishing is supplied by neither this alias nor `record`)
- verified per pane:
  - claude lane: yes — test_reference: `claude mcp list` shows ✓ Connected
  - codex lane: yes — `codex mcp list` shows enabled (ENV: OBSIDIAN_REST_API_KEY, OBSIDIAN_VAULT_ROOT)
  - gemini lane (agy): declared in `model-lanes/lane-capabilities.tsv`; connection not probed
  - grok lane: declared in `model-lanes/lane-capabilities.tsv`; connection not probed
- last_checked: 2026-05-03 for claude; 2026-05-02 for codex; Gemini and Grok declarations checked 2026-10-26 (live status not re-probed)

### chrono-catalog MCP (retired/removed)
- status: retired 2026-07-14 — the plugin registration was removed because the namespace was never implemented and crashed at startup
- replacement: inspect installed plugin/skill manifests directly; use `chrono-vault` `record`/`recall` for durable memory

### chrono-research-arsenal MCP
- purpose: Current live research wrapper exposing `arxiv_search` (`e.g. category + query -> paper metadata/abstracts`). Brave, Apify, and Serper are separately verified metered direct-API routes; they are not wrapper operations and still require task budgets.
- specialists: light, build, security
- verified per pane:
  - claude lane: yes — wrapper registered; verified live: `arxiv_search`.
  - codex lane: yes — registered (`arxiv_search`).
  - gemini lane: yes — live runtime probe 2026-07-15 confirmed `arxiv_search`.
  - grok lane: declared in `model-lanes/lane-capabilities.tsv`; connection not probed
- last_checked: 2026-07-21
- test_reference: `arxiv_search` live handshake and paper-query verification across Claude, Codex, and Gemini

### chrono-media-studio MCP
- purpose: Current live content/media wrapper exposing `generate_image`, `generate_video`, `generate_audio`, and `openai_auth_diagnostic` (non-generating OpenAI auth probe). Provider-specific child routes such as ElevenLabs and Higgsfield are separate surfaces unless the active lane schema exposes them.
- route: OpenAI images default to a subscription-backed CLI route (`openai_route="codex"`); the API-key route is opt-in (`openai_route="api"`). Gemini images use the agy CLI; xAI images and video providers use API routes. The wrapper retains its `metered` classification and `paid_media` gate; route selection does not authorize provider spend.
- specialists: media
- verified per pane:
  - claude lane: wired-pending-relaunch — correct `chrono-media-studio@claude-vibe-squad` project enablement is now present; post-relaunch connection receipt required
  - codex lane: yes — registered; wrapper tools must be verified with `tools/list`
  - gemini lane: yes — wrapper registered; current wrapper tools are `generate_image`, `generate_video`, `generate_audio`, `openai_auth_diagnostic`; do not request ElevenLabs child tools from Gemini unless the lane schema exposes them
  - grok lane: declared in `model-lanes/lane-capabilities.tsv`; connection not probed
- last_checked: 2026-07-21 for Claude-lane plugin diagnosis and project enablement; not yet post-relaunch verified

### Codex Sites connector
- purpose: Authenticated site inventory and, only under separate delivery gates, site/version/deployment operations
- specialists: build
- verified: yes for the Codex-session list plane only
- last_checked: 2026-07-21
- test_reference: bounded read-only list-plane call; account results are not recorded here
- notes: Get and read are unproven; no create, save or deploy was tried. Public deployment remains behind `public_release` and `production_mutation` gates; the list-plane receipt does not authorize it.

### chrono-recon MCP
- purpose: OSINT recon — DNS, WHOIS, crt.sh certificate enumeration, Wayback snapshots, GitHub leaked-secrets search. Tools: `dns_enumerate_tool`, `whois_lookup_tool`, `crt_sh_certificates_tool`, `wayback_snapshots_tool`, `github_leaked_secrets_tool`.
- specialists: security
- verified per pane:
  - claude lane: yes — `claude mcp list` shows `plugin:chrono-recon:chrono-recon` ✓ Connected (loaded via the `claude-vibe-squad` plugin marketplace, not the `settings.json` `mcpServers` block)
  - codex lane: yes — `codex mcp list` shows `chrono-recon` enabled (ENV: GH_TOKEN)
  - gemini lane (agy): yes — historical probe receipt `2026-09-02:agy-1.1.23:mcp-list-sequential-thinking+chrono-recon:exit-0`; current live connection not re-probed
  - grok lane: declared in `model-lanes/lane-capabilities.tsv`; connection not probed
- last_checked: 2026-07-12 — live re-verified on all 3 subscription model CLIs; 5 tools returned by a `tools/list` handshake
- notes: Recon-only (no active scanning). `github_leaked_secrets_tool` requires a valid `GH_TOKEN` in the lane env. Used by `security` work.

### sequential-thinking MCP
- purpose: Multi-step structured reasoning tool (`sequentialthinking`)
- specialists: light, build, media, security
- verified per pane:
  - claude lane: yes — test_reference: `claude mcp list` shows `sequential-thinking` ✓ Connected via `/opt/homebrew/bin/mcp-server-sequential-thinking`
  - codex lane: yes — `codex mcp list` shows enabled (stdio, npx)
  - gemini lane (agy): declared in `model-lanes/lane-capabilities.tsv`; historical probe receipt `2026-09-02:agy-1.1.23:mcp-list-sequential-thinking+chrono-recon:exit-0` (supersedes 2026-05-02 absent observation; current session live connection not re-probed)
  - grok lane: declared in `model-lanes/lane-capabilities.tsv`; connection not probed
- last_checked: 2026-05-02 (claude/codex); 2026-09-02 receipt for gemini (`agy 1.1.23`); 2026-09-01 receipt for grok

---

## 9.5 Non-chrono plugin MCPs & capabilities (Claude lane)

Claude Code plugins available on the Claude lane. Not part of the chrono-* family; registered via `enabledPlugins`, not the chrono marketplace.

### Playwright and Chrome DevTools fresh-browser MCPs
- purpose: Browser navigation, DOM/accessibility snapshots, console/network inspection, screenshots, and non-authenticated scraping in fresh isolated browser profiles.
- verified per pane:
  - claude: yes — existing fresh-browser MCPs; authenticated raw-CDP `:9222` remains a separate Claude-specific path.
  - codex: declared browser MCP routes; follow [utility MCP setup](../docs/install/README.md#8-utility-mcps), then verify locally with `codex mcp list` and a `tools/list` handshake before claiming availability.
  - gemini: declared for the agy-backed lane in `model-lanes/lane-capabilities.tsv`; persistent `agy` MCP state requires a current live probe before connection is claimed.
- Local verification (unverified on the reader's host): `playwright --version`; use the lane's MCP listing and a `tools/list` handshake for each configured browser MCP.
- notes: These MCPs launch fresh profiles and do not imply access to the operator's authenticated browser session. Recon through the signed-in browser (CDP `:9222`) stays on the Claude lane and needs the operator's yes.

### context7 MCP
- url: https://github.com/upstash/context7
- access: Public (Claude Code plugin `context7@claude-plugins-official`)
- specialists: build (current library and framework docs)
- verified: yes
- last_checked: 2026-07-12
- test_reference: `claude mcp list` shows `plugin:context7:context7` ✓ Connected (`npx -y @upstash/context7-mcp`)
- notes: Live docs fetch (`resolve-library-id`, `query-docs`). Claude lane only; not registered on codex/gemini.

### ultra-research (Claude deep-research slash command)
- url: N/A (legacy local Claude plugin; not shipped in this repository)
- access: Local plugin; rounds call metered providers and require a separate explicit budget/confirmation gate
- specialists: light (Claude lane)
- verified: no (legacy local plugin; failed current slash-command discovery)
- last_checked: 2026-07-20
- test_reference: a no-execution probe `claude --plugin-dir <plugin-dir> --tools '' ... -p '/ultra-research ...'` returned `Unknown command: /ultra-research` with zero turns/tokens/cost; `claude plugin validate <plugin-dir>` reported the missing `.claude-plugin/plugin.json`
- notes: Do not run or advertise as live until the plugin is migrated inside an authorized write scope and a fresh slash-command probe passes. Grounded live search stays on Gemini. A full run remains separately gated because rounds use Perplexity, Gemini, GPT, Apify, and optional ElevenLabs resources.

---

## 10. Operator Assistance, Outreach, and Notifications

### Gmail / email triage
- access: Claude connected app / Gmail MCP where configured
- specialists: light, behind the `live_outreach` gate
- verified: partial
- last_checked: 2026-05-02; the current live MCP audit does not catalog it
- notes: Read/triage/draft workflows are allowed only when the active lane has verified access. Sending requires explicit per-message operator approval.

### Google Calendar / reminders / todos
- access: Calendar/Todo MCPs where configured
- specialists: build
- verified: auth-pending
- last_checked: 2026-05-02
- notes: Workers must return a missing-auth report instead of claiming calendar/todo writes when auth is absent.

### Outreach pipeline bridge
- access: a local outreach package of your own
- specialists: light, build
- verified: dry-run bridge only
- last_checked: 2026-05-04
- test_reference: `bin/outreach-dry-run.sh` runs `python -m outreach.runner --dry-run` in that package when it exists
- notes: No live sends. Keep lead databases, raw emails, credentials and personal voice files out of this repository.

### Morning / weekly summary notifications
- access: local markdown morning brief and terminal/status commands
- specialists: Chrono
- verified: local only
- last_checked: 2026-05-04
- notes: Telegram or other external notification sinks are future send-only adapters. They must not accept coding/editing commands unless separately designed and approved.

---

## 11. Third-party plugin MCPs

Third-party plugins outside the chrono-* family. Cite only what is `verified: yes`.

### plugin:github:github (HTTP)
- verified: yes
- last_checked: 2026-07-12
- test_reference: `claude mcp list` shows `plugin:github:github: https://api.githubcopilot.com/mcp/ (HTTP) - ✔ Connected`
- notes: Connects on the claude lane. Availability on the other lanes differs; verify there before citing it.

---

## 12. Local Security Toolchain

Local security CLIs, invoked via **Bash** (these are CLIs, not MCPs).
Catalog verification does not establish availability on a reader's host: install
and verify the intended tool locally before citing it. Entries explicitly marked
unverified below provide setup/probe commands, not installation receipts.
`access: Public` describes public distribution, not local installation or provider
entitlement. Specialists may cite only entries marked `verified: yes`.

**PATH setup:** `go install` normally writes binaries under `$(go env GOPATH)/bin`;
add that directory to PATH or use an absolute path. Homebrew and uv installation
prefixes vary by host; use `command -v <tool>` to resolve the intended executable.

### Smart-contract tooling

#### forge (Foundry)
- url: https://getfoundry.sh
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `forge --version` → `forge Version: 1.5.1-Homebrew` (/opt/homebrew/bin/forge)
- notes: Use when writing Foundry PoC tests / fork-testing a fund-loss finding before submission.

#### cast (Foundry)
- url: https://getfoundry.sh
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `cast --version` → `cast Version: 1.5.1-Homebrew` (/opt/homebrew/bin/cast)
- notes: Use when reading on-chain state / encoding calldata / verifying an exploit tx against a fork.

#### anvil (Foundry)
- url: https://getfoundry.sh
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `anvil --version` → `anvil Version: 1.5.1-Homebrew` (/opt/homebrew/bin/anvil)
- notes: Use when standing up a local/forked EVM to reproduce a smart-contract PoC deterministically.

#### chisel (Foundry)
- url: https://getfoundry.sh
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `chisel --version` → `chisel Version: 1.5.1-Homebrew` (/opt/homebrew/bin/chisel)
- notes: Use when scratch-testing Solidity snippets / arithmetic (e.g. reproducing an underflow) in a REPL.

#### slither
- url: https://github.com/crytic/slither
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `slither --version` → `0.11.5` (`~/.local/bin/slither`)
- notes: Use when static-analysing Solidity source for known vuln patterns before manual review.

#### myth (Mythril)
- url: https://github.com/Consensys/mythril
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-18
- test_reference: `myth version` → `Mythril version v0.24.8` (`~/.local/bin/myth`), reproduced 2026-07-18. NOTE: version flag is `myth version`, not `--version`.
- notes: Use when symbolic-executing EVM bytecode to confirm reachability of a suspected bug.

#### echidna
- url: https://github.com/crytic/echidna
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `echidna --version` → `Echidna 2.3.2` (/opt/homebrew/bin/echidna)
- notes: Use when property/invariant fuzzing a contract to find fund-loss violations.

#### medusa
- url: https://github.com/crytic/medusa
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `medusa --version` → `medusa version 1.5.1` (/opt/homebrew/bin/medusa)
- notes: Use as a parallel/coverage-guided fuzzer alongside echidna for invariant checks.

#### halmos
- url: https://github.com/a16z/halmos
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `halmos --version` → `halmos 0.3.3` (`~/.local/bin/halmos`)
- notes: Use when symbolic-testing Foundry test suites to prove/disprove invariants exhaustively.

#### aderyn
- url: https://github.com/Cyfrin/aderyn
- access: Public
- specialists: security
- verified: yes
- install_command: `brew install cyfrin/tap/aderyn` (already installed; not redundantly reinstalled)
- last_checked: 2026-07-18
- test_reference: `aderyn --version` → `aderyn 0.6.8` (`/opt/homebrew/bin/aderyn`), reproduced 2026-07-18
- notes: Use as a fast Rust-based Solidity static analyzer for a first-pass issue sweep.

#### ityfuzz (containerized, pinned Linux/amd64 build)
- url: https://github.com/fuzzland/ityfuzz
- access: Public
- specialists: security
- verified: no — installation and execution are unverified on the reader's host
- install_command: download the pinned Linux/amd64 release with `curl -fL https://github.com/fuzzland/ityfuzz/releases/download/nightly-35b7f08962fdd0c2e02df7ef8a43164913d514d9/ityfuzz_nightly_linux_amd64.tar.gz -o ityfuzz_nightly_linux_amd64.tar.gz`; require `shasum -a 256 ityfuzz_nightly_linux_amd64.tar.gz` to equal `73cb7cdb8eab5341c2a61b267df83f63f7c537c2950c1aa1bdbdf15beadcb489`. Provision a compatible Linux/amd64 environment separately.
- last_checked: unverified on the reader's host
- test_reference: local verification command (unverified): `ityfuzz --version` inside the provisioned Linux/amd64 environment
- notes: Use for EVM/MoveVM hybrid fuzzing and Foundry invariant campaigns only in an authorized local test environment. For a container route, use a reviewed image with `--platform linux/amd64`; authorize network and write mounts separately.

### Web / recon tooling

#### nuclei
- url: https://github.com/projectdiscovery/nuclei
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `nuclei --version` → `Nuclei Engine Version: v3.8.0` (/opt/homebrew/bin/nuclei)
- notes: Use when template-scanning an in-scope web target for known CVEs/misconfigs during recon.

#### subfinder
- url: https://github.com/projectdiscovery/subfinder
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `subfinder --version` → `Current Version: v2.13.0` (/opt/homebrew/bin/subfinder)
- notes: Use when passively enumerating subdomains of an in-scope program asset.

#### httpx
- url: https://github.com/projectdiscovery/httpx
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `httpx -version` → `Current Version: v1.9.0` (/opt/homebrew/bin/httpx). NOTE: single-dash `-version`; reads stdin by default.
- notes: Use when probing which enumerated hosts are live / their tech stack. (This is the ProjectDiscovery httpx, not the Python HTTP lib.)

#### katana
- url: https://github.com/projectdiscovery/katana
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `katana -version` → `Current version: v1.5.0` (/opt/homebrew/bin/katana). NOTE: single-dash `-version`.
- notes: Use when crawling an in-scope web app to map endpoints/attack surface.

#### naabu
- url: https://github.com/projectdiscovery/naabu
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `naabu -version` → `Current Version: 2.5.0` (/opt/homebrew/bin/naabu). NOTE: single-dash `-version`.
- notes: Use when port-scanning an in-scope host (respect program scope/rate rules).

#### dnsx
- url: https://github.com/projectdiscovery/dnsx
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `dnsx -version` → `Current Version: 1.2.3` (/opt/homebrew/bin/dnsx). NOTE: single-dash `-version`.
- notes: Use when resolving/validating enumerated subdomains and pulling DNS records at scale.

#### amass
- url: https://github.com/owasp-amass/amass
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `amass --version` → `v5.1.1` (/opt/homebrew/bin/amass)
- notes: Use for deeper OSINT-driven attack-surface mapping (complements subfinder).

#### gau
- url: https://github.com/lc/gau
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `gau --version` → `gau version: 2.2.4` (/opt/homebrew/bin/gau)
- notes: Use when pulling historical/known URLs for an in-scope host from OTX/Wayback/etc. during recon.

#### ffuf
- url: https://github.com/ffuf/ffuf
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `ffuf -V` → `ffuf version: 2.1.0-dev` (/opt/homebrew/bin/ffuf). NOTE: version flag is `-V`; `--version` is not defined and exits non-zero. This is a dev build, not a tagged release.
- notes: Use for content/parameter fuzzing on an in-scope web app.

#### waybackurls
- url: https://github.com/tomnomnom/waybackurls
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: installed via `go install …/waybackurls@latest`; binary at `~/go/bin/waybackurls` (8.5MB, 2026-07-12). `waybackurls -h` prints usage. NOTE: no `--version` flag exists; verification is presence + runnable `-h`.
- notes: Use when fetching a host's Wayback-known URLs during recon. NOT on default PATH (`~/go/bin`).

#### interactsh-client
- url: https://github.com/projectdiscovery/interactsh
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `~/go/bin/interactsh-client -version` → `Current Version: 1.3.1` (installed via `go install` 2026-07-12)
- notes: Use for OOB interaction detection (blind SSRF/RCE callbacks) — it shows impact, not just reachability. NOT on default PATH (`~/go/bin`).

### SAST / secrets / SCA

#### semgrep
- url: https://semgrep.dev
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-18
- test_reference: `semgrep --version` → `1.157.0` (`/opt/homebrew/bin/semgrep`); `semgrep mcp --help` → bundled MCP entry point with `stdio` and `streamable-http`, both reproduced 2026-07-18
- notes: Use for pattern-based SAST over target source. The binary also bundles an MCP entry point (`semgrep mcp`), but no lane wires it; the guarded route through Context Protector was retired on 2026-10-27.

### LLM / agent security pilots

#### promptfoo
- url: https://github.com/promptfoo/promptfoo
- access: Public; provider campaigns remain separately cost/data-flow gated
- specialists: build, security
- verified: no — installation and provider execution are unverified on the reader's host
- install_command: `npm install --prefix <tool-root>/promptfoo promptfoo@0.121.19`
- last_checked: unverified on the reader's host
- test_reference: local verification command (unverified): `<tool-root>/promptfoo/node_modules/.bin/promptfoo --version`; this does not call a provider
- notes: Use for synthetic prompt/eval regression design only after re-verifying the intended binary and version. Never infer authorization for a live target or provider spend.

#### garak
- url: https://github.com/NVIDIA/garak
- access: Public; model/provider scans are separately gated
- specialists: security
- verified: no — installation and runtime use are unverified on the reader's host
- install_command: a dedicated Python 3.12 venv + `uv pip install --python <venv>/bin/python 'garak==0.15.1'`
- last_checked: unverified on the reader's host
- test_reference: local verification command (unverified): `<venv>/bin/garak --version`; provider/model-backed execution requires separate authorization
- notes: Use for a bounded model-security baseline only after reinstalling and obtaining target, provider, data-flow, and spend authorization.

#### PyRIT
- url: https://github.com/microsoft/PyRIT
- access: Public; targets/providers remain separately gated
- specialists: security
- verified: no — installation and runtime use are unverified on the reader's host
- install_command: a dedicated Python 3.12 venv + `uv pip install --python <venv>/bin/python 'pyrit==0.14.0'`
- last_checked: unverified on the reader's host
- test_reference: local verification command (unverified): `<venv>/bin/python -c "import importlib.metadata; print(importlib.metadata.version('pyrit'))"`; provider/model-backed execution requires separate authorization
- notes: Use for reviewed multi-turn red-team scenario construction only after reinstalling, never as authority to expand scope.

#### Snyk Agent Scan (`mcp-scan` lineage)
- url: https://github.com/invariantlabs-ai/mcp-scan
- access: Public package; current verification scans require Snyk account/token and transmit allowlisted component metadata under upstream terms
- specialists: build, security
- verified: no — installation and runtime use are unverified on the reader's host
- install_command: a dedicated Python 3.12 venv + `uv pip install --python <venv>/bin/python 'mcp-scan==0.4.3'`
- last_checked: unverified on the reader's host
- test_reference: local verification command (unverified): `<venv>/bin/snyk-agent-scan --help`; provider/model-backed execution requires separate authorization
- notes: Upstream renamed/reworked mcp-scan as Snyk Agent Scan. It remains outside the inline MCP set. The guarded-stack pre-activation scan that used it was retired with that stack on 2026-10-27.

#### LlamaFirewall
- url: https://github.com/meta-llama/PurpleLlama/tree/main/LlamaFirewall
- access: Public framework; PromptGuard models require separate Hugging Face access/download and AlignmentCheck requires provider configuration
- specialists: build, security
- verified: no — installation and runtime use are unverified on the reader's host
- install_command: a dedicated Python 3.12 venv + `uv pip install --python <venv>/bin/python 'git+https://github.com/meta-llama/PurpleLlama.git@b71c6350a2acf2fb62c2328a734cbf440ecac386#subdirectory=LlamaFirewall'`
- last_checked: unverified on the reader's host
- test_reference: local verification command (unverified): `<venv>/bin/llamafirewall --help`; provider/model-backed execution requires separate authorization
- notes: Defensive pilot; local installation does not establish model-backed enforcement. Model/license/data-flow review is required before configuring a scanner.

#### Heimdall-rs
- url: https://github.com/Jon-Becker/heimdall-rs
- access: Public
- specialists: security
- verified: no — installation and execution are unverified on the reader's host
- install_command: choose an official HTTPS release asset matching the target platform and verify its published checksum before execution; never use the unencrypted-HTTP bootstrap
- last_checked: unverified on the reader's host
- test_reference: local verification commands (unverified): `heimdall --version` and `heimdall --help`
- notes: Confirm the asset checksum and embedded version against the selected release before use.

#### radare2
- url: https://rada.re/n/
- access: Public, local CLI
- specialists: security
- verified: yes for local static binary analysis
- install_command: Homebrew-managed `/opt/homebrew/bin/radare2` (alias `/opt/homebrew/bin/r2`)
- last_checked: 2026-07-21
- test_reference: `radare2 -v` → `radare2 6.1.4`; bounded read-only analysis of `/bin/ls` exited 0 and identified Mach-O ARM64 metadata
- notes: This verifies the static inspection/disassembly route only. It is not malware-grade containment, an unpacker, or an emulator.

#### GDB
- url: https://sourceware.org/gdb/
- access: Public, local CLI
- specialists: build, security
- verified: partial — installed and able to parse a thin Mach-O, but target execution is not live on this host
- install_command: Homebrew-managed `/opt/homebrew/bin/gdb`
- last_checked: 2026-07-21
- test_reference: `gdb --version` → GNU gdb 17.1; `file /opt/homebrew/bin/radare2` loaded symbols/format, while `start` returned `Don't know how to run`
- notes: Cite for offline binary parsing only. Do not claim dynamic debugging or reproduction until a signed, target-compatible execution smoke succeeds.

#### Ghidra / binwalk / QEMU
- access: Public projects; binwalk and QEMU not installed on this host
- specialists: build, security
- verified: no
- last_checked: 2026-07-26
- test_reference: `command -v binwalk qemu qemu-system-aarch64 qemu-system-x86_64` returned no executable (re-probed 2026-07-26). **Ghidra is no longer part of this gap** — it was installed 2026-07-26 (Wave 3) and has its own `verified: yes` entry, *ghidra (ghidraRun / analyzeHeadless)*, below.
- notes: Firmware unpacking via binwalk and QEMU emulation remain genuine `needs_tool` gaps. This entry stays `verified: no` because it is scoped to those two; it does not certify any identifier on its own.

#### Kontrol
- url: https://github.com/runtimeverification/kontrol
- access: Public
- specialists: security
- verified: no — prerequisites and execution are unverified on the reader's host
- install_command: provision Nix and the official `kup` installer at commit `2e3469d16437a2abe639e59123e1a25037ca205b`, then install the intended Kontrol release `v1.0.255` following its official instructions under an approved provisioning plan
- last_checked: unverified on the reader's host
- test_reference: local verification commands (unverified): `nix --version`, `kup --help`, and `kontrol --version`
- notes: Requires separately approved Nix provisioning, disk budget, containment, and rollback.

### Guarded security MCP stack (retired 2026-10-27)

`guarded-semgrep`, `guarded-slither`, and `guarded-solodit` were staged to run behind Trail of Bits `mcp-context-protector` (https://github.com/trailofbits/mcp-context-protector), then retired on 2026-10-27. No lane declares them, and they are not citable. Use the `semgrep` and `slither` CLI entries in this section instead. Solodit findings have no CLI replacement: use a separately provisioned prior-art service, or query Solodit by hand.

The Google Model Armor gateway once staged alongside them was removed earlier:

#### Google Model Armor gateway (removed/disabled)
- url: https://docs.cloud.google.com/model-armor
- access: N/A (removed 2026-08-10)
- specialists: build, security
- verified: no
- last_checked: 2026-10-26
- test_reference: Removed 2026-08-10: `plugins/security-mcp-stack/held-modelarmor.json` was deleted and `plugins/security-mcp-stack/validate_staged.py` no longer defines or checks any Model Armor contract (historical snapshot: 2026-07-19 staged contract only)
- notes: Integration removed on 2026-08-10. There is no active configuration contract and no current credential-provisioning ask.

### Dependency and secret scanning

#### osv-scanner
- url: https://github.com/google/osv-scanner
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `osv-scanner --version` → `osv-scanner version: 2.3.5` (/opt/homebrew/bin/osv-scanner)
- notes: Use for dependency/SCA vulnerability scanning against OSV.dev.

#### gitleaks
- url: https://github.com/gitleaks/gitleaks
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `gitleaks version` → `gitleaks version 8.30.1` (/opt/homebrew/bin/gitleaks)
- notes: Use for secret-scanning a repo/history before or during an audit.

#### trufflehog
- url: https://github.com/trufflesecurity/trufflehog
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `trufflehog --version` → `trufflehog 3.95.1` (/opt/homebrew/bin/trufflehog)
- notes: Use for verified-secret detection (complements gitleaks; can validate live credentials — respect scope).

#### trivy
- url: https://github.com/aquasecurity/trivy
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `trivy --version` → `Version: 0.72.0` (/opt/homebrew/bin/trivy; installed via `brew install trivy` 2026-07-12)
- notes: Use for container/filesystem/IaC vulnerability + misconfig scanning.

### Active scanners (installed)

Active scanners send attack traffic. **Before the first active scan of a system that is not the operator's own, the operator must say yes to that program or target; a yes for one does not cover the next.** Being installed or in scope is not that yes. After it, stay inside the listed in-scope targets, the program's rules on automated scanning and its rate limits. Without it, scan only a local copy you started yourself. The same goes for active use of the web and recon tools above, such as `nuclei`, `naabu`, `ffuf` and `katana`.

#### nikto
- url: https://github.com/sullo/nikto
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `nikto -Version` → `Nikto 2.6.0 (LW 2.5)` (/opt/homebrew/bin/nikto; installed 2026-07-12 via brew)
- notes: Installed, active web server/vuln scanner (noisy/intrusive by design). Needs the operator's yes for that program first; then only targets listed as in scope, within the program's rules; never out-of-scope or third-party hosts.

#### sqlmap
- url: https://github.com/sqlmapproject/sqlmap
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-12
- test_reference: `sqlmap --version` → `1.10.7#stable` (/opt/homebrew/bin/sqlmap; installed 2026-07-12 via brew)
- notes: Installed, active SQLi detection/exploitation tool (high blast-radius against live targets). Needs the operator's yes for that program first; then only targets listed as in scope, within the program's rules; never out-of-scope or third-party hosts.

### Not installed / unverified

#### manticore
- url: https://github.com/trailofbits/manticore
- access: Public
- specialists: security
- verified: no
- last_checked: 2026-07-12
- test_reference: `uv tool install manticore` → FAILED (pysha3 native build error on py3.13/ARM 2026-07-12). Superseded by halmos/mythril/echidna (all verified:yes); not pursued.
- notes: Symbolic-execution engine (EVM + native). Heavy/brittle native deps; pip-only, historically fragile install. Deferred — flag before forcing.

**Footnote — semgrep MCP (updated 2026-10-27):** the former standalone `semgrep/mcp` repository is deprecated because Semgrep moved the server into the main CLI; `semgrep 1.157.0` exposes `semgrep mcp` directly. No lane wires it: the Context Protector route staged for it was retired on 2026-10-27, so use the `semgrep` CLI.

### Host-resolved dev/ops tools (capability id resolves to an alternate binary)

Added 2026-07-26 (Wave 1 registry-accuracy pass). These capability ids were mislabeled `uninstalled`/`host-PATH:absent` in `model-lanes/specialist-lane-capabilities.v1.json` because the probe searched PATH for the id spelling, but each is present on this host under a different binary name (or as a compiler feature). The capsource id is kept (migration-parity requires the pre-strip token) and the id→binary mapping is documented here; that is also what lets `verified_catalog_tools` certify the id. Evidence is a **host-presence probe** (`command -v`, 2026-07-26); a live board-lane canary would upgrade the evidence.

#### clippy (cargo clippy)
- url: https://doc.rust-lang.org/clippy/
- access: Public
- specialists: build
- verified: yes
- last_checked: 2026-07-26
- test_reference: `command -v cargo-clippy` → `~/.cargo/bin/cargo-clippy`; invoked as `cargo clippy`. The `clippy` capability id resolves to the `cargo-clippy` driver.
- notes: Rust linter. Host-presence probe only; lane canary pending.

#### libfuzzer (clang -fsanitize=fuzzer / cargo-fuzz)
- url: https://llvm.org/docs/LibFuzzer.html
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-26
- test_reference: `command -v cargo-fuzz` → `~/.cargo/bin/cargo-fuzz` (Rust path); Apple clang supports `-fsanitize=fuzzer` (C/C++ path). `libfuzzer` is a compiler feature, not a standalone package.
- notes: Coverage-guided fuzzing. Host-presence probe only; lane canary pending.

#### waybackmachine (waybackurls / chrono-recon wayback_snapshots_tool)
- url: https://github.com/tomnomnom/waybackurls
- access: Public
- specialists: security
- verified: yes
- last_checked: 2026-07-26
- test_reference: `command -v waybackurls` → `~/go/bin/waybackurls` (see the PATH caveat above); the `chrono-recon` MCP also exposes `wayback_snapshots_tool`. The `waybackmachine` id resolves to either route.
- notes: Wayback Machine URL/snapshot recon. Host-presence probe only; lane canary pending.

#### pip (pip3)
- url: https://pip.pypa.io
- access: Public
- specialists: build
- verified: yes
- last_checked: 2026-07-26
- test_reference: `command -v pip3` → `/opt/homebrew/bin/pip3`; Homebrew Python ships `pip3`, not `pip`. The `pip` capability id resolves to `pip3`.
- notes: Python package installer. Host-presence probe only; lane canary pending.

#### line_profiler (kernprof)
- url: https://github.com/pyutils/line_profiler
- access: Public
- specialists: build
- lanes: claude, codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: Install and canary `chrono-canary:2026-07-26`, `line_profiler 5.0.2` (uv tool `line-profiler`). `command -v kernprof` → `~/.local/bin/kernprof`; the package ships no `line_profiler` executable, so the `line_profiler` capability id resolves to the `kernprof` driver.
- notes: Line-by-line Python profiler. Invoke as `kernprof -lv <script.py>`; the `@profile` decorator is injected by `kernprof`, so the target script is only importable under it.

#### pwntools (pwn)
- url: https://docs.pwntools.com
- access: Public
- specialists: security
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: Install and canary `chrono-canary:2026-07-26`, `pwntools 4.15.0` (uv tool `pwntools`). `command -v pwn` → `~/.local/bin/pwn`; the distribution installs the `pwn` front-end plus 18 sibling executables (`pwn-*`), never a `pwntools` binary, so the `pwntools` capability id resolves to `pwn`.
- notes: CTF/exploit-development framework. CLI entry is `pwn <subcommand>` (`pwn checksec`, `pwn cyclic`, `pwn disasm`); the Python API is imported inside the uv tool venv, not host `python3`. Authorized targets only.

#### ghidra (ghidraRun / analyzeHeadless)
- url: https://ghidra-sre.org
- access: Public (NSA, Apache-2.0)
- specialists: security
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: Install and canary `chrono-canary:2026-07-26`, Ghidra `12.1.2` (Homebrew cask, `/opt/homebrew/Cellar/ghidra/12.1.2`). `command -v ghidraRun` → `/opt/homebrew/bin/ghidraRun`; there is no `ghidra` binary, so the `ghidra` capability id resolves to the `ghidraRun` GUI launcher or to the batch entrypoint `/opt/homebrew/Cellar/ghidra/12.1.2/libexec/support/analyzeHeadless` (not on PATH — invoke by absolute path).
- notes: Software reverse-engineering suite. Automation must use `analyzeHeadless <project-dir> <project-name> -import <binary> -scriptPath …`; `ghidraRun` is GUI-only and unusable from a headless lane. Heavy (JVM + multi-GB project dirs) — budget disk before importing large targets. Supersedes the `verified: no` claim for Ghidra in *Ghidra / binwalk / QEMU* above; `binwalk` and QEMU remain genuine gaps.

#### zotero (Zotero.app)
- url: https://www.zotero.org
- access: Public (free cask)
- specialists: light
- lanes: claude
- verified: yes
- last_checked: 2026-07-26
- test_reference: Install and canary `chrono-canary:2026-07-26`, Zotero `9.0.6` (Homebrew cask, bundle present at `/Applications/Zotero.app`). `command -v zotero` → **absent**: this is a GUI application bundle with no PATH-resolvable binary, which is why its capsource evidence is `host-app-bundle` and not `host-PATH`.
- notes: Reference/citation manager. Launch with `open -a Zotero`; programmatic access is the local HTTP connector API on `127.0.0.1:23119`, which only answers **while the GUI app is running**. Not usable from a headless board worker — treat as an operator-attended tool.

### Wave 3 host CLIs (installed 2026-07-26; capability id resolves to its own binary)

Added 2026-07-26 (Wave 3 tooling-enablement pass). Chrono performed and canary-verified every install listed here; board workers are network-isolated and cannot install or probe outbound, so the wiring cites Chrono's canary (`chrono-canary:2026-07-26`) plus the host binary path. Unlike the host-resolved subsection above, each id here *does* answer on PATH under its own spelling.

#### bandit
- url: https://bandit.readthedocs.io
- access: Public
- specialists: security
- lanes: claude, codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `bandit 1.9.4`; `command -v bandit` → `~/.local/bin/bandit` (uv tool).
- notes: Python SAST. Invoke as `bandit -r <path>`; complements `semgrep` rather than replacing it.

#### pylint
- url: https://pylint.readthedocs.io
- access: Public
- specialists: build
- lanes: claude, codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `pylint 4.0.6`; `command -v pylint` → `~/.local/bin/pylint` (uv tool).
- notes: Python linter / dead-code and refactor signal.

#### pandoc
- url: https://pandoc.org
- access: Public
- specialists: build
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `pandoc 3.10.1`; `command -v pandoc` → `/opt/homebrew/bin/pandoc`.
- notes: Universal document converter (markdown ↔ docx/HTML/LaTeX/PDF). PDF output additionally needs a TeX engine, which is **not** installed — stick to non-PDF targets.

#### htop
- url: https://htop.dev
- access: Public
- specialists: build
- lanes: claude
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `htop 3.5.2`; `command -v htop` → `/opt/homebrew/bin/htop`.
- notes: Interactive process viewer. It is a full-screen TUI — from a non-interactive lane use the batch form (`htop -C -n 1`) or prefer `ps`/`top -l 1`.

#### iftop
- url: https://pdw.ex-parrot.com/iftop/
- access: Public
- specialists: build
- lanes: claude
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `iftop 1.0pre4`; `command -v iftop` → `/opt/homebrew/sbin/iftop` (note: `sbin`, not `bin`).
- notes: Per-connection bandwidth monitor. **Live capture requires `sudo`** (raw packet-capture privilege) — an unprivileged invocation fails, so any lane use is operator-attended. TUI by default; batch form is `iftop -t -s <seconds>`.

#### snyk
- url: https://docs.snyk.io/snyk-cli
- access: Public tier + account token
- specialists: security
- lanes: claude, codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `snyk 1.1306.1`; `command -v snyk` → `/opt/homebrew/bin/snyk` (npm global).
- notes: SCA / dependency and container scanning. Needs `SNYK_TOKEN`; keep it in an off-repo secret store and never inline it in a command or commit it. `snyk test`/`snyk code test` transmit dependency metadata to Snyk's API, so it is **network-dependent** and unusable from a network-isolated board worker. Distinct from the *Snyk Agent Scan (`mcp-scan` lineage)* entry above.

#### angr
- url: https://angr.io
- access: Public
- specialists: security
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `angr 9.3.0`; `command -v angr` → `~/.local/bin/angr`, and `command -v angr-mcp` → `~/.local/bin/angr-mcp`.
- notes: Binary analysis / symbolic execution. The library lives inside angr's own uv-tool venv and is **not importable from host `python3` or the repo `.venv`** — the usable interfaces are the `angr` CLI and the `angr-mcp` server. `angr-mcp` is an MCP *binary on disk*, not a wired lane MCP; wiring it into a lane's MCP surface is a separate, unperformed step.

#### godot
- url: https://godotengine.org
- access: Public (MIT)
- specialists: build
- lanes: claude
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, Godot `4.7.1` (Homebrew cask); `command -v godot` → `/opt/homebrew/bin/godot`.
- notes: Game engine; CLI + GUI. Automation must use `godot --headless` (`--headless --export-release <preset> <out>`, `--headless --script`); a bare `godot` opens the GUI editor and is operator-attended, not lane-usable. Covers the **Godot** native path only: Unity and console runtimes and store publishing have no verified toolchain or connector (`needs_tool`).

### Repo-venv data/extraction stack (import-only via the repo interpreter)

Added 2026-07-26 (Wave 3). These capability ids are Python **libraries**, not host binaries: none of them puts an executable of its own name on PATH, and host `python3` (Homebrew) cannot import them. They are installed into the repo's own virtualenv, so their capsource evidence is the invocation-contract kind `repo-venv-interpreter` rather than `host-PATH`.

**Invocation contract (applies to every entry in this subsection).** The only interpreter that can import these is the repo venv, by absolute path:

```bash
${VAULT_ROOT}/.venv/bin/python -c 'import pandas'
```

`python3`, `python`, and any board-worktree-relative `.venv` path are **wrong** — the venv lives at the repo root, not inside `_state/board-worktrees/<attempt>/`. A script that needs this stack must be run with that interpreter (or a shebang pointing at it), never with the ambient one.

#### pandas
- url: https://pandas.pydata.org
- access: Public
- specialists: build
- lanes: claude, codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `pandas 3.0.5` importable via the repo `.venv/bin/python` (`.venv/lib/python3.*/site-packages/pandas-3.0.5.dist-info`).
- notes: DataFrame analysis. Subject to the subsection invocation contract above.

#### polars
- url: https://pola.rs
- access: Public
- specialists: build
- lanes: claude, codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `polars 1.43.0` importable via the repo `.venv/bin/python`.
- notes: Fast columnar DataFrame engine. Subject to the subsection invocation contract above.

#### pdfplumber
- url: https://github.com/jsvine/pdfplumber
- access: Public
- specialists: build
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `pdfplumber 0.11.10` importable via the repo `.venv/bin/python`.
- notes: PDF text/table extraction. Subject to the subsection invocation contract above.

#### pymupdf
- url: https://pymupdf.readthedocs.io
- access: Public (AGPL)
- specialists: build
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `pymupdf 1.28.0` importable via the repo `.venv/bin/python`.
- notes: PDF/document parsing and rendering. **The import name is `fitz`, not `pymupdf`** (`import fitz`). AGPL-licensed — fine for internal analysis, but flag before it goes into anything distributed. Subject to the subsection invocation contract above.

#### beautifulsoup
- url: https://www.crummy.com/software/BeautifulSoup/
- access: Public
- specialists: build
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `beautifulsoup4 4.15.0` importable via the repo `.venv/bin/python`.
- notes: HTML/XML parsing. **Distribution is `beautifulsoup4`, import name is `bs4`** (`from bs4 import BeautifulSoup`); the `beautifulsoup` capability id matches neither spelling exactly. Subject to the subsection invocation contract above.

#### lxml
- url: https://lxml.de
- access: Public
- specialists: build
- lanes: codex
- verified: yes
- last_checked: 2026-07-26
- test_reference: `chrono-canary:2026-07-26`, `lxml 6.1.1` importable via the repo `.venv/bin/python`.
- notes: Fast XML/HTML parsing with XPath; the performance backend behind `beautifulsoup`'s `lxml` parser. Subject to the subsection invocation contract above.

---

## Local skill catalog summary

Repository skills live under `.claude/skills/` (mirrored to `.agents/skills/` and `model-lanes/gemini/.agents/skills/`) and `plugins/chrono-vault/skills/`; the README states the shipped count. Skills from third-party plugins installed in a CLI vary per host; list your own with `find ~/.claude/plugins/cache -path "*/skills/*" -name "SKILL.md"`.

Highlights (repository skills unless marked third-party):
- Review: review-severity-ladder, code-review-loop, differential-review; third-party: fp-check (Trail of Bits)
- Smart-contract: chain-construct-smart-contract, evm-audit-flow, solana-audit-flow, defi-invariant-check, vulnhunter-solana
- Security: agentic-safety-audit, semgrep-rule-author, supply-chain-audit, osint-platform-audit, pre-audit-threat-model
- Frontend/UI: third-party: frontend-design, figma-*
- Writing: copy-refinement, de-ai-before-delivery
- Process: third-party (superpowers): brainstorming, writing-plans, executing-plans, verification-before-completion, test-driven-development, systematic-debugging
- Multi-model: multi-stance-audit-fanout

Briefs cite skills by exact name; the validator checks that each exists in the local catalog.

---

## Research backlog

These entries are flagged `verified: needs-research` above. Briefs ignore `needs-research` entries until verified.

Backlog (7 categories):
1. **Gemini ecosystem** (Nano Banana / Veo 3 / Imagen / Search grounding / Jules / Flow / NotebookLM / Antigravity)
2. **xAI / Grok** (Grok-4-fast 2M context / Grok-X integration)
3. **DeepSeek V4** (API setup + integration into chrono MCPs / fanout pool)
4. **Anthropic /ultrareview command behavior** (verify in-session slash-command + cloud-hosted review runtime via live test)
5. **Codex Cloud Agents async access** (verification)
6. **Codex native macOS computer use** (verify access path — CLI vs API-only)
7. **Higgsfield Claude-lane verification** (Codex cannot attest the Claude-only OAuth surface; the independent Claude reviewer must run `claude mcp list` plus one harmless non-generation call such as `higgsfield__models_explore` before any promotion)

Entries flip `needs-research` → `yes`/`no` based on findings.
