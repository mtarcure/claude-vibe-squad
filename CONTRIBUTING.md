# Contributing

Vibe Squad is intentionally small and Markdown-first. Contributions should make a single-operator local squad easier to run, safer to leave unattended, or clearer to audit.

## Architecture Rules

- Chrono is the only controller.
- Codex, Claude, Gemini (`agy`), and Grok are model lanes, not department owners.
- Jobs use four work types (`light`, `build`, `media`, `security`) under `shared/specialists/`.
- `shared/specialist-runtime-map.tsv` maps those four work types to their default lanes and reviewers.
- `departments/coding` is the canonical mailbox compatibility path only.
- Coordinator instructions (`chrono/CLAUDE.md`), craft guides (`guides/`), work-type briefs, model lead prompts, and protocol rules stay in Markdown.
- Scripts are launch, dispatch, watcher, validator, and routine rails.

## Editing Guides and Work Types

- Add or refine field craft guidance in `guides/` rather than creating preset roles.
- Update Chrono's orchestration rules in `chrono/CLAUDE.md`.
- Update work-type tool lists or safety notes in `shared/specialists/{light,build,media,security}.md`.
- Keep prompts short and non-conflicting; do not duplicate the same rule across several files, and do not reintroduce preset role rosters or modes.

## Safety

No patch should introduce silent live sends, silent deletes, credential changes, private-memory export, or public-release changes without operator approval. Security work, and any job that touches money or a live system, require cross-family review. Reviewers are instructed to change nothing and are normally given no write area; that limits what is merged, not what the process can do.

## Development Checks

**First, in every fresh clone, install the reviewed pre-commit guard outside the worktree:**

```bash
bash docs/install/install-pre-commit-hook.sh
```

The installer copies the private-memory leak guard and reviewed validators into Git's private `.git/hooks/` directory. Never point `core.hooksPath` at `.githooks` or symlink a hook back into the worktree: a checked-out branch could then replace code that runs as you on the next commit. Re-run the installer after pulling a guard update. Details live in [docs/git-hooks.md](docs/git-hooks.md).

Run the relevant checks before opening a PR:

```bash
python3 scripts/python/validate_release_version.py
for script in $(git ls-files '*.sh'); do
  bash -n "$script" || exit 1
done
python3 -m py_compile $(git ls-files '*.py')
bash bin/validate-specialists.sh
bash bin/doctor.sh
```

In a public clone, `validate-specialists.sh` runs on its public check set and prints non-fatal `registry-not-published` warnings because the private skill-tool registry is withheld. A warning there is expected; a non-zero exit is a real failure.

Maintainer-only (reads the private identifier denylist, which the public tree does not carry; exits early in a public clone):

```bash
bash bin/product-hygiene.sh --public-export
```

The public repo's CI (`.github/workflows/public-validate.yml`) runs on pull requests, pushes to `main` outside `docs/` and `_state/`, daily, and by hand (in the upstream repo only, not forks); see [docs/production-readiness.md](docs/production-readiness.md) for what it covers and what it skips.

## Style

- Bash: `set -uo pipefail`, `mkdir -p` before writes, atomic writes for state files.
- Python: keep scripts under `scripts/python/`; use type hints where they clarify behavior.
- Markdown: YAML frontmatter for work-type briefs and profiles; plain words, short sentences, no dashes as pauses, and no stale release-plan prose in canonical prompts.

By contributing original material, you agree to license it under the repository's MIT License, except where an accompanying file-specific license requires otherwise; see [THIRD_PARTY.md](THIRD_PARTY.md).
