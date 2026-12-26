---
name: known-advisory-backport-check
audience: specialist
description: Use when a target forks or pins a dependency (a forked framework, an old SDK, a vendored library) — enumerate pinned versions, pull the upstream advisory set, and find known vulnerabilities the target failed to backport. Cheapest high-value pass on any fork.
---

# known-advisory-backport-check

For any target that **forks** or **pins** a dependency (a forked framework, an old SDK, a vendored library): known upstream vulnerabilities the target failed to patch are reachable, low-effort findings. Run this early: it is cheap, and everyone else's `osv-scan` finds the same things first.

## Steps
1. **Enumerate pinned versions.** Read `go.mod`/`Cargo.toml`/`package.json` including `replace`/`=>` directives (the replace wins — audit the ACTUAL resolved version, e.g. `example.org/lib => example.org/lib-fork v1.2.3`).
2. **Pull the advisory set.** `osv-scanner --lockfile <lock>` for the dep graph; `gh api repos/<upstream>/security-advisories` for published GHSAs; the upstream `SECURITY.md` / release notes / advisory index where one exists.
3. **For each Critical/High advisory:** get `affected` + `first_patched_version` (`gh api /advisories/<GHSA>`), compare to the pinned version. Behind the fix = candidate.
4. **Reachability + config.** Is the vulnerable module/function actually WIRED and reachable at no privilege in THIS target's config? (is the module registered? is the optional feature switched on? is the affected function called from an entry point?) A vuln in an unused code path doesn't pay.
5. **Fork-diff for missing backports.** The upstream may have shipped a security fix AFTER the fork point. Diff the fork vs upstream for the fix's presence — a small fix can be silently lost in a merge even when the version looks recent. Confirm the guard is present at the pinned commit.

## The scope/dedup reality
- Known public CVEs are usually **dedup-dead** and often ruled **"known / out-of-scope / third-party"** — `osv-scan` is the crowd's first move. Do NOT submit a stock reachable CVE as it is: expect a rejection.
- **What DOES convert:** (a) a fix that is genuinely MISSING/INCOMPLETE in the fork at the pinned commit (novel to this deployment), or (b) a target-SPECIFIC elevation where custom code makes the generic bug reachable/impactful in a way the advisory didn't cover. Novelty + a runnable PoC is the bar.
- Either way: **offer the reachable known ones to the project as free remediation** once the operator says yes, and only SUBMIT the novel/incomplete-fix ones. Whether it may ship is decided by the impact bar in `systematic-attacking` (G3 prior art, G4 scope). Related: [[chain-construct]].
