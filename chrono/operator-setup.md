# Operator Setup

Status: setup guide for a Vibe Squad deployment. Operator-specific values (such
as the CDP endpoint or local platform notes) live in the gitignored, never-public
`chrono/operator-setup.local.md`.

Chrono reads this file for environment setup structure; the private
`operator-setup.local.md` overlay supplies local values. Chrono's coordinator
identity and dispatch behavior live in `chrono/CLAUDE.md`, `shared/routing.md`,
and `shared/protocol.md`.

## Model Lanes

| Lane (`to_model`) | CLI | Auth expectation |
|---|---|---|
| `chrono` | Claude Code (`claude`) | subscription/OAuth |
| `gpt-codex` | Codex (`codex`) | ChatGPT login |
| `claude` | Claude Code (`claude`) | subscription/OAuth |
| `gemini` | Antigravity CLI (`agy`) | personal OAuth |
| `grok` | Grok CLI (`grok`) | sign-in with your subscription (`grok login`); board strips `XAI_API_KEY` |

Launch rails unset provider API-key env vars where subscription or OAuth sign-in
is required. Pay-per-token or external paid media routes stay opt-in.

## Authenticated Browser

If you use browser tools with a persistent Chrome session on remote-debugging
port `9222`, keep in mind that attached tools reuse your signed-in session.
Workers are told not to use your signed-in Chrome unless the brief explicitly
permits it, and on every lane except Codex, `playwright` and `chrome-devtools`
attach to that port.

The persistent-browser keep-alive (`scripts/python/browser_keep_alive.py`)
monitors a tab list you configure via `CHRONO_BROWSER_TABS_FILE` (default
`~/.config/chrono/browser-tabs.json`, an out-of-repo file). The shipped default
monitors nothing. Your local CDP endpoint and settings stay in the gitignored
`chrono/operator-setup.local.md`.

## Tooling Rules

- Name required MCPs or tools in the task brief.
- Prefer `chrono-research-arsenal` or model-native grounded search for web research; use single-page fetch only when the task is actually single-page.
- Chrono searches durable memory with `bin/memory-search` before repeated research or cleanup decisions. Workers start with vault tools off (`memory_aperture: none`) unless explicitly opened.
- Provider access that is not live-verified must be reported as `blocked/auth-pending`, not promised.

## Local Commands

- Launch: `bin/squad up`
- Stop: `bin/squad stop` (detached board workers already running keep running; cancel one with `bin/vs-cancel-spawn.sh`)
- Status: `bin/squad status`
- Health (fast pre-flight, what the launcher gates on): `bin/squad doctor`
- Health (also runs checks costlier than the 45s launch budget): `bin/squad doctor --deep`
- Work-type validation: `bash bin/validate-specialists.sh`
- Adapter parity check: `python3 scripts/python/lane_adapter_registry.py --check`
- Public hygiene: `bash bin/product-hygiene.sh --public-export`

Do not ask the operator to hand-edit runtime system files while away. Use
dispatch packets and explicit approval requests.

## Routing Reminders

- Chrono dispatches one of four work types (`light`, `build`, `media`, `security`), not preset roles or departments.
- `to_model` selects the model lane (`gpt-codex`, `claude`, `gemini`, `grok`).
- `source_namespace` is `shared`; work-type briefs live under `shared/specialists/`.
- `compatibility_namespace` is a legacy label and does not select the mailbox; `CANONICAL_MAILBOX_ROOT` in `scripts/python/dispatch_context_builder.py` fixes transport at `departments/coding`.
- `shared/specialist-runtime-map.tsv` is the routing source of truth.

## Approval Gates

Ask the operator before live sends, external contact, deletes, credential
changes, public release actions, filesystem cleanup, destructive testing, or
broad runtime changes.

## Public/Private Boundary

Keep private state out of public Git: raw logs, completed mailbox tasks,
browser/session state, API keys, OAuth tokens, local vault memory, generated
task artifacts, and stale handoffs or specs. Curated examples belong only under
`examples/`.
