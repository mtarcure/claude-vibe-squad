# Private Config

Do not commit local secrets, browser state, raw logs, or live task outputs.

Private/local (never commit):

- API keys and OAuth tokens
- Provider CLI auth state for Claude, Codex, Gemini (`agy`), and Grok, including local CLI homes and credential stores
- Chrono Vault / Obsidian notes folder (`$CHRONO_VAULT_ROOT`)
- Chrome profiles and CDP session state
- `_state/tmux-logs/`
- `_state/active-tasks.json`
- `_state/board-worktrees/`: per-attempt worker worktrees created by the board
- `_state/task-registry/`: board attempt and generation bookkeeping
- Department inbox, active, outbox, and archive task files
- Doctor, cleanup, morning brief, and nightly logs

`_state/**` is blanket-ignored in `.gitignore`; the list above names what that rule protects.

Public/product:

- `bin/`, `scripts/`, `guides/`, and `shared/` source files
- `shared/specialists/` (the four work types: `light`, `build`, `media`, `security`) and `shared/skills/`
- `model-lanes/*/*` and `departments/*/NAMESPACE.md` shims
- Curated examples under `examples/`
- CI workflows and public docs under `docs/`
- Public references to Chrono MCPs as optional integrations, without private paths or credentials

Use `examples/active-tasks.sample.json` when documenting task registry shape.
