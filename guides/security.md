# Security
Updated: 2026-12-25

For checking our own code, or code whose owner asked for it. For bug bounties, open `bug-hunting.md` too.

## Who does it
- Our own code: Codex on its normal model, then a check by Claude Opus. If Claude did the work, another maker checks it.
- Someone else's code, with the owner's written permission: start on Claude Opus or Gemini, and let the other one check.
- A maker's safety filter can also stop ordinary work. What to do then stands under "The brief".

## The brief
- Say who owns the code, who allowed the work, what is included, and when to stop.
- Add: "If you will not build a part as asked, say so plainly. Do not build something weaker." After any rewrite of a plan, compare each part with the approved text.
- Have the report written to its file section by section. If the last message is lost, the work is not.
- A tool marked "optional" will not be run.
- If a model refuses or the filter stops a job, do not reword the request to get past it, and do not send it to another maker. Tell the owner, who decides.

## Tools and their traps
- **Semgrep:** run each rule on a known bad sample first. A broken rule file gives an empty result list and exit code 7. A pattern that does not fit gives an empty list and exit code 0: `$X.call(...)` misses `to.call{value: 1}("")`. `$X.call{value: $V}(...)` finds it, but not a call that also sets `gas`; that needs its own pattern (measured, 1.157.0).
- **Slither:** a list of places to read, not a verdict. It also marks functions that already have a guard. It runs `forge clean`, so work in a copy and allow that in the brief.
- **Foundry:** `forge test --offline --no-match-path '*Fork*'` leaves out the tests that need a network. Say in the report that these did not run.
- **Halmos:** `--loop` is 2 unless you set it, and deeper loops are cut. It can also invent hash collisions. Repeat every counterexample as a normal Foundry test.
- **Gitleaks:** let its exit code decide the merge: `gitleaks git --log-opts=A..B --exit-code 1 && git merge ...`. Never print the value it found.
- **Licences:** Semgrep's own rules are for internal use only, so work for someone else needs your own rules. CodeQL is free only on open source code.
- **Contracts:** compare every fixed address and constant in the code with the live chain, read-only.

## Tests that prove nothing
- `vm.prank(admin); c.grant(c.ROLE(), x);` The inner call uses up the prank. Read the role first.
- A pranked address pays from its own balance. Without `vm.deal`, every paying call fails.
- A fuzz run can pass although no call worked. Count the successes, check the count in `afterInvariant`, and list which entry points were reached.
- Give each tool one property that must fail. If that passes too, the other results mean nothing.
- A guard in your own mock says nothing about the real contract.
- To claim "anyone can do this", repeat the same call and change only the sender, to one without rights. It must still work.

## Judging the result
- A finding names the way in, who can use it, what they gain, and the test that shows it. Ten uses of one bad helper are one finding.
- "Clean" counts only when the whole input was read. Say what was not checked.
- An approval step is proven by trying to get past it, not by reading its settings.

## Skills to open
- `.claude/skills/evm-audit-flow/SKILL.md`: Solidity, tool by tool.
- `.claude/skills/solana-audit-flow/SKILL.md`: Solana. Slither has no Solana checks.
- `.claude/skills/agentic-safety-audit/SKILL.md`: agents, MCP servers, prompt injection.
- `.claude/skills/supply-chain-audit/SKILL.md`: dependencies and releases.
