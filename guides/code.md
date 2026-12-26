# Code
Updated: 2026-12-23

## Who does what
- Codex (`gpt-6.3-astra`, effort high) builds. Gemini Neon checks its work.
- Every build job says in one line whether it touches money or a live system. If it does, or if it touches security, Claude Opus checks it, at every speed.
- Other work gets a check by another maker only when much depends on it: sign-in, permissions or publishing; a claim like "cannot be bypassed"; a number that decides something; a design that will stay for several releases. A small fix ships on its tests.

## A brief Codex finishes
More on each model is in `models.md`.
- Give the exact build and test commands, from the project's CI file or CONTRIBUTING.
- Say what finished means, including "run it, look at the result, fix what fails". Astra tends to come back after a first version, and "stop for review after the first version" makes that worse.
- Give permission once: "The local tests use throwaway data. Run them, fix what your change broke, and run those again without asking."
- Leave out "always run the tests" and "read these files before every edit". Astra tests by itself; OpenAI says such lines waste time.
- For several fixes in one job: "If one is blocked, skip it, say why, and finish the rest."
- Codex reads 32 KiB of AGENTS.md in total by default and drops the rest. Keep commands near the top, or raise `project_doc_max_bytes`.
- For a fault on a live system, first find out which version runs there and read its real error.

## Tests
- The worker runs the tests for the files it changed and for what uses them. The full suite runs once, on the final merged code. After a failure, repeat only the failed check and what the fix touched.
- If many features share the changed code, name one test from each. A reviewed fix here broke two features nobody had listed.
- Then use the product as a user would, and report what appeared.
- A crash is not a test result. A type check here ran out of memory on Node 25; the project pins 22.

## A review that helps
- Give the goal and the diff to a worker who did not write the code.
- Each finding has a file, a line and a label: important, small, or older than this change. Nothing to fix? Say so first.
- List five small findings at most. An AI author fixes every one, and each fix starts another round.
- Name the kind of mistake, not one line, so that every case gets fixed.
- Confirm each finding in the code before anyone fixes it.
- One round is normal. A second looks only at what changed. Instead of a third, change the approach. One change at Anthropic went through more than fifty rounds overnight, and about 59% of what was flagged had been there since the first pass.
- If a finding keeps coming back, fix the source: a lint rule, a test, this guide or the brief.
- A review does not replace the tests. Our first by Gemini had seven findings, all true, and missed a changed line that five tests depended on.
- Codex's own `codex review --base main` does not count as the check by another maker.

## Tools
- GitHub only through `gh`. `gh pr merge` can put the account owner's name and email into a public merge commit. For a public repository, merge locally with the project's own git name and email, then push.
- A Python tool that needs packages runs as `uv run --with <package> <command>`.
- Two cheap checks that find real faults: `ruff check --select F821,F811,E9` and `shellcheck --severity=error`. The first found test lines here that never ran, because they stood after a `return`.

## Checks that lie
- `test | tail` reports success when the test failed. Run the check alone, or set `pipefail`.
- On a Mac, `git grep -E '\bname\b'` finds nothing and gives no error. Use `git grep -P`.
- Before reporting "none found", search the same way for something you know is there.
