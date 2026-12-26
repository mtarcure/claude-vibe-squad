# Getting started

This page walks through the same five steps as the [front page](../README.md#quick-start), with the checks and caveats that do not fit there. For a compact checklist with a verify command after every step, see [docs/install](install/README.md).

## 1. Install the tools

You need an Apple silicon Mac (tested on macOS 26 to 27.2) with at least 25 GB free. Install [Homebrew](https://brew.sh) and run the lines it prints at the end, then install the core packages and all four provider CLIs:

```bash
brew install jq tmux fswatch uv node python
curl -fsSL https://claude.ai/install.sh | bash
/opt/homebrew/bin/npm install -g @openai/codex
curl -fsSL https://antigravity.google/cli/install.sh | bash
curl -fsSL https://x.ai/cli/install.sh | bash
```

If Codex came from Homebrew, run `brew uninstall --cask codex` first (or skip the `npm` line). All four provider CLIs (`claude`, `codex`, `agy`, `grok`) are required: `bin/squad up` exits 1 if any is missing. Model inference always runs through these native CLIs, never through an MCP server. Read vendor installer scripts before piping them to a shell, or pin a version with npm when you prefer.

## 2. Add two settings

Put the CLI install folders on your `PATH` and choose a folder outside this repository for Chrono's plain Markdown notes:

```bash
echo 'export PATH="$HOME/.local/bin:$HOME/.grok/bin:$PATH"' >> ~/.zshrc
echo 'export CHRONO_VAULT_ROOT="$HOME/Obsidian-Chrono"' >> ~/.zshenv
source ~/.zshenv; source ~/.zshrc
```

Keep `CHRONO_VAULT_ROOT` stable across sessions and never place it inside the clone. See the [Chrono Vault guide](../plugins/chrono-vault/README.md) for its data model and privacy boundary.

## 3. Sign in to all four programs

Sign in to each CLI interactively, one at a time:

- `claude`, then `/login` and `/exit`
- `codex login`
- `agy` (Google's CLI for the `gemini` lane; close it once signed in)
- `grok login`

`claude`, `codex`, and `agy` use their subscription or personal OAuth sign-in (`GEMINI_API_KEY` is never used for the `gemini` model lane). Grok uses your subscription sign-in via `grok login`; the board strips `XAI_API_KEY`. Full auth checks and `PATH` troubleshooting are in [Provider CLIs](install/provider-clis.md).

## 4. Get Vibe Squad and make the notes folder

Clone the repo, create `.venv`, initialize the notes folder, install the local leak guard, and build the vault search index:

```bash
git clone https://github.com/mtarcure/claude-vibe-squad.git
cd claude-vibe-squad
uv sync
mkdir -p "$CHRONO_VAULT_ROOT" && chmod 700 "$CHRONO_VAULT_ROOT"
[ -f "$CHRONO_VAULT_ROOT/.chrono-vault" ] ||
  echo '{"vault_id":"my-notes","schema_version":1}' \
  > "$CHRONO_VAULT_ROOT/.chrono-vault"
bash docs/install/install-pre-commit-hook.sh
PYTHONPATH=plugins/chrono-vault .venv/bin/python -c 'import index; index.rebuild_index()'
```

The search index step is required before first launch. Verify the full required-command set against the repository's authoritative list from the repo root:

```bash
source shared/launch-dependencies.sh
for dep in "${SQUAD_REQUIRED_COMMANDS[@]}"; do
  command -v "$dep" >/dev/null 2>&1 || echo "MISSING: $dep"
done
```

## 5. Check and start

```bash
bin/squad doctor
bin/squad up
```

`doctor` has two modes. The default is the fast pre-flight run that `bin/squad up` gates on under `SQUAD_DOCTOR_TIMEOUT` (45 seconds). Slower checks are deferred and listed under **NOT MEASURED IN FAST MODE**; those are not passes. Run `bin/squad doctor --deep` when you want them measured.

`bin/squad up --safe` does not pick a safer permission profile (none exists). It only skips the first-run autonomy warning and the pre-flight `doctor` gate; permissions for Chrono and workers are identical either way. Plain `bin/squad up` is stricter on a fresh install.

Ask Chrono for work in plain language. Chrono assigns one of four work types (`light`, `build`, `media`, `security`), chooses the model and effort (`quick`, `normal`, or `thorough`), and adds cross-family review for security work, money, or live systems.

Daily lifecycle commands:

```bash
bin/squad status
bin/squad attach
bin/allowance
bin/squad stop
```

`bin/squad stop` stops Chrono and tmux. Detached board workers already running keep running until they finish; cancel one with `bin/vs-cancel-spawn.sh`.

## 6. Optional: launchd routines and utility MCPs

Neither is required to run Vibe Squad.

- **Launchd routines** (optional nightly, monitor, and memory-tripwire jobs): read the checkout-execution warning in [Install](install/README.md#6-the-launchd-routines-optional) first, because loaded agents execute code directly from your checkout on a short cadence (every 60 seconds for the memory tripwire, every 120 seconds for the monitor). Unload agents before checking out an untrusted branch.
- **Utility MCPs** (memory, research, and media integrations; never model transports): preview with `bash scripts/bootstrap-mcps.sh --dry-run` before running `bash scripts/bootstrap-mcps.sh`. If you enable optional metered Gemini media operations, provide `GEMINI_API_KEY` through your local secret store or shell environment, never in the repository. Guarded security MCPs were retired on 2026-10-27; see [Security tooling](tooling/security-arsenal-guide.md).

For the security and privacy model, read [Architecture](architecture.md) and [Private configuration](private-config.md).
