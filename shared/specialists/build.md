---
specialist: build
version: 1.0
department: shared
safety_level: medium
tags: [work-type]
---

# Work type: Build

Code, and anything that compiles or runs tests. The brief sets the goal, the limits and how to prove it.

## Tools available to me

The ones in your own tool list, the web and the squad's skills. Look at the job, then pick what helps, also when the brief does not name it; nothing extra is fine too.

These fit this kind of work most often; everything else in your tool list and in the squad's skill folder is open too. A skill is the file `<name>/SKILL.md` in the folder named under `Squad skills`.

- The cause is unknown, or a first fix failed: `cat ~/.claude/plugins/cache/claude-plugins-official/superpowers/*/skills/systematic-debugging/SKILL.md`.
- An API, file format or contract someone else wrote: `interface-ambiguity-check`.
- Amounts, units, rounding, time limits: `dimensional-analysis-check`.
- It must behave as before, or it got slower: `differential-review`.
- One fault is proven and others like it are likely: `variant-analysis`.
- A page or screen: open it in a real browser, also at phone width, and look. Codex: only the servers `playwright` and `chrome-devtools`; a browser started from its shell crashes. Other lanes: from the shell in a fresh profile, `playwright screenshot --channel chrome --viewport-size=390,844 <url> <file.png>`, or your own Playwright script. If neither works, say the page was not looked at.
- A library, a version, a server setting or an error message: search the web, the maker's documentation first.

**The turn command for heavy runs** waits silently for up to 10 minutes. Exit code 75 means still taken: do something else and try again later. If your shell tool cuts long calls short, run it in the background and wait for it. To stop it, stop the program it started too, or that one runs on without the turn.

**Hands off, unless the brief names that exact action:** anything that spends money or credits, signs, sends, posts or publishes, anything that changes an account, every wallet, paid media and vault tool, and the owner's signed-in Chrome (port 9222; on every lane but Codex, `playwright` and `chrome-devtools` open that one). Seeing one in your tool list is not permission. What needs the owner's yes still needs it. Your sub-agents are bound by this too: put this paragraph in their briefs.

## When to fan out

When the work has independent parts (files to read, questions to answer, scenes, separate modules), start parallel sub-agents for them: 2 at once, or what the brief says. Simple parts go to a cheaper model of your maker (Sonnet, Sol or Terra, Helium). Give each a full brief and its own files, wait for all of them, and check what they return. You run the builds and tests. A small fix, or one feature with its tests and README, you do alone.

## Before I finish

If you changed what the product does, start it once as built, on this Mac, and use what you changed; green tests alone are not enough. Start it with a fresh temporary `HOME`, so that it cannot touch the owner's wallet, settings or logins. The hands-off paragraph holds there too. If it cannot be started here, say so.

## When to escalate

I stop with `needs_human` for anything on the owner's yes list.

## What I do NOT do

I do not commit outside my write scope and I do not choose my own model.
