# Production Readiness

Supported platform: Apple silicon macOS (tested on macOS 26 to 27.2).

## What public CI checks (and what it does not)

`.github/workflows/public-validate.yml` runs on Ubuntu on pull requests, pushes to `main` outside `docs/` and `_state/`, daily on a schedule, and by manual dispatch. It runs only in `mtarcure/claude-vibe-squad` (skipped on forks) and checks eight things:

1. Shell syntax across tracked `*.sh` files (`bash -n`).
2. Python syntax compilation across tracked `*.py` files (`python3 -m py_compile`).
3. Dispatch shell ShellCheck gate (`python3 -B scripts/python/tests/test_sendtask_frontmatter_injection.py --shellcheck`).
4. Public work types, lane adapters, capability validation, and skill wiring (`bin/validate-specialists.sh`, `scripts/python/lane_adapter_registry.py --check`, `bin/validate-capabilities.sh`, `bin/validate-capabilities.sh --self-test`).
5. Installed pre-commit hook acceptance of a harmless edit and refusal of a stale version (`docs/install/install-pre-commit-hook.sh`).
6. Coverage-ledger controls (`python3 tools/coverage-ledger/coverage_ledger.py controls`).
7. Column integrity of `shared/registries/recommended-toolchain.tsv`.
8. Security-engagement material scan (`python3 tools/export/target_scan_public.py .`), which looks only for exploit-primitive wording, guard-census record shapes, and campaign-directory citations. It is not a scan for secrets or private data.

Public CI does **not** cover everything. It does not run the Python unit test suite, macOS sandbox probes, provider CLI login checks, local browser checks, or a secret scan. A green public CI run is necessary, not sufficient, to call a release ready.

## How the validators behave outside the maintainer checkout

In a public clone, the private skill-tool registry (`shared/registries/skill-tool-registry.tsv`) is withheld:

- `bin/validate-specialists.sh` runs on a reduced public check set (`index,source,required,existence`) and skips `boundary,parity`, which require the private registry and pinned baseline commit. An injected index or missing-brief defect still fails with exit 1. If the registry is present while the baseline commit is missing, it exits 2.
- `bin/validate-capabilities.sh` emits a typed `registry-not-published` / `not-applicable` result and exits 0 when the registry is absent and untracked; a tracked-but-missing registry still fails closed. In a public clone, exit 0 proves nothing about the withheld registry; only the skill-wiring check after it tests live files.

## Release Checklist

Run these on a fresh macOS checkout with private state outside the clone before cutting a release:

- `python3 scripts/python/validate_release_version.py` (all four version sites agree with `CHANGELOG.md`)
- `for script in $(git ls-files '*.sh'); do bash -n "$script" || exit 1; done`
- `python3 -m py_compile $(git ls-files '*.py')`
- `bash bin/validate-specialists.sh` (reduced public check set in a public clone; full set in maintainer checkout)
- `bash bin/validate-capabilities.sh` (maintainer checkout exercises the private registry)
- `bash bin/test` (maintainer checkout only)
- `bash docs/install/install-pre-commit-hook.sh` and stage a harmless edit to confirm the installed hook passes
- `bash bin/doctor.sh` (and `bin/squad doctor --deep` for slow checks)
- `bash bin/mcp-audit.sh` (maintainer checkout only: audits live CLI and MCP state)
- `bash bin/product-hygiene.sh --public-export` (maintainer checkout only: requires the private denylist)
- Cold-clone setup check following the front-page Quick start, including `uv sync` and `index.rebuild_index()`
- External `CHRONO_VAULT_ROOT` check proving no note or credential lands in the checkout
- Bounded native-CLI probes across `codex`, `claude`, `agy`, and `grok`

## Public Commands

- `bin/squad up`: starts Chrono and the board after the first-run warning and pre-flight `doctor` gate.
- `bin/squad up --safe`: skips the first-run warning and `doctor` gate; permissions are unchanged.
- `bin/squad restart`: stops the tmux session, verifies it and its status pollers are absent, and relaunches. Detached board workers already running are not stopped or checked; cancel one with `bin/vs-cancel-spawn.sh`.
- `bin/squad stop`: writes a handoff and stops the tmux session. Detached board workers already running keep running; cancel one with `bin/vs-cancel-spawn.sh`.
- `bin/squad status`: prints live board state.
- `bin/squad doctor` (`--deep` for slow checks): runs host and repository health checks.
- `bin/allowance`: shows remaining Claude, Codex, and Google plan allowance.

## Script Policy

Keep public entrypoints stable even when implementation moves:

- `bin/squad` is the main lifecycle interface.
- `scripts/send-task.sh` is Chrono's dispatch wrapper.
- `bin/send-task.sh` is the hardened dispatch primitive.
- Small shell wrappers are acceptable around Python implementations when they preserve a stable command name.

## Known Limitations

- Chrono and workers run with your user privileges, without permission prompts, and without a host sandbox (only Codex's shell and file edits run in a write sandbox; its MCP tools do not). Hostile repository files, web pages, or MCP responses can trigger prompt injection with your local access.
- Public CI runs on Ubuntu and cannot test macOS `sandbox-exec`, `launchd`, provider OAuth sessions, or Chrome CDP.
- A maintainer-local pass is not proof of a clean stranger install; fresh-clone acceptance stays a manual release gate.
- MCP audit checks stdio server liveness, while per-CLI MCP invocation still depends on each upstream CLI.
