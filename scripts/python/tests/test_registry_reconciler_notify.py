"""The reconciler's Chrono notice sender must submit a notice, or say it did not.

Every lost notice on 2026-10-30/31 was typed by `registry_reconciler.nudge_chrono`,
whose old sequence (`send-keys -l TEXT`, 0.3 s, `send-keys Enter`, receipt) returned
0 and wrote a receipt in states where the text never reached the input box:

  * a dialog open: the text is dropped and the Enter CONFIRMS the highlighted option;
  * an operator draft in the box: the notice is merged into it and both submit;
  * tmux copy-mode: tmux swallows the text.

`nudge_chrono` now sends through `type_notice`, the one implementation that the
outbox watcher shares (`bin/outbox-watcher.sh` reaches it via `--type-notice`).
These tests drive the real `nudge_chrono` and `deliver_notification_sweep` at a
private tmux server (own socket, never the `squad` session) whose pane runs the
fake input box from `test_outbox_notify_delivery.py`, plus canned-screen unit tests
of the probe. Each unsafe state first runs the LEGACY sequence as a positive
control, so a green result shows the harness can see the loss it claims is fixed.
"""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import unittest
from unittest import mock

import registry_reconciler as rr
from test_outbox_notify_delivery import PrivatePaneFixture, WATCHER

RECONCILER = Path(rr.__file__).resolve()
RULE = "─" * 60


def screen(*rows):
    return "\n".join(rows) + "\n"


class PaneInputStateUnitTests(unittest.TestCase):
    """`pane_input_state` on canned tmux output: no server, fully deterministic."""

    def probe(self, *, mode=0, x=2, y=0, capture="", head="", rc=0, fail_capture=False):
        def fake(argv, **kwargs):
            if argv[1] == "display-message":
                return subprocess.CompletedProcess(argv, rc, stdout=f"{mode} {x} {y}\n", stderr="")
            if argv[1] == "capture-pane":
                return subprocess.CompletedProcess(argv, 1 if fail_capture else 0, stdout=capture, stderr="")
            raise AssertionError(f"a read-only probe must not run {argv[1]}")

        with mock.patch.object(rr.subprocess, "run", side_effect=fake):
            return rr.pane_input_state("%1", head)

    IDLE = screen("❯ earlier turn", "", RULE, "❯ ", RULE, "  ⏵⏵ auto mode on (shift+tab to cycle)")

    def test_empty_box_with_the_cursor_on_its_first_line_is_ready(self):
        self.assertEqual(self.probe(x=2, y=3, capture=self.IDLE), "ready")

    def test_text_in_the_box_is_a_draft(self):
        capture = screen("", RULE, "❯ half written", RULE, "  footer")
        self.assertEqual(self.probe(x=16, y=2, capture=capture), "draft")

    def test_our_own_notice_in_the_box_is_told_apart_from_a_draft(self):
        capture = screen("", RULE, "❯ [vibesquad] complete: TASK-1; details", RULE, "  footer")
        self.assertEqual(self.probe(x=10, y=2, capture=capture, head="[vibesquad] complete: TASK-1"), "draft-ours")
        self.assertEqual(self.probe(x=10, y=2, capture=capture, head="[vibesquad] something else"), "draft")

    def test_multiline_draft_with_the_cursor_on_a_continuation_line_is_a_draft(self):
        capture = screen("", RULE, "❯ line one", "  line two", RULE, "  footer")
        self.assertEqual(self.probe(x=10, y=3, capture=capture), "draft")

    def test_cursor_away_from_the_box_is_not_ready(self):
        self.assertEqual(self.probe(x=4, y=0, capture=self.IDLE), "away")

    # -- screens copied from Claude Code 2.1.357, 2026-12-23 (task ids made up) ----------
    # After the sign comes a non-breaking space, the frame line can carry a sign or the
    # session's name, and every footer is in lower case.
    NBSP = "\u00a0"
    FOOTER = "  ⏵⏵ auto mode on (shift+tab to cycle)"

    def box(self, text="", *, top="─" * 150, above=(), footer=FOOTER):
        rows = [*above, top, f"❯{self.NBSP}{text}", "─" * len(top), footer]
        return dict(capture=screen(*rows), y=len(above) + 1)

    def test_real_idle_screens_are_ready(self):
        narrow = "─" * 60
        for name, kwargs in {
            "idle": self.box('Try "how do I log an error?"', above=("⏺ ok", "", "✻ Cooked for 2s · done 4:49 PM", "")),
            "empty": self.box(),
            "a sign in the frame line": self.box(top="─" * 146 + " ↯ ─"),
            "a session name in the frame line": self.box(top="─" * 119 + " vibesquad-task-status-check ─"),
            "working": self.box(
                above=("· Quantumizing… (7s · ↓ 92 tokens)", ""), footer=self.FOOTER + " · esc to interrupt"),
            "quieter view": self.box(above=("  Ran 1 shell command", "", "❯ /focus", f"  ⎿ {self.NBSP}Focus view enabled", "")),
            "narrow window": self.box(top=narrow, footer="  ⏵⏵ auto mode on"),
        }.items():
            with self.subTest(screen=name):
                self.assertEqual(self.probe(**kwargs), "ready")

    def test_real_half_typed_messages_are_drafts(self):
        self.assertEqual(self.probe(x=32, **self.box("half typed message about lunch")), "draft")
        two_lines = screen("─" * 80, f"❯{self.NBSP}line one", "  line two", "─" * 80, self.FOOTER)
        self.assertEqual(self.probe(x=10, y=2, capture=two_lines), "draft")
        # Shell mode swaps the sign: text sent now would run as a command.
        shell = screen("─" * 80, f"!{self.NBSP}", "─" * 80, "  ! for shell mode")
        self.assertEqual(self.probe(x=2, y=1, capture=shell), "draft")
        # Words about keys inside the owner's own text are not a dialog.
        self.assertEqual(self.probe(x=30, **self.box("which screens say esc to cancel")), "draft")

    def test_our_notice_is_recognised_in_the_box_of_a_narrow_window(self):
        capture = screen("─" * 38, f"❯{self.NBSP}[vibesquad] complete:", "  TASK-2026-12-23-0002-made-up;",
                         "  details: _state/chrono-queue.md.", "─" * 38, "  ⏵⏵ auto mode on")
        self.assertEqual(self.probe(x=34, y=3, capture=capture,
                                    head="[vibesquad] complete: TASK-2026-12-23-00"), "draft-ours")

    def test_real_open_questions_are_dialogs(self):
        for name, rows in {
            "a question": ("─" * 80, "  Ask · Colour", "", "  Which colour do you prefer, red or blue?", "  ❯ 1. Red",
                           "    2. Blue", "", "  ↑/↓ to navigate · enter to select · esc to cancel", "─" * 80),
            # Enter would press "Yes" here, and nothing in this footer starts with a capital.
            "a permission": ("─" * 80, " Do you want to create hello.txt?", " ❯ 1. Yes", "   3. No", "",
                             " tab to amend · ctrl+x r to report unwanted prompt · esc to cancel"),
            "a permission in a narrow window": ("─" * 30, " Do you want to proceed?", " ❯ 1. Yes", "",
                                                " tab to amend · ctrl+x r to", " report unwanted prompt · esc", " to cancel"),
            "trust this folder": (" Trust this folder?", " ❯ No, exit", "", " enter to confirm · esc to cancel"),
            "/status": ("  Session kind:      interactive", "", "  ←/→ to switch · esc to close"),
            "/config": ("    ↓ 22 more", "", "  ↓ to navigate · ↑ to switch tabs · esc to go back"),
            # 'v' in a notice would open the transcript in vi.
            "the full transcript": ("─" * 80, "  Showing detailed transcript · ctrl+o to toggle · ↑/↓ to scroll · v to open in vi"),
            # This box starts a NEW session with whatever is typed.
            "the agents list": ("─" * 80, "❯ describe a task for a new session", "─" * 80,
                                "  ⏵⏵ auto mode · enter to return · space to reply · ctrl+x to remove · ? for shortcuts"),
        }.items():
            with self.subTest(screen=name):
                self.assertEqual(self.probe(x=2, y=1, capture=screen(*rows)), "dialog")

    def test_a_line_that_is_mostly_text_is_not_a_frame(self):
        for line in ("───── a very long session name here ─", "── ↯", "- a list item", "─" * 7, ""):
            with self.subTest(line=line):
                self.assertFalse(rr._is_input_rule(line))
        for line in ("─" * 8, "─" * 40 + " ↯ ─", "─" * 40 + "   "):
            with self.subTest(line=line):
                self.assertTrue(rr._is_input_rule(line))

    def test_dialog_footer_marker_wins_even_when_the_cursor_looks_ready(self):
        capture = screen(RULE, "❯ ", RULE, "  Enter to confirm · Esc to cancel")
        self.assertEqual(self.probe(x=2, y=1, capture=capture), "dialog")

    def test_dialog_with_no_input_box_on_screen(self):
        capture = screen("   Select model", "   1. Default", "   Enter to set as default · Esc to cancel")
        self.assertEqual(self.probe(x=3, y=0, capture=capture), "dialog")

    def test_tmux_mode_is_reported_before_the_screen_is_even_read(self):
        self.assertEqual(self.probe(mode=1, capture=self.IDLE), "mode")

    def test_unrecognised_ui_and_probe_failures_are_unknown_not_ready(self):
        self.assertEqual(self.probe(capture=screen("$ ", "READY")), "unknown")
        self.assertEqual(self.probe(rc=1, capture=self.IDLE), "unknown")
        self.assertEqual(self.probe(capture=self.IDLE, fail_capture=True), "unknown")
        with mock.patch.object(rr.subprocess, "run", side_effect=subprocess.TimeoutExpired("tmux", 5)):
            self.assertEqual(rr.pane_input_state("%1"), "unknown")

    def test_type_notice_sends_nothing_when_the_pane_is_not_safe(self):
        sent = []

        def fake(argv, **kwargs):
            if argv[1] == "send-keys":
                sent.append(argv)
            if argv[1] == "display-message":
                return subprocess.CompletedProcess(argv, 0, stdout="0 4 0\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=self.IDLE, stderr="")

        with mock.patch.object(rr.subprocess, "run", side_effect=fake), mock.patch.object(rr.time, "sleep"):
            result = rr.type_notice("%1", "[vibesquad] x")
            self.assertEqual(result, rr.PaneSend(rr.SEND_DEFERRED, "", "away"))
            self.assertEqual(sent, [], "a deferred notice must not touch the keyboard at all")
            # A box whose cursor is always somewhere else is a screen this code does not
            # know. It must not hold notices for ever: after the wait it is typed as before.
            result = rr.type_notice("%1", "[vibesquad] x", timedelta(minutes=10))
        self.assertEqual(result, rr.PaneSend(rr.SEND_DELIVERED, rr.DELIVERY_UNVERIFIED, "unknown"))
        self.assertEqual(len(sent), 2)

    def test_type_notice_gives_an_unrecognised_screen_ten_minutes(self):
        """A full-screen program looks like this, and a notice typed there runs as its commands."""
        sent = []

        def fake(argv, **kwargs):
            if argv[1] == "send-keys":
                sent.append(argv)
            out = "0 0 0\n" if argv[1] == "display-message" else screen("half typed message", "~", "~")
            return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

        with mock.patch.object(rr.subprocess, "run", side_effect=fake), mock.patch.object(rr.time, "sleep"):
            result = rr.type_notice("%1", "[vibesquad] x", timedelta(minutes=9, seconds=59))
            self.assertEqual(result, rr.PaneSend(rr.SEND_DEFERRED, "", "unknown"))
            self.assertEqual(sent, [])
            result = rr.type_notice("%1", "[vibesquad] x", timedelta(minutes=10))
        self.assertEqual(result, rr.PaneSend(rr.SEND_DELIVERED, rr.DELIVERY_UNVERIFIED, "unknown"))
        self.assertEqual(len(sent), 2)

    def test_a_notice_that_left_the_box_but_is_not_on_screen_is_not_typed_again(self):
        """Without this a tall or scrolled screen would get the same notice on every sweep."""
        def fake(argv, **kwargs):
            if argv[1] == "display-message":
                return subprocess.CompletedProcess(argv, 0, stdout="0 2 3\n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=self.IDLE, stderr="")

        with mock.patch.object(rr.subprocess, "run", side_effect=fake), mock.patch.object(rr.time, "sleep"):
            self.assertEqual(rr.type_notice("%1", "[vibesquad] x"),
                             rr.PaneSend(rr.SEND_DELIVERED, rr.DELIVERY_UNVERIFIED, "ready"))

    def test_other_text_in_the_box_counts_as_sent_only_when_it_is_the_returned_draft(self):
        """Claude Code can show a long notice as `[Pasted text #1]` and swallow its Enter.

        The box then holds text without our words in it, but the notice was never sent.
        """
        notice = "[vibesquad] BOARD DIGEST: complete=2, blocked=1; blocked: TASK-made-up; details: _state/chrono-queue.md."
        pasted, draft, stashed = "[Pasted text #1]", "half typed draft", "  draft stashed"
        owed = rr.PaneSend(rr.SEND_UNVERIFIED, "", "ready")
        for name, above, before, after, sign, expected in (
            ("pasted text", "", "", pasted, "", owed),
            ("pasted text under an older digest that starts the same", f"❯ {notice}", "", pasted, "", owed),
            ("pasted text while the draft is still stashed", "", draft, pasted, stashed, owed),
            ("the draft came back", "", draft, draft, "",
             rr.PaneSend(rr.SEND_DELIVERED, rr.DELIVERY_UNVERIFIED, "ready")),
        ):
            box, sent = {"text": before, "sign": ""}, []

            def fake(argv, **kwargs):
                out = ""
                if argv[1] == "display-message":
                    out = f"0 {2 + len(box['text'])} 4\n"
                elif argv[1] == "capture-pane":
                    out = screen(above, "", box["sign"], RULE, f"❯ {box['text']}", RULE, "  ⏵⏵ auto mode on")
                elif argv[1] == "send-keys":
                    sent.append(argv[-1])
                    if argv[-1] == rr.STASH_KEY:
                        box.update(text="", sign=stashed)
                    elif argv[-1] == "Enter":
                        box.update(text=after, sign=sign)
                return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

            with self.subTest(screen=name), mock.patch.object(rr.subprocess, "run", side_effect=fake), \
                    mock.patch.object(rr.time, "sleep"):
                self.assertEqual(rr.type_notice("%1", notice, timedelta(minutes=10)), expected)
                self.assertEqual(sent, ([rr.STASH_KEY] if before else []) + [notice, "Enter"])


class ReconcilerSenderTests(PrivatePaneFixture):
    """`nudge_chrono` against a private tmux server running the fake Claude input box."""

    SESSION = "notify-reconciler"

    def setUp(self):
        super().setUp()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        state = self.root / "_state"
        for name, value in {
            "VAULT_ROOT": self.root, "STATE_DIR": state,
            "REGISTRY_PATH": state / "active-tasks.json",
            "CHRONO_QUEUE_PATH": state / "chrono-queue.md",
            "CHRONO_NOTIFY_LOCKDIR": state / "chrono-notify.lockdir",
            "CHRONO_NOTIFY_RECEIPTS_DIR": state / "chrono-notify-receipts",
            "TMUX_BIN": str(self.tmux), "SQUAD_SESSION": self.SESSION,
            "CHRONO_TMUX_TARGET": f"{self.SESSION}:chrono",
        }.items():
            self.stack.enter_context(mock.patch.object(rr, name, value))
        self.stack.enter_context(mock.patch.dict(os.environ, {
            rr.TEST_ISOLATION_ENV: "0", "CHRONO_NOTIFY_VERIFY_SETTLE_SECONDS": "0.2",
            # The in-process sender must find the private server, not the default socket.
            "TMUX_TMPDIR": str(self.root),
        }))
        os.environ.pop("TMUX", None)  # restored by the patch.dict above
        os.environ.pop("TMUX_PANE", None)
        self.stack.enter_context(mock.patch.object(rr, "registered_in_canonical_registry", return_value=True))
        self.stack.enter_context(mock.patch.object(rr, "chrono_pane_resolve_coordinator_id", side_effect=lambda: self.pane))
        self.nudge_stderr = self.stack.enter_context(mock.patch.object(rr.sys, "stderr", new_callable=_Capture))

    def nudge(self, key, message):
        return rr.nudge_chrono(message, key)

    def receipt_json(self, key):
        return json.loads(rr.notification_receipt_path(key).read_text())

    # -- the working states -----------------------------------------------------
    def test_idle_pane_gets_one_submitted_notice_and_a_receipt_that_proves_it(self):
        self.assertTrue(self.nudge("idle-event", "NOTICE-IDLE"))
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-IDLE"])
        receipt = self.receipt_json("idle-event")
        self.assertEqual(receipt["delivery"], "submitted-verified")
        self.assertEqual(receipt["pane_state"], "ready")
        self.assertEqual(receipt["target"], self.pane)
        self.assertEqual(receipt["message_sha256"], hashlib.sha256(b"[vibesquad] NOTICE-IDLE").hexdigest())
        # A replay of the same event is a no-op: one notice per event.
        self.assertTrue(self.nudge("idle-event", "NOTICE-IDLE"))
        self.assertEqual(len(self.submits()), 1)

    def test_busy_turn_still_delivers_because_the_input_queues(self):
        self.mode("busy")
        self.assertTrue(self.nudge("busy-event", "NOTICE-BUSY"))
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-BUSY"])
        self.assertEqual(self.receipt_json("busy-event")["delivery"], "submitted-verified")

    # -- dialog open --------------------------------------------------------------
    def test_open_dialog_is_never_typed_into_and_delivery_follows_when_it_closes(self):
        self.mode("dialog")
        # Positive control: the legacy sequence is accepted by tmux (rc 0, 0), loses
        # the notice, and its Enter CONFIRMS the dialog's highlighted choice.
        self.assertEqual(self.legacy_send("[vibesquad] CONTROL-LEGACY"), (0, 0))
        self.assertEqual(len(self.events("DIALOG-CONFIRM")), 1, "control must reproduce confirm-by-accident")
        baseline = len(self.events())

        self.assertFalse(self.nudge("dialog-event", "NOTICE-DIALOG"))
        self.assertEqual(len(self.events()), baseline, "nothing may be typed into the dialog")
        self.assertFalse(rr.notification_receipt_path("dialog-event").exists(), "no receipt for an undelivered notice")
        self.assertIn("pane_state=dialog", self.nudge_stderr.text)

        self.mode("idle")
        self.assertTrue(self.nudge("dialog-event", "NOTICE-DIALOG"))
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-DIALOG"])
        self.assertEqual(self.receipt_json("dialog-event")["delivery"], "submitted-verified")

    # -- operator draft -------------------------------------------------------------
    def test_operator_draft_is_not_merged_or_submitted(self):
        self.tm("send-keys", "-l", "-t", self.pane, "half typed draft: ")
        time.sleep(0.3)
        self.assertFalse(self.nudge("draft-event", "NOTICE-DRAFT"))
        self.assertEqual(self.submits(), [], "the operator's draft must not be submitted")
        self.assertIn("half typed draft: ", self.screen())
        self.assertNotIn("NOTICE-DRAFT", self.screen())
        self.assertFalse(rr.notification_receipt_path("draft-event").exists())
        # Positive control: legacy merges the notice into the draft and submits both.
        self.legacy_send("[vibesquad] CONTROL-LEGACY")
        self.assertEqual(self.submits(), ["half typed draft: [vibesquad] CONTROL-LEGACY"])

    def test_multiline_draft_is_also_protected(self):
        self.tm("send-keys", "-l", "-t", self.pane, "line one")
        self.tm("send-keys", "-t", self.pane, "C-j")
        self.tm("send-keys", "-l", "-t", self.pane, "line two")
        time.sleep(0.3)
        self.assertFalse(self.nudge("multi-event", "NOTICE-MULTI"))
        self.assertEqual(self.submits(), [])

    # -- a half-typed message that stays there -----------------------------------------------
    DRAFT = "half typed draft"

    def leave_a_draft(self):
        self.tm("send-keys", "-l", "-t", self.pane, self.DRAFT)
        time.sleep(0.3)

    def nudge_after(self, key, message, waited):
        return rr.nudge_chrono(message, key, waited=waited)

    def test_a_draft_is_left_alone_for_ten_minutes(self):
        self.leave_a_draft()
        self.assertFalse(self.nudge_after("young", "NOTICE-YOUNG", timedelta(minutes=9, seconds=59)))
        self.assertEqual(self.events("STASH-KEY"), [])
        self.assertIn(self.DRAFT, self.screen())

    def test_after_ten_minutes_the_draft_is_set_aside_and_comes_back(self):
        for mode in ("idle", "keeps-stash"):  # comes back by itself on submit, or only by the key
            with self.subTest(mode=mode):
                self.mode(mode)
                self.leave_a_draft()
                self.assertTrue(self.nudge_after(f"old-{mode}", f"NOTICE-{mode}", timedelta(minutes=10)))
                self.assertEqual(self.submits()[-1], f"[vibesquad] NOTICE-{mode}", "only the notice was sent")
                self.assertEqual(self.receipt_json(f"old-{mode}")["delivery"], "submitted-verified")
                time.sleep(0.2)
                self.assertIn(f"❯ {self.DRAFT}", self.screen())
                self.assertNotIn("draft stashed", self.screen())
                self.assertEqual(rr.pane_input_state(self.pane), "draft")
                self.tm("send-keys", "-t", self.pane, "Enter")  # empty the box for the next round
                time.sleep(0.2)

    def test_a_draft_is_not_set_aside_over_another_stashed_one(self):
        """Claude Code has one slot: the key would throw the first draft away."""
        self.tm("send-keys", "-l", "-t", self.pane, "first draft")
        self.tm("send-keys", "-t", self.pane, "C-s")
        self.leave_a_draft()
        before = len(self.events("STASH-KEY"))
        self.assertFalse(self.nudge_after("two-drafts", "NOTICE-TWO", timedelta(hours=8)))
        self.assertEqual(len(self.events("STASH-KEY")), before)
        self.assertIn(self.DRAFT, self.screen())

    def test_a_draft_is_not_set_aside_while_somebody_is_typing(self):
        self.leave_a_draft()
        real = rr._tmux
        for age, sent in ((5, False), (61, True)):
            def tmux(*args):
                if args[0] == "list-clients":
                    return subprocess.CompletedProcess(args, 0, stdout=f"{int(time.time()) - 3600}\n{int(time.time()) - age}\n")
                return real(*args)
            with self.subTest(last_key_seconds_ago=age), mock.patch.object(rr, "_tmux", side_effect=tmux):
                self.assertEqual(self.nudge_after("typing", "NOTICE-TYPING", timedelta(hours=1)), sent)

    def test_a_draft_that_holds_back_a_question_is_not_set_aside(self):
        """An empty box would hand the keyboard to the question, and our Enter would answer it."""
        self.mode("question-waits")
        self.leave_a_draft()
        self.assertEqual(rr.pane_input_state(self.pane), "draft")
        self.assertFalse(self.nudge_after("question", "NOTICE-QUESTION", timedelta(hours=8)))
        self.assertEqual(self.events(), [])

    def test_a_dialog_is_never_set_aside_however_long_it_waits(self):
        self.mode("dialog")
        self.assertFalse(self.nudge_after("long-dialog", "NOTICE-DIALOG", timedelta(hours=8)))
        self.assertEqual(self.events(), [])

    def test_the_sweep_knows_how_long_a_notice_was_refused(self):
        now = datetime.now(timezone.utc)
        for size, minutes, sent in ((1, 9, False), (1, 11, True), (4, 9, False), (4, 11, True)):
            with self.subTest(size=size, minutes=minutes):
                deliveries, registry = [], {}
                for index in range(size):
                    task = f"TASK-refused-{size}-{minutes}-{index}"
                    key = f"{task}|blocked|1"
                    deliveries.append(("blocked", f"coding/{task}", "detail", "detail", key, True))
                    registry[task] = {rr.NOTIFICATION_PENDING_EVENTS_FIELD: {key: {
                        "created_at": (now - timedelta(hours=1)).isoformat(), "outcome": "failed",
                        # Written once, at the first refusal, so it says how long the wait is.
                        "last_failed_at": (now - timedelta(minutes=minutes)).isoformat(),
                    }}}
                if self.DRAFT not in self.screen():
                    self.leave_a_draft()
                self.assertEqual(list(rr.deliver_notification_sweep(deliveries, registry, now)), [sent] * size)
                self.assertIn(self.DRAFT, self.screen())

    # -- tmux copy-mode ----------------------------------------------------------------
    def test_copy_mode_is_not_typed_into_and_delivery_follows_when_it_ends(self):
        self.tm("copy-mode", "-t", self.pane)
        self.assertFalse(self.nudge("mode-event", "NOTICE-MODE"))
        self.assertIn("pane_state=mode", self.nudge_stderr.text)
        self.assertFalse(rr.notification_receipt_path("mode-event").exists())
        self.tm("send-keys", "-t", self.pane, "-X", "cancel")
        time.sleep(0.2)
        self.assertTrue(self.nudge("mode-event", "NOTICE-MODE"))
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-MODE"])

    def test_legacy_sequence_loses_the_notice_in_copy_mode(self):
        """Positive control for the copy-mode test above."""
        self.tm("copy-mode", "-t", self.pane)
        self.legacy_send("[vibesquad] CONTROL-LEGACY")
        self.assertFalse([text for text in self.submits() if "CONTROL-LEGACY" in text])
        self.assertNotIn("CONTROL-LEGACY", self.screen())

    # -- swallowed Enter -----------------------------------------------------------------
    def test_swallowed_enter_is_resubmitted_and_only_then_receipted(self):
        self.mode("flaky")
        self.assertTrue(self.nudge("flaky-event", "NOTICE-FLAKY"))
        submitted = self.submits()
        self.assertEqual(len(submitted), 1, submitted)
        self.assertEqual(submitted[0].strip(), "[vibesquad] NOTICE-FLAKY")
        self.assertEqual(self.receipt_json("flaky-event")["delivery"], "submitted-verified")

    def test_unverifiable_submission_writes_no_receipt(self):
        self.mode("stuck")  # the box takes text but never submits
        self.assertFalse(self.nudge("stuck-event", "NOTICE-STUCK"))
        self.assertIn("unverified", self.nudge_stderr.text)
        self.assertFalse(rr.notification_receipt_path("stuck-event").exists(),
                         "a receipt must record only what was proven")
        self.assertEqual(self.submits(), [])

    # -- an open editor ---------------------------------------------------------------------
    @unittest.skipUnless(shutil.which("vi"), "vi is not installed")
    def test_nothing_is_typed_into_an_open_editor_however_long_it_is_open(self):
        """Ctrl+G in Claude Code opens the message in vi; a notice would land in the text."""
        self.leave_a_draft()
        self.tm("send-keys", "-t", self.pane, "C-g")
        self.wait_for_screen("~")
        # Claude Code keeps vi in its own process group, so tmux does not name vi here.
        named = self.tm("display-message", "-p", "-t", self.pane, "#{pane_current_command}").stdout.strip()
        self.assertNotIn(named, rr.EDITORS)
        self.assert_the_editor_is_left_alone("inside-claude")
        # Closed again: the half-typed message is back, and the notice goes its normal way.
        self.tm("send-keys", "-l", "-t", self.pane, ":q!")
        self.tm("send-keys", "-t", self.pane, "Enter")
        self.wait_for_screen(f"❯ {self.DRAFT}")
        self.assertTrue(self.nudge_after("inside-claude", "NOTICE-EDITOR", timedelta(hours=8)))
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-EDITOR"])
        self.assertIn(self.DRAFT, self.screen())

    @unittest.skipUnless(shutil.which("vi"), "vi is not installed")
    def test_an_editor_that_owns_the_window_is_left_alone_too(self):
        self.tm("kill-server", check=False)
        self.start_pane(f"vi -u NONE -n {self.root / 'note.txt'}", wait_for="~")
        self.assert_the_editor_is_left_alone("own-window")
        # Positive control: the legacy sequence is accepted by tmux and changes the text.
        self.legacy_send("[vibesquad] CONTROL-LEGACY")
        self.assertIn("CONTROL-LEGACY", self.screen())

    def assert_the_editor_is_left_alone(self, key):
        self.assertEqual(rr.pane_input_state(self.pane), "editor")
        before = self.screen()
        for waited in (timedelta(0), timedelta(minutes=10), timedelta(hours=8)):
            self.assertFalse(self.nudge_after(key, "NOTICE-EDITOR", waited))
        self.assertEqual(self.screen(), before)
        self.assertIn("pane_state=editor", self.nudge_stderr.text)
        self.assertFalse(rr.notification_receipt_path(key).exists())

    def wait_for_screen(self, text):
        deadline = time.monotonic() + 8
        while text not in self.screen():
            self.assertLess(time.monotonic(), deadline, self.screen())
            time.sleep(0.05)

    # -- a screen nobody recognises ------------------------------------------------------------
    def test_an_unrecognised_screen_gets_the_notice_after_ten_minutes_labelled_unverified(self):
        self.tm("kill-server", check=False)
        self.start_pane("stty -echo; printf 'READY\\n'; exec /bin/cat", wait_for="READY")
        self.assertFalse(self.nudge_after("cat-event", "NOTICE-CAT", timedelta(minutes=9, seconds=59)))
        self.assertNotIn("NOTICE-CAT", self.screen())
        self.assertTrue(self.nudge_after("cat-event", "NOTICE-CAT", timedelta(minutes=10)))
        deadline = time.monotonic() + 3
        while "NOTICE-CAT" not in self.screen():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        receipt = self.receipt_json("cat-event")
        self.assertEqual(receipt["delivery"], "sent-unverified")
        self.assertEqual(receipt["pane_state"], "unknown")

    # -- dedupe across the two senders -----------------------------------------------------------
    def test_a_notice_the_shell_sender_delivered_is_not_sent_again_by_the_reconciler(self):
        result = self.shell_notify("shared-event", "NOTICE-SHARED")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.submits()), 1)
        self.assertTrue(self.nudge("shared-event", "NOTICE-SHARED"))
        self.assertEqual(len(self.submits()), 1, "the shell receipt must satisfy the Python sender")

    def test_a_notice_the_reconciler_delivered_is_not_sent_again_by_the_shell_sender(self):
        self.assertTrue(self.nudge("shared-event", "NOTICE-SHARED"))
        result = self.shell_notify("shared-event", "NOTICE-SHARED")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.submits()), 1, "the Python receipt must satisfy the shell sender")

    def test_both_senders_refuse_the_same_unsafe_state(self):
        self.mode("dialog")
        self.assertFalse(self.nudge("both-event", "NOTICE-BOTH"))
        self.assertEqual(self.shell_notify("both-event", "NOTICE-BOTH").returncode, 3)
        self.assertEqual([e for e in self.events() if e["ev"] != "SUBMIT"], [])

    def shell_notify(self, key, message):
        return subprocess.run(
            ["/bin/bash", str(WATCHER), "--notify-once", key, message],
            env={**self.env, "CHRONO_NOTIFY_READY_WAIT_SECONDS": "0"},
            capture_output=True, text=True, timeout=40,
        )

    # -- the sweep: bursts, digests, retry ------------------------------------------------------------
    def events_for(self, count, prefix="TASK-sweep"):
        return [("AUTO-CLOSED", f"coding/{prefix}-{i}", "detail", "detail", None, False) for i in range(count)]

    def sweep(self, deliveries):
        return rr.deliver_notification_sweep(deliveries, {}, datetime.now(timezone.utc))

    def test_sweep_during_a_dialog_defers_everything_then_delivers_once_it_closes(self):
        deliveries = self.events_for(1)
        self.mode("dialog")
        baseline = len(self.events())
        self.assertEqual(self.sweep(deliveries), [False])
        self.assertEqual(len(self.events()), baseline)
        receipts = self.root / "_state/chrono-notify-receipts"
        self.assertEqual(list(receipts.glob("*.sent")), [], "nothing proven, nothing receipted")
        self.assertIn("TASK-sweep-0", rr.CHRONO_QUEUE_PATH.read_text(), "the durable queue row survives the deferral")

        self.mode("idle")
        self.assertEqual(self.sweep(deliveries), [True])
        self.assertEqual(self.submits(), ["[vibesquad] auto-closed: TASK-sweep-0; details: _state/chrono-queue.md."])
        self.assertEqual(self.sweep(deliveries), [True])
        self.assertEqual(len(self.submits()), 1, "a receipted event is never typed twice")

    def test_a_deferred_digest_commits_no_member_receipt_and_delivers_once_after(self):
        deliveries = self.events_for(5)  # more than three fresh events become one digest
        self.tm("send-keys", "-l", "-t", self.pane, "operator is typing")
        time.sleep(0.3)
        self.assertEqual(self.sweep(deliveries), [False] * 5)
        receipts = self.root / "_state/chrono-notify-receipts"
        self.assertEqual(list(receipts.glob("*.sent")), [])
        self.assertEqual(self.submits(), [], "the draft must not be submitted with a digest")

        # The operator sends their message; the box is empty again.
        self.tm("send-keys", "-t", self.pane, "Enter")
        time.sleep(0.3)
        baseline = len(self.submits())
        self.assertEqual(self.sweep(deliveries), [True] * 5)
        digests = [text for text in self.submits()[baseline:] if "BOARD DIGEST" in text]
        self.assertEqual(len(digests), 1)
        members = list(receipts.glob("*.sent"))
        self.assertEqual(len(members), 6, "one receipt per member plus the digest's own")
        for path in members:
            payload = json.loads(path.read_text())
            self.assertEqual(payload["delivery"], "submitted-verified")
        self.assertEqual(self.sweep(deliveries), [True] * 5)
        self.assertEqual(len([t for t in self.submits() if "BOARD DIGEST" in t]), 1)

    def test_event_keys_wording_and_receipt_names_are_unchanged(self):
        key = rr.notification_event_key("coding/TASK-keys", "AUTO-CLOSED")
        self.assertEqual(key, f"{len('coding/TASK-keys')}:coding/TASK-keys|{len('AUTO-CLOSED')}:AUTO-CLOSED")
        self.assertTrue(rr.deliver_event("AUTO-CLOSED", "coding/TASK-keys", "detail"))
        self.assertTrue(rr.notification_receipt_path(key).is_file())
        self.assertEqual(self.submits(), ["[vibesquad] auto-closed: TASK-keys; details: _state/chrono-queue.md."])

    # -- the CLI the shell sender uses -----------------------------------------------------------------------
    def run_cli(self, *argv):
        return subprocess.run(["python3", str(RECONCILER), *argv], env=self.env,
                              capture_output=True, text=True, timeout=40)

    def test_type_notice_cli_reports_exit_code_and_what_was_proven(self):
        ok = self.run_cli("--type-notice", self.pane, "[vibesquad] CLI-OK")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("delivery=submitted-verified", ok.stdout)
        self.assertIn("pane_state=ready", ok.stdout)
        self.mode("dialog")
        baseline = len(self.events())
        deferred = self.run_cli("--type-notice", self.pane, "[vibesquad] CLI-DEFER")
        self.assertEqual(deferred.returncode, 3)
        self.assertIn("pane_state=dialog", deferred.stdout)
        self.assertEqual(len(self.events()), baseline)
        self.mode("idle")
        self.mode("stuck")
        stuck = self.run_cli("--type-notice", self.pane, "[vibesquad] CLI-STUCK")
        self.assertEqual(stuck.returncode, 4)
        self.assertEqual(self.run_cli("--type-notice", "squad:chrono", "x").returncode, 1,
                         "only a concrete pane id is accepted, never a session:window target")

    # -- hermetic safety -----------------------------------------------------------------------------------------
    def test_the_shell_sender_can_say_how_long_it_waited(self):
        self.leave_a_draft()
        for waited, code in (("599", 3), ("600", 0)):
            self.env["CHRONO_NOTICE_WAITED_SECONDS"] = waited
            result = self.run_cli("--type-notice", self.pane, "[vibesquad] NOTICE-SHELL")
            self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-SHELL"])
        self.assertIn(self.DRAFT, self.screen())

    def test_harness_never_addresses_the_real_squad_session(self):
        self.assertNotEqual(self.SESSION, "squad")
        self.assertIn("-L nd", self.tmux.read_text())
        self.assertEqual(rr.TMUX_BIN, str(self.tmux))


class _Capture:
    """A write-only stderr stand-in so tests can assert on the diagnostic lines."""

    def __init__(self):
        self.text = ""

    def write(self, data):
        self.text += data
        return len(data)

    def flush(self):
        pass


class OneHomeTests(unittest.TestCase):
    """The pane-touching send logic has exactly one implementation."""

    ROOT = RECONCILER.parents[2]

    def test_only_type_notice_types_into_the_pane(self):
        source = RECONCILER.read_text()
        literal = re.findall(r'"send-keys",\s*"-l"', source)
        self.assertEqual(len(literal), 1, "exactly one `send-keys -l` in the reconciler: type_notice")
        body = source[source.index("def type_notice("):source.index("def nudge_chrono(")]
        self.assertIn('"send-keys", "-l"', body)
        for sender in ("bin/outbox-watcher.sh", "bin/squad-monitor.sh", "bin/squad-stop.sh"):
            with self.subTest(sender=sender):
                shell = (self.ROOT / sender).read_text()
                self.assertNotRegex(shell, r"send-keys\s+-l", "a shell sender must not carry its own copy")
                self.assertNotIn("chrono_pane_input_state", shell)
                self.assertIn("--type-notice", shell)

    def test_nudge_chrono_delegates_and_has_no_inline_tmux_typing(self):
        source = RECONCILER.read_text()
        body = source[source.index("def nudge_chrono("):source.index("# F12: every other reconciler sink")]
        self.assertIn("type_notice(", body)
        self.assertNotIn('"send-keys"', body)
        self.assertNotIn('"Enter"', body)

    def test_test_isolation_still_stops_before_any_tmux_call(self):
        with mock.patch.dict(os.environ, {rr.TEST_ISOLATION_ENV: "1"}), \
                mock.patch.object(rr.subprocess, "run") as run:
            self.assertFalse(rr.nudge_chrono("x", "isolated"))
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
