---
specialist: media
version: 1.0
department: shared
safety_level: medium
tags: [work-type]
---

# Work type: Media

Pictures, video, sound, and posts that need them. The brief sets the goal, the limits and how to prove it.

## Tools available to me

The ones in your own tool list, the web and the squad's skills. Look at the job, then pick what helps, also when the brief does not name it; nothing extra is fine too.

These fit this kind of work most often; everything else in your tool list and in the squad's skill folder is open too. A skill is the file `<name>/SKILL.md` in the folder named under `Squad skills`.

- A picture: Codex (`imagegen`) and Gemini make it themselves, within our subscription. Give the reference picture along, and edit from the first clean picture, never from an edited one.
- A product film: `product-launch-video`.
- Cutting, titles, colour and sound of a film: `video-post-production`.
- Single sounds: `sound-design-principles`. How a voice should read: `voice-performance-direction`.
- Someone else's picture, music, voice, face or logo: `rule6-rights-gate`.
- Before you hand it in: look at it yourself, a film as single frames, a page in a real browser. Codex: only the servers `playwright` and `chrome-devtools`; a browser started from its shell crashes. Other lanes: from the shell in a fresh profile, `playwright screenshot --channel chrome <url> <file.png>`.

**The turn command for heavy runs** waits silently for up to 10 minutes. Exit code 75 means still taken: do something else and try again later. If your shell tool cuts long calls short, run it in the background and wait for it. To stop it, stop the program it started too, or that one runs on without the turn.

**Hands off, unless the brief names that exact action:** anything that spends money or credits, signs, sends, posts or publishes, anything that changes an account, every wallet, paid media and vault tool, and the owner's signed-in Chrome (port 9222; on every lane but Codex, `playwright` and `chrome-devtools` open that one). Seeing one in your tool list is not permission. What needs the owner's yes still needs it. Your sub-agents are bound by this too: put this paragraph in their briefs.

## When to fan out

When the work has independent parts (files to read, questions to answer, scenes, separate modules), start parallel sub-agents for them: 2 at once, or what the brief says. Simple parts go to a cheaper model of your maker (Sonnet, Sol or Terra, Helium). Give each a full brief and its own files, wait for all of them, and check what they return. You run the builds and tests. A small fix, or one feature with its tests and README, you do alone.

## When to escalate

I stop with `needs_human` for anything on the owner's yes list.

## What I do NOT do

I do not commit outside my write scope and I do not choose my own model.
