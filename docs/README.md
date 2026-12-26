# Vibe Squad documentation

New here? Start with the [front page](../README.md) or [Getting started](getting-started.md).

- [Install](install/README.md): the five required install steps in order, with checks along the way, plus optional extras.
- [Provider CLIs](install/provider-clis.md): install commands, `PATH` setup, and sign-in checks for `claude`, `codex`, `agy`, and `grok`.

## Understand the system

- [Architecture](architecture.md): Chrono, the four work types, per-attempt git worktrees (not a sandbox), review, and settlement.
- [Chrono instructions](../chrono/CLAUDE.md): how Chrono writes briefs, picks models, and checks results.
- [Craft guides](../guides/): short guides Chrono reads before writing a brief.
- [Work types](../shared/specialists/): the four job kinds (`light`, `build`, `media`, `security`).
- [Runtime map](../shared/specialist-runtime-map.tsv): the usual model and reviewer for each work type.
- [Protocol](../shared/protocol.md): task packet fields, delivery, and completion rules.

## Operate and extend

- [Private configuration](private-config.md): what stays out of Git.
- [Production readiness](production-readiness.md): release checks, public CI limits, and known boundaries.
- [Git hooks](git-hooks.md): local leak guard and validator snapshots.
- [Board MCP surface](board-mcp-surface.md): how to verify a worker's live tool manifest.
- [Security tooling](tooling/security-arsenal-guide.md): optional security CLIs and starting commands.

## Where the truth lives

Vibe Squad is Markdown-first. Human-readable instructions, craft guides, work-type briefs, and policy files hold judgment. Small scripts handle the mechanical checks: separate git worktrees, declared write scope checked at merge, cross-family review rules at dispatch and settlement, keeping private data out of Git, and atomic settlement. None of this is a sandbox, and workers still run with your user access.

This index lists maintained public documentation. Working notes, private operator data, and runtime state are not part of the public export.
