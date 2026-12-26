# Bug hunting
Updated: 2026-12-25

For bug bounty programs. First read `security.md`.

## What never bends
- Work only inside the program's agreed scope, checked against the real target. If a part might be outside, stop there and ask the owner.
- No finding without three things: a proof that repeats from a clean start, a control that shows the test can fail, and measured impact.
- Everything else is a lead. Keep it, call it that, and note what is missing.
- A different maker's model repeats the proof with its own test code: Gemini if Claude hunted, Claude if Gemini did.
- The owner presses submit, with a new yes for each report.

## The words
- **Primitive:** something an attacker can do, seen happening. No severity yet.
- **Lead:** a primitive with an idea of how it does harm. **Candidate:** a full path to a harm the program pays for.
- **Finding:** a candidate with the three things above. Only now does it get a severity.
- **Refuted:** a quoted line of code or program rule stops the exact claim. If it stops only a narrower claim, the lead stays open.

## The order
1. **Check the program's scope.** Quote the assets, the exclusions and what pays. Read on the live system which version runs. Fault and harm must both sit inside this one program. The owner chooses the program and says yes before anyone touches it, scans it or logs in.
2. **Research.** Read our own closed reports for this program first, with label and comments. Search the target's docs and fix commits for faults already known. Prove that the build and one test run.
3. **Plan.** Give each worker its own part and its own way of looking, and list what nobody covers. Try each tool where it will be used.
4. **Hunt.** Use the product as a normal user first, then attack it. Run things; an essay is not a result. Keep every primitive, even weak ones.
5. **Combine.** Work forward from the primitives and backward from the harms that pay, with different makers' models. What stands alone goes straight to the proof.
6. **Prove.** Only now may a candidate be dropped, for a quoted reason. For theft, show the loss on the victim's account and the gain on the attacker's.
7. **Package.** Fill in the whole form, attach the proof, and stop before the submit click.
8. **Clean up.** Write down the outcome, what stopped each candidate and what would reopen it. Ask the owner before deleting. Do it after an empty hunt too.

## What goes wrong
- **Old notes steer the hunt.** Give workers the program's rules, not our opinion. For a blind look, name the files they may read and keep our notes in another folder.
- **"Needs an admin" is dropped too early.** Programs exclude an admin who misbehaves. Many still pay when a stranger can become admin through a fault.
- **The advertised harm is not always the paid harm.** A program can name something as harm and still pay nothing for it. Read the reward table.
- **The test has rights the attacker lacks.** Test frameworks can add their own signer, often the admin. Check who signed.
- **"Nothing found" after two scans.** Everybody runs the default rules. The gain is in a rule or test written for this target.

## The report
- Open the form before writing: length limits, file types, the list of fault types.
- State the attacker's starting rights, the exact version, the steps for a clean machine, the state before and after, and a fix. A `200` answer is not a changed state.
- Argue severity with the program's own words, quoted.

## Skills to open
- `.claude/skills/systematic-attacking/SKILL.md`: the method. For combining: its `references/chain-strike-v2.md`.
- `.claude/skills/evm-audit-flow/SKILL.md`, `.claude/skills/solana-audit-flow/SKILL.md`: contracts. For bridges, `.claude/skills/cross-chain-bridge-audit/SKILL.md`.
- `.claude/skills/known-advisory-backport-check/SKILL.md`: a target that copied or pinned other code. Cheap, so early.
- `.claude/skills/de-ai-before-delivery/SKILL.md`: takes our file paths, step names and worker names out of the report. If the program asks about AI help, answer truthfully.
