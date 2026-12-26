# Models and how to brief them

Updated: 2026-12-25

"Measured here" means our own jobs, all different: a hint.

**Every model:** the same effort name means something different on each. If high effort fails, change the brief or the model, not the effort. Ask for a list of what failed; helpers leave that out.

## Codex: GPT-6.3 Astra

- **Best at:** building, fixing, websites. It rarely opens a picture unless told to (9 of 349 jobs, measured here).
- **Allowance:** one weekly pool, shared with ChatGPT and its pictures; Plus also has a five-hour limit. Fast mode doubles the use. Ultra effort took 17 minutes against about 10 at high, and finished 81% of jobs against 79% (measured here).
- **Brief:** give the finish line and the exact test commands; leave the method open. "Stop for review after the first version" makes it quit early. Long "ask first" lists make it stop too often. Name the skill it needs; it sees only a list of names.
- **Helpers:** a lead that starts helpers passes `fork_turns: "none"` and gives each a full brief, or they fail with `no rollout found`.
- **Unused so far:** `codex review --base main` (its reviewer) and `codex exec --output-schema <file>` (an answer in a fixed form; not with `review`).

**GPT-6.1 Terra:** screens and computer use, at an eighth of Astra's token rate.

## Claude

One weekly pool, the coordinator included; Pro and Max also have a five-hour limit. By token rate, Fable costs twice Opus, Opus twice Sonnet, and Sonnet twenty times Haiku. Never ask them to write out their reasoning: that can be refused. Ask for the evidence.

- **Opus 5.6:** hard code, reviews of money and security, drawings, 3D. Start at medium. Name the tests you want. It may treat another agent's warning as a rule: call it something to check. For visual work, "Make visuals look better." helps, for 15 to 40% more tokens (maker says).
- **Fable 5.2:** leading other agents, long unattended work. Start at high; xhigh adds little for many more tokens (maker says). Max and Ultra include it up to half the weekly pool. Before an unattended run, check on Anthropic's page when credits are billed. List the steps that need no yes. It takes "never" literally. "You own this codebase" makes it tidy up, and change things nobody asked for.
- **Sonnet 5.6:** lookups and small edits. Add "make the smallest change that fully does this", and limit its searches.
- **Haiku 5.5:** sorting and extracting. Above 100,000 tokens its rate is fivefold. When it searches, give today's date. It may call code done without running it: name the check.
- **Mythos 5.2:** Fable for verified security work. Only when the owner names it.
- **Unused so far:** `/goal <end state>` (a second model checks every turn; also in `claude -p`) and `/code-review`.

## Gemini, through `agy`

One pool, with a five-hour and a weekly limit. Carbon and extra high effort drain it fastest.

- **Neon:** reviewing Codex's work, long reading, research, copy. It starts at high, so ask for medium on simple jobs. It holds 512,000 tokens in `agy`, not a million.
- **Helium:** clear, contained, short jobs. If a run at high effort breaks off, start it again once, then split the job.
- **Carbon:** only the hardest bugs. First a check that shows the fault, then one cause at a time (maker says).
- **Brief:** long material first, the question last. Long answers ignore word targets, so name the sections you want.
- **Unused so far:** `--model gemini-pro-orchestrator-neon` (Neon plans, Helium works), `--json-schema`, and `/teamwork` for reviewing documents.

## Grok 4.7

- **Best at:** what people say on X, and quick checks with sources: 90 seconds, against 141 to 318 for the others (one run each, measured here). Its code was right but slow: no big builds.
- **Allowance:** one weekly pool for chat, pictures and coding. Scripts cannot read it: type `/usage` inside `grok`.
- **Brief:** give handles, a date window and an exit check. It reads about 25,000 tokens at once: long files need paging.
- **Unused so far:** `/deep-research <question>` in an open session (same pool) and `--json-schema`.
