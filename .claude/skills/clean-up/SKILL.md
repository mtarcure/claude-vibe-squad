---
name: clean-up
description: Use when the owner says "clean up", "free up space" or "tidy up", or complains that the disk is full. Goes through the whole list once: stuck jobs, finished folders, disk, old lists, memory and swap, then shows one small before-and-after box. Only on the owner's word; the orchestrator never starts it by itself.
audience: chrono
---

# Clean up

"Clean up" means this whole list, in this order. It is the owner's yes for everything that can be rebuilt. What cannot be rebuilt is named and asked once, at the end. Paths start at the squad's root folder.

**Before.** Note four numbers: disk free, swap, open jobs, open lines.

```bash
bin/disk-hygiene.sh --plan       # what could go; deletes nothing
sysctl -n vm.swapusage
bin/chrono-resume-capsule.sh     # then read _state/chrono/resume.md
```

1. **Jobs.** Take every blocked, held or unanswered job and read its answer. Then close it (`python3 scripts/python/registry_reconciler.py --close-task ID --close-reason '<what became of it>'`), send it again, or write down the one thing it needs. A job held for a second opinion or a yes stays until it has it.
2. **Folders.** In the project that was just finished: `git worktree list` and `git branch --merged`. Merged and saved elsewhere goes. Unsaved changes or an unmerged branch: name it, leave it.
3. **Disk.** `bin/disk-hygiene.sh --apply-safe`. The goal is 60 GB free. Still under? `--apply-preserve`, then name the three biggest things left and say what each one is.
4. **Lists.** Finished lines leave: `bin/workboard-append.sh complete`, tick the charter, `bin/charter.sh close NAME` once every box is ticked, `bin/awaiting-operator.sh clear`. A line nobody will do goes on the owner's word only.
5. **Memory and swap.** Report. Above 6 GB of swap, name the biggest program. Stop nothing without a yes.

**After.** One small box, the same four numbers before and after, and under it only what needs the owner. After a release, offer a fresh conversation.

## Easy to get wrong

- Paid pictures, films and sounds cannot be rebuilt for free. Name them with their size, never delete them.
- A blocked job's result may exist only in its folder. Read it before the job is closed.
- Key and signature files (`*.sig`, wallets) are not all protected by name. If one shows up in a plan, leave the whole folder.
- What each disk step may touch, and its private settings: `disk.md` beside this file.
