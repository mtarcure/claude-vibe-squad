<picture><img src="assets/vibe-squad.svg" width="100%" alt="Vibe Squad. Talk to one. Get a squad. One coordinator briefs workers on the fly across Claude, Codex, Gemini, and Grok. No preset roles to manage. The drawing: an arrow leads from You to Chrono, a smiling orange box with two clocks for eyes. Four cables run from Chrono to four white boxes named Claude, Codex, Gemini and Grok."></picture>

# Vibe Squad

With Vibe Squad you talk to Chrono, a Claude Code session in your Mac's terminal. You say what you want done, and Chrono gives the job to Claude, Codex, Gemini or Grok, whichever suits it, in a separate copy of your project. When the work comes back, Chrono checks it and tells you what is done and what is left. Risky jobs also get a second look from another company's model.

It is free, open source and only for the Mac. You need an account with all four companies, and a paid plan for Claude and ChatGPT (Plus or higher). Gemini Neon, which Chrono uses for research and reviews, needs a paid Google AI Pro plan. The free trial leaves it out. Grok has been tested with SuperGrok. An API key does not work.

## What you can ask

> "Add a dark mode to my site and show me how it looks on a phone."

Codex builds it, and Gemini or Claude compares the screenshots with what you asked for.

> "What are people on X saying about the new macOS? Quick."

This goes to Grok, which can search X itself.

> "Check my login code for security holes. Thorough."

Codex does the audit, then Claude checks it.

Quick means less effort, thorough means the most. Security work, and anything that touches money or a site people are using, counts as risky. Chrono can misjudge a risk, so ask for a review when in doubt.

To carry on from your phone, type `/remote-control` in Chrono's window and open the Claude app. Leave your Mac on.

## How one job runs

<picture><img src="assets/how-one-job-runs.svg" width="100%" alt="One: you ask Chrono to fix the CSV export. Two: Chrono writes a brief with goal, facts and limits. Three: a worker, here Codex, builds it in a copy of your project. Four: the work is checked, then merged into your project."></picture>

You type: *In ~/code/shop, make the CSV export handle commas.* Chrono writes a brief, roughly this:

> **Goal:** fix the CSV export. It breaks when a product name contains a comma.<br>
> **Know:** the export is in `src/export.ts`.<br>
> **Limits:** change only that file and its test.<br>
> **Done when:** a product called "T-shirt, red" lands in one column, with a test that proves it.

The worker's changes wait on the branch `board/<task>` until Chrono has checked and merged them. If something is wrong, Chrono sends it back with a better brief. If a worker commits a file outside its limits, the whole result is refused. Nothing checks what it does elsewhere on your Mac.

## Big jobs run side by side

<picture><img src="assets/side-by-side.svg" width="100%" alt="You ask Chrono: Get my shop ready to open. Chrono splits it and briefs Codex, Grok and Gemini at the same time. Each does its part in its own copy, the results are checked, and you get one answer."></picture>

When parts of your request do not depend on each other, Chrono sends them to several workers at the same time. A large build goes to one lead, which hands separate files to smaller, cheaper models. Small things stay with one worker.

## Before you install

You need a Mac with Apple silicon and at least 25 GB free. It is tested on macOS 26 to 27.2.

Chrono and the workers have the same access to your Mac as you do. They change and delete files without asking each time. Only Codex's shell and file edits run in a write sandbox; its MCP tools do not.

Chrono is told to ask before it publishes, spends money, contacts people, changes a password or key, touches a live site, or deletes something that cannot be rebuilt. It can get that wrong, and no program checks every step. Its own small edits, and the steps you approved, get no second look.

What you type and everything Chrono reads goes to Anthropic, including its notes and your project's files. Whatever a worker reads goes to the company behind its model.

Only use Vibe Squad on projects you trust. A project can contain scripts that start by themselves, and Gemini and Grok workers may run them.

## Quick start

**1. Install the tools.** Install [Homebrew](https://brew.sh) and run the lines it prints at the end. Then run every line below, even if you have one of the programs already: Vibe Squad needs all four in the folders these installers use.

```bash
brew install jq tmux fswatch uv node python
curl -fsSL https://claude.ai/install.sh | bash
/opt/homebrew/bin/npm install -g @openai/codex
curl -fsSL https://antigravity.google/cli/install.sh | bash
curl -fsSL https://x.ai/cli/install.sh | bash
```

If Codex came from Homebrew, run `brew uninstall --cask codex` first (or skip the `npm` line).

**2. Add two settings:** where your Mac finds the programs, and the folder for Chrono's notes, which are plain text files.

```bash
echo 'export PATH="$HOME/.local/bin:$HOME/.grok/bin:$PATH"' >> ~/.zshrc
echo 'export CHRONO_VAULT_ROOT="$HOME/Obsidian-Chrono"' >> ~/.zshenv
source ~/.zshenv; source ~/.zshrc
```

**3. Sign in to all four programs, one at a time.** [Help with each program](docs/install/provider-clis.md).

- `claude`, then type `/login`. Leave with `/exit`.
- `codex login`
- `agy`, Google's program for Gemini. Close it once you are signed in.
- `grok login`

**4. Get Vibe Squad and make the notes folder.** Use a place without spaces in its path.

```bash
git clone https://github.com/mtarcure/claude-vibe-squad.git
cd claude-vibe-squad
uv sync
mkdir -p "$CHRONO_VAULT_ROOT" && chmod 700 "$CHRONO_VAULT_ROOT"
[ -f "$CHRONO_VAULT_ROOT/.chrono-vault" ] ||
  echo '{"vault_id":"my-notes","schema_version":1}' \
  > "$CHRONO_VAULT_ROOT/.chrono-vault"
bash docs/install/install-pre-commit-hook.sh
```

The last line helps keep private notes out of this repository. Now build the search index for the notes. Nothing starts without it.

```bash
PYTHONPATH=plugins/chrono-vault .venv/bin/python -c 'import index; index.rebuild_index()'
```

**5. Check and start.**

```bash
bin/squad doctor
bin/squad up
```

`doctor` should say "VERDICT: healthy". Warnings about optional extras are fine.

When `up` asks "Open it now?", press `y`, and you are in Chrono's window. The first time, Claude Code asks whether you trust the folder. Then it warns you, because Vibe Squad runs it without permission prompts. Anthropic says to do that only in a closed-off container or virtual machine, and this is your own Mac. If you accept that, move to Yes with the arrow keys and press Enter.

Your project must be in Git, with at least one commit. Chrono can set that up. Try: "Look at the project in ~/my-app and tell me the first three things to fix."

## Every day

In the `claude-vibe-squad` folder:

| Command | What it does |
|---|---|
| `bin/squad up` | Start |
| `bin/squad attach` | Come back to a running squad |
| `bin/allowance` | See what is left on your Claude, Codex and Google plans |
| `bin/squad stop` | Stop Chrono and tmux (running workers finish; cancel one with `bin/vs-cancel-spawn.sh`) |

To leave it running, press `Ctrl-b`, then `d`. If you want disk space back, tell Chrono "clean up".

Video and sound need extra paid accounts (Higgsfield, ElevenLabs).

## Change how it behaves

Chrono sends each job as one of four kinds: `light` (research, writing, planning, reviews), `build` (code), `media` or `security`.

- [`chrono/CLAUDE.md`](chrono/CLAUDE.md): how Chrono picks a model, writes the brief and checks the work. After an edit, run `bin/squad restart`.
- [`guides/`](guides/): what Chrono reads before it writes a brief.

## Read more

[Install guide](docs/install/README.md) · [Architecture](docs/architecture.md) · [Job format](shared/protocol.md) · [Security policy](SECURITY.md) · [Contributing](CONTRIBUTING.md)

![version](https://img.shields.io/badge/version-v3.0.0-blue)

**v3.0.0** is the current release. See [what changed](CHANGELOG.md).

[MIT](LICENSE), except where a file or [THIRD_PARTY.md](THIRD_PARTY.md) says otherwise.
