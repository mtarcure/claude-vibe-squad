# Install

The supported install path, in the same order as the [front page](../../README.md#quick-start), with checks along the way. Do not move to the next step until the check passes: an installed file is not proof that a tool works.

Vibe Squad is for Apple silicon Macs (tested on macOS 26 to 27.2, with at least 25 GB free).

| # | Step | Guide |
|---|---|---|
| 1 | Install the tools (Homebrew packages and the four CLIs) | below and [provider-clis.md](provider-clis.md) |
| 2 | Add two shell settings (`PATH` and `CHRONO_VAULT_ROOT`) | below |
| 3 | Sign in to all four programs | [provider-clis.md](provider-clis.md) |
| 4 | Clone Vibe Squad, make the notes folder, install the hook, and build the index | below |
| 5 | Check and start | below |
| 6 | Optional: the launchd routines | below |
| 7 | Optional: utility MCPs | below |

Steps 1 to 5 are required. Steps 6 and 7 are optional, and skipping them leaves everything else working (see [What "optional" means](#what-optional-means)).

## 1. Install the tools

Install [Homebrew](https://brew.sh) and run the lines it prints at the end. Then run every line below, even if you already have one of the programs: Vibe Squad expects them in the folders these installers use.

```bash
brew install jq tmux fswatch uv node python
curl -fsSL https://claude.ai/install.sh | bash
/opt/homebrew/bin/npm install -g @openai/codex
curl -fsSL https://antigravity.google/cli/install.sh | bash
curl -fsSL https://x.ai/cli/install.sh | bash
```

If Codex came from Homebrew, run `brew uninstall --cask codex` first (or skip the `npm` line). These run vendor installers as your user; inspect scripts before running them, or pin a package version where npm supports it. `curl` ships with macOS. Details for each CLI live in [provider-clis.md](provider-clis.md).

Check the Homebrew tools:

```bash
for t in jq tmux fswatch uv node python3 curl; do command -v "$t" || echo "MISSING: $t"; done
```

## 2. Add two settings

Put `~/.local/bin` and `~/.grok/bin` on your `PATH`, and set `CHRONO_VAULT_ROOT` to a folder outside the clone where Chrono keeps plain Markdown notes:

```bash
echo 'export PATH="$HOME/.local/bin:$HOME/.grok/bin:$PATH"' >> ~/.zshrc
echo 'export CHRONO_VAULT_ROOT="$HOME/Obsidian-Chrono"' >> ~/.zshenv
source ~/.zshenv; source ~/.zshrc
```

Check:

```bash
echo "$CHRONO_VAULT_ROOT"
for t in claude codex agy grok; do command -v "$t" && "$t" --version || echo "MISSING: $t"; done
```

## 3. Sign in to all four programs

Sign in one at a time. `bin/squad up` exits 1 if any of `claude`, `codex`, `agy` (the `gemini` lane), or `grok` is missing.

- `claude`, then type `/login`. Leave with `/exit`.
- `codex login`
- `agy`, Google's program for Gemini. Close it once you are signed in.
- `grok login`

Per-CLI sign-in details, auth checks, and Grok session notes are in [provider-clis.md](provider-clis.md).

## 4. Get Vibe Squad and make the notes folder

Clone the repository, build `.venv` (which pins Python 3.13 via `.python-version` and needs network access on first run), create the notes folder outside the clone, install the local leak guard, and build the vault search index:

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

Nothing starts without the search index. The hook installer copies the private-memory leak guard and reviewed validators into Git's private `.git/hooks/` directory (never symlinked into the worktree and never via `core.hooksPath`). If an unrelated pre-commit hook already exists, review its bytes and pass `--replace-unmanaged-sha256 <sha256>`. See [Git hooks](../git-hooks.md) for details.

Check:

```bash
.venv/bin/python --version   # expect Python 3.13.x
source shared/launch-dependencies.sh
for dep in "${SQUAD_REQUIRED_COMMANDS[@]}"; do
  command -v "$dep" >/dev/null 2>&1 || echo "MISSING: $dep"
done
test -x "$(git rev-parse --path-format=absolute --git-common-dir)/hooks/pre-commit"
bash bin/doctor.sh --check-pre-commit-hook   # expect an OK line and exit 0
git config --show-origin --get-all core.hooksPath  # expect no output and exit 1
```

## 5. Check and start

```bash
bin/squad doctor
bin/squad up
```

`doctor` should print `VERDICT: healthy`. Warnings about optional extras are fine, but read its "could not determine" and "NOT MEASURED IN FAST MODE" sections: those are **not** passes. Run `bin/squad doctor --deep` for the slower checks.

Everything below is optional.

## 6. The launchd routines (optional)

`bin/install-routines.sh` installs optional maintenance LaunchAgents (`com.claudevibesquad.nightly`, `com.chrono.squad-monitor`, and `com.vibesquad.memory-tripwire`). Dispatch, review, memory, and Chrono do not need them.

**Security note:** every installed LaunchAgent executes scripts directly from your checkout on a schedule (`com.vibesquad.memory-tripwire` every 60 seconds, `com.chrono.squad-monitor` every 120 seconds, and `com.claudevibesquad.nightly` daily at 03:00 after sourcing `$HOME/.config/shell/secrets.zsh`). Unload them before checking out an untrusted branch:

```bash
bash bin/install-routines.sh --uninstall
```

Preview, install, check, or uninstall:

```bash
bash bin/install-routines.sh --dry-run
bash bin/install-routines.sh
bash bin/install-routines.sh --status
bash bin/install-routines.sh --uninstall
```

## 7. Utility MCPs (optional)

Memory, research, and media integrations. These are tools, not model transports: model inference always runs through the native CLIs.

```bash
bash scripts/bootstrap-mcps.sh --dry-run   # show what would change
bash scripts/bootstrap-mcps.sh             # register them
```

Check:

```bash
bash scripts/bootstrap-mcps.sh --status
```

The guarded security MCPs (`guarded-semgrep`, `guarded-slither`, `guarded-solodit`) were retired on 2026-10-27; run the Semgrep and Slither CLIs directly (see [security-mcps.md](security-mcps.md)).

## What "optional" means

An optional dependency that is absent disables only the feature it provides, announces that it is missing, and leaves everything else working. A check that reports healthy because it could not measure anything is a defect, not a pass.

- No `secrets.zsh`: optional research and media integrations stay off; nothing else changes.
- An uninstalled provider CLI: `scripts/bootstrap-mcps.sh --status` reports `UNKNOWN (not measured)` instead of guessing.
- No launchd routines: dispatch, review, memory, and Chrono are unaffected.

The four provider CLIs (`claude`, `codex`, `agy`, `grok`) and core tools (`tmux`, `fswatch`, `jq`, `curl`, `uv`, `node`, `python`) are **not** optional.
