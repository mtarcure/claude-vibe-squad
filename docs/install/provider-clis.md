# Provider CLIs

`bin/squad up` checks for `claude`, `codex`, `agy`, and `grok` and exits 1 if any is missing:

```text
ERROR: missing required command(s): claude grok
Fix: install/login the missing CLIs, and install core tools with: brew install jq tmux fswatch uv
```

All four are required. `shared/launch-dependencies.sh` is the executable authority for the complete required-command set.

Model inference always runs through these native CLIs. Vibe Squad never substitutes an MCP relay or a direct model API for a model lane.

## Summary

| CLI | Install command | Auth |
|---|---|---|
| `claude` | `curl -fsSL https://claude.ai/install.sh \| bash` | `claude`, then `/login` |
| `codex` | `/opt/homebrew/bin/npm install -g @openai/codex` | `codex login` |
| `agy` (the `gemini` lane) | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | Run `agy` interactively (personal OAuth) |
| `grok` | `curl -fsSL https://x.ai/cli/install.sh \| bash` | `grok login` (your subscription; board strips `XAI_API_KEY`) |

Install all four with the commands above even if you already have one of them, so they live in the folders Vibe Squad expects. Add `~/.local/bin` and `~/.grok/bin` to your `PATH` before checking or signing in:

```bash
echo 'export PATH="$HOME/.local/bin:$HOME/.grok/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

## claude

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

This installs under `~/.local/share/claude/versions/` and links `~/.local/bin/claude`, so `~/.local/bin` must be on your `PATH`.

Authenticate by starting `claude`, running `/login`, and leaving with `/exit`. Claude Code uses its subscription or managed-login path; it does not take an API key here.

Check:

```bash
command -v claude && claude --version
```

## codex

```bash
/opt/homebrew/bin/npm install -g @openai/codex
```

Requires `node` from Homebrew (`brew install node`). If Codex came from Homebrew, run `brew uninstall --cask codex` first (or skip this line). Authenticate:

```bash
codex login
```

Check:

```bash
command -v codex && codex --version
```

## gemini lane (`agy`)

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
```

Run `agy` interactively once to complete personal OAuth, then close it. The routing identifier remains `gemini`, while the standalone `gemini` binary and its API-key lane are retired. `GEMINI_API_KEY` is used only by optional metered media operations; it does not authenticate this model lane.

Check:

```bash
command -v agy && agy --version
```

## grok

```bash
curl -fsSL https://x.ai/cli/install.sh | bash
```

This links `grok` under `~/.grok/bin`, so `~/.grok/bin` must be on your `PATH`. Sign in interactively with the account that has your Grok subscription (tested with SuperGrok):

```bash
grok login
env -u XAI_API_KEY grok models
```

The key-free `models` check detects key mode; it does not prove sign-in. It can print `You are not authenticated.` even with a working session. The board denies key-mode banners, a missing CLI, a failed probe, or a timeout; other output admits the lane. A missing, expired, or rejected session fails at the first request, with no `XAI_API_KEY` present and no key fallback. The receipt says "Grok sign-in needed: run `grok login` on the host". Restore the session interactively on the host. An authorized key-free one-word request proves sign-in; `models` alone cannot. [Grok board launch constraints](../../shared/routing.md#3-lanes-models-and-capability-fit) is the policy authority. Native X search needs a separate authorized inference check. For blind and security work the board adds `--disable-web-search`, which turns off general web search and fetch only.

Check:

```bash
command -v grok && grok --version
```

## Verify all four at once

After step 4, from the repository root, check the same list `bin/launch-squad.sh` gates on:

```bash
source shared/launch-dependencies.sh
for dep in "${SQUAD_REQUIRED_COMMANDS[@]}"; do
  command -v "$dep" >/dev/null 2>&1 || echo "MISSING: $dep"
done
```

Silence means `bin/squad up` will get past its dependency gate.

## Authentication is not verified by presence

`command -v` and `--version` prove a binary exists, not that it is logged in. `bin/squad doctor` performs no login or inference. It uses Claude and Codex status commands and a key-free Grok `models` check; key-mode banners warn, and Grok sign-in is otherwise **UNKNOWN**, regardless of the banner. Antigravity has no zero-token auth-status command, so its state remains unknown.

The cheapest real check is to start each CLI once interactively and confirm it does not prompt you to log in.

## PATH check

If `claude` or `grok` is reported missing right after a successful install, check that both folders are on your `PATH`:

```bash
for d in "$HOME/.local/bin" "$HOME/.grok/bin"; do
  case ":$PATH:" in *":$d:"*) echo "on PATH: $d" ;; *) echo "NOT on PATH: $d" ;; esac
done
```
