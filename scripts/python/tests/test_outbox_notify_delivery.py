"""Chrono notice delivery: the send path must submit a notice, or say it did not.

Measured 2026-10-31 against a real Claude Code CLI (2.1.316) on a private tmux
server: the old sequence (`send-keys -l TEXT`, 0.3 s, `send-keys Enter`) returned
0 from both calls and wrote a receipt in every state below, yet

  * with a dialog open (the /model picker) the text was dropped and the Enter
    CONFIRMED the highlighted choice;
  * with tmux copy-mode active the text was swallowed by tmux;
  * over an operator's half-written draft the notice was merged into the draft
    and both were submitted together.

These tests drive the real `bin/outbox-watcher.sh --notify-once` path at a
private tmux server (own socket, own session name; NEVER the `squad` session)
whose pane runs a small input box that reproduces those behaviours, including
the cursor placement measured on the real CLI. Each failing state first runs
the LEGACY sequence as a positive control, so a green result shows the harness
can see the loss it claims to have fixed.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import time
import unittest


ROOT = Path(__file__).resolve().parents[3]
WATCHER = Path(os.environ.get("NOTIFY_TEST_WATCHER") or ROOT / "bin/outbox-watcher.sh")
HELPER_SOURCE = ROOT / "shared/chrono-pane.sh"

TUI = textwrap.dedent(
    '''
    import json, os, select, subprocess, sys, termios, tty

    ctl, log = sys.argv[1], sys.argv[2]


    def emit(ev, **kw):
        with open(log, "a") as handle:
            handle.write(json.dumps({"ev": ev, **kw}) + "\\n")


    def mode_now():
        try:
            return open(ctl).read().strip() or "idle"
        except OSError:
            return "idle"


    fd = sys.stdin.fileno()
    cooked = termios.tcgetattr(fd)
    tty.setraw(fd)
    buf, history, swallowed, last_mode, stash = "", [], False, "idle", ""


    def draw():
        mode = mode_now()
        out = ["\\x1b[2J\\x1b[H"]
        if mode == "dialog":
            rows = ["   Select model", "   1. Default", "   2. Opus", "   \\u276f 5. Haiku",
                    "   Enter to set as default \\u00b7 Esc to cancel"]
            for i, row in enumerate(rows):
                out.append("\\x1b[%d;1H%s" % (i + 1, row))
            out.append("\\x1b[1;4H")
        else:
            for i, text in enumerate(history[-6:]):
                out.append("\\x1b[%d;1H\\u276f %s" % (i + 1, text))
            lines = buf.split("\\n")
            if mode == "question-waits":
                out.append("\\x1b[7;3HSend or clear your message to answer \\u00b7 ctrl+s to stash")
            if stash:
                out.append("\\x1b[7;40Hdraft stashed")
            out.append("\\x1b[8;1H" + "\\u2500" * 60)
            first = lines[0] if (lines[0] or len(lines) > 1) else 'Try "fix typecheck errors"'
            out.append("\\x1b[9;1H\\u276f " + first)
            for i, extra in enumerate(lines[1:]):
                out.append("\\x1b[%d;1H  %s" % (10 + i, extra))
            rule_row = 9 + len(lines)
            out.append("\\x1b[%d;1H%s" % (rule_row, "\\u2500" * 60))
            footer = "  \\u23f5\\u23f5 auto mode on (shift+tab to cycle)"
            if mode == "busy":
                footer += " \\u00b7 esc to interrupt"
            out.append("\\x1b[%d;1H%s" % (rule_row + 1, footer))
            out.append("\\x1b[%d;%dH" % (9 + len(lines) - 1, 3 + len(lines[-1])))
        sys.stdout.write("".join(out))
        sys.stdout.flush()


    def handle(ch):
        global buf, swallowed, stash
        mode = mode_now()
        if mode == "dialog":
            emit("DIALOG-CONFIRM" if ch == "\\r" else "DIALOG-KEY", key=ch)
            return
        if ch == "\\r":
            if mode == "stuck":
                return
            if mode == "flaky" and not swallowed:
                swallowed = True
                buf += "\\n"
                return
            emit("SUBMIT", text=buf)
            history.append(buf.split("\\n")[0])
            # Measured on 2.1.357: a stashed draft comes back by itself on submit.
            buf, stash = ("", stash) if mode == "keeps-stash" else (stash, "")
        elif ch == "\\x13":  # Ctrl+S: one slot, a second draft overwrites the first
            emit("STASH-KEY")
            if buf:
                buf, stash = "", buf
            else:
                buf, stash = stash, ""
        elif ch == "\\x07":  # Ctrl+G: vi opens on the message, in this same process group
            with open(ctl + ".message", "w") as handle:
                handle.write(buf)
            termios.tcsetattr(fd, termios.TCSADRAIN, cooked)
            subprocess.call(["vi", "-u", "NONE", "-n", ctl + ".message"])
            buf = open(ctl + ".message").read().rstrip("\\n")
            tty.setraw(fd)
        elif ch == "\\n":
            buf += "\\n"
        elif ch >= " " and ch != "\\x7f":
            buf += ch


    draw()
    while True:
        ready, _, _ = select.select([fd], [], [], 0.05)
        mode = mode_now()
        if mode != last_mode:
            if mode == "flaky":
                swallowed = False
            last_mode = mode
            draw()
        if ready:
            for ch in os.read(fd, 4096).decode("utf-8", "ignore"):
                handle(ch)
            draw()
    '''
)


class PrivatePaneFixture(unittest.TestCase):
    """A private tmux server (own `-L` socket, never `squad`) running the fake input box.

    Carries no tests of its own; `test_registry_reconciler_notify.py` reuses it so
    the shell sender and the reconciler sender are exercised against ONE model of
    the measured Claude Code behaviours.
    """

    SESSION = "notify-delivery"

    def setUp(self):
        if shutil.which("tmux") is None:
            self.skipTest("tmux executable unavailable")
        self.root = Path(tempfile.mkdtemp(prefix="notify-delivery-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "shared").mkdir()
        (self.root / "_state").mkdir()
        self.log = self.root / "tui.log"
        self.ctl = self.root / "ctl"
        self.ctl.write_text("idle")
        (self.root / "tui.py").write_text(TUI)
        socket = f"nd{os.getpid()}-{int(time.time() * 1000) % 100000}"
        self.tmux = self.root / "tmux"
        # `-L` selects a private server: this wrapper can never address `squad`.
        self.tmux.write_text(f'#!/bin/bash\nexec tmux -L {socket} -f /dev/null "$@"\n')
        self.tmux.chmod(0o755)
        self.env = {**os.environ, "VAULT_ROOT": str(self.root), "SQUAD_SESSION": self.SESSION,
                    "TMUX_BIN": str(self.tmux), "TMUX_TMPDIR": str(self.root),
                    "CHRONO_NOTIFY_READY_WAIT_SECONDS": "0",
                    "CHRONO_NOTIFY_READY_POLL_SECONDS": "0.2",
                    "CHRONO_NOTIFY_VERIFY_SETTLE_SECONDS": "0.2"}
        self.env.pop("TMUX", None)
        self.env.pop("TMUX_PANE", None)
        self.start_pane(f"python3 -u {self.root / 'tui.py'} {self.ctl} {self.log}", wait_for="❯")
        self.addCleanup(lambda: self.tm("kill-server", check=False))

    # -- helpers ---------------------------------------------------------
    def tm(self, *args, check=True):
        return subprocess.run([str(self.tmux), *args], env=self.env, capture_output=True,
                              text=True, timeout=15, check=check)

    def start_pane(self, command, wait_for):
        started = self.tm("new-session", "-d", "-s", self.SESSION, "-n", "chrono",
                          "-x", "120", "-y", "30", command, check=False)
        if started.returncode:
            self.skipTest(f"isolated tmux unavailable: {started.stderr.strip()}")
        self.pane = self.tm("display-message", "-p", "-t", f"{self.SESSION}:chrono.0",
                            "#{pane_id}").stdout.strip()
        self.assertRegex(self.pane, r"^%[0-9]+$")
        # The recipient is resolved by the shared helper in production; here the
        # fixture pins it to the private pane so only the SEND path is on trial.
        (self.root / "shared/chrono-pane.sh").write_text(
            'chrono_pane_resolve_coordinator_id() { printf "%s" "' + self.pane + '"; }\n'
            'chrono_pane_observed_command() { echo fixture; }\n')
        deadline = time.monotonic() + 8
        while wait_for not in self.screen():
            self.assertLess(time.monotonic(), deadline, "pane never drew its UI")
            time.sleep(0.05)

    def screen(self):
        return self.tm("capture-pane", "-p", "-J", "-t", self.pane).stdout

    def events(self, kind=None):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines() if line]
        return [row for row in rows if kind is None or row["ev"] == kind]

    def submits(self):
        return [row["text"] for row in self.events("SUBMIT")]

    def mode(self, name):
        self.ctl.write_text(name)
        time.sleep(0.25)

    def receipt(self, key):
        import hashlib
        return self.root / "_state/chrono-notify-receipts" / (hashlib.sha256(key.encode()).hexdigest() + ".sent")

    def notify_cmd(self, key, message):
        return ["/bin/bash", str(WATCHER), "--notify-once", key, message]

    def notify(self, key, message, **env):
        return subprocess.run(self.notify_cmd(key, message), env={**self.env, **env},
                              capture_output=True, text=True, timeout=40)

    def legacy_send(self, message):
        """The pre-fix sequence, verbatim: text, 0.3 s, separate Enter."""
        first = self.tm("send-keys", "-l", "-t", self.pane, message, check=False)
        time.sleep(0.3)
        second = self.tm("send-keys", "-t", self.pane, "Enter", check=False)
        time.sleep(0.4)
        return first.returncode, second.returncode


class NotifyDeliveryTests(PrivatePaneFixture):
    # -- the working state -------------------------------------------------
    def test_idle_pane_gets_one_submitted_notice_and_a_receipt_that_proves_it(self):
        result = self.notify("idle-event", "NOTICE-IDLE")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-IDLE"])
        text = self.receipt("idle-event").read_text()
        self.assertIn("\ntarget=" + self.pane + "\n", text)
        self.assertIn("\ndelivery=submitted-verified\n", text)
        self.assertIn("\npane_state=ready\n", text)
        # A replay of the same event is a no-op: one notice per event.
        again = self.notify("idle-event", "NOTICE-IDLE")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(len(self.submits()), 1)

    def test_busy_turn_still_delivers_because_the_input_queues(self):
        self.mode("busy")
        result = self.notify("busy-event", "NOTICE-BUSY")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-BUSY"])
        self.assertIn("delivery=submitted-verified", self.receipt("busy-event").read_text())

    # -- dialog open --------------------------------------------------------
    def test_open_dialog_is_never_typed_into(self):
        self.mode("dialog")
        # Positive control: the legacy sequence is accepted by tmux (rc 0, 0) and
        # the notice is lost while Enter CONFIRMS the dialog's highlighted choice.
        self.assertEqual(self.legacy_send("[vibesquad] CONTROL-LEGACY"), (0, 0))
        self.assertEqual(self.submits(), [])
        self.assertEqual(len(self.events("DIALOG-CONFIRM")), 1, "control must reproduce the confirm-by-accident bug")
        self.assertGreater(len(self.events("DIALOG-KEY")), 5)
        baseline = len(self.events())

        result = self.notify("dialog-event", "NOTICE-DIALOG")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("state=dialog", result.stderr)
        self.assertEqual(len(self.events()), baseline, "nothing may be typed into the dialog")
        self.assertFalse(self.receipt("dialog-event").exists(), "no receipt for an undelivered notice")

        self.mode("idle")
        retried = self.notify("dialog-event", "NOTICE-DIALOG")
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-DIALOG"])

    def test_waits_for_the_dialog_to_close_then_delivers_exactly_once(self):
        self.mode("dialog")
        proc = subprocess.Popen(self.notify_cmd("wait-event", "NOTICE-WAIT"),
                                env={**self.env, "CHRONO_NOTIFY_READY_WAIT_SECONDS": "20"},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1.5)
        self.assertIsNone(proc.poll(), "must still be waiting while the dialog is open")
        self.assertEqual(self.events(), [])
        self.mode("idle")
        out, err = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-WAIT"])
        self.assertEqual(self.events("DIALOG-KEY") + self.events("DIALOG-CONFIRM"), [])

    # -- operator draft -------------------------------------------------------
    def test_operator_draft_is_not_merged_or_submitted(self):
        self.tm("send-keys", "-l", "-t", self.pane, "half typed draft: ")
        time.sleep(0.3)
        result = self.notify("draft-event", "NOTICE-DRAFT")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("state=draft", result.stderr)
        self.assertEqual(self.submits(), [], "the operator's draft must not be submitted")
        self.assertIn("half typed draft: ", self.screen())
        self.assertNotIn("NOTICE-DRAFT", self.screen())
        self.assertFalse(self.receipt("draft-event").exists())
        # Positive control: legacy merges the notice into the draft and submits both.
        self.legacy_send("[vibesquad] CONTROL-LEGACY")
        self.assertEqual(self.submits(), ["half typed draft: [vibesquad] CONTROL-LEGACY"])

    def test_multiline_draft_is_also_protected(self):
        self.tm("send-keys", "-l", "-t", self.pane, "line one")
        self.tm("send-keys", "-t", self.pane, "C-j")
        self.tm("send-keys", "-l", "-t", self.pane, "line two")
        time.sleep(0.3)
        result = self.notify("multi-event", "NOTICE-MULTI")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(self.submits(), [])

    # -- tmux copy-mode ---------------------------------------------------------
    def test_copy_mode_is_not_typed_into_and_delivery_follows_when_it_ends(self):
        self.tm("copy-mode", "-t", self.pane)
        self.assertEqual(self.tm("display-message", "-p", "-t", self.pane, "#{pane_in_mode}").stdout.strip(), "1")
        result = self.notify("mode-event", "NOTICE-MODE")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("state=mode", result.stderr)
        self.assertFalse(self.receipt("mode-event").exists())

        proc = subprocess.Popen(self.notify_cmd("mode-event", "NOTICE-MODE"),
                                env={**self.env, "CHRONO_NOTIFY_READY_WAIT_SECONDS": "20"},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(1.2)
        self.assertIsNone(proc.poll())
        self.tm("send-keys", "-t", self.pane, "-X", "cancel")
        out, err = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(self.submits(), ["[vibesquad] NOTICE-MODE"])

    def test_legacy_sequence_loses_the_notice_in_copy_mode(self):
        """Positive control for the copy-mode test above."""
        self.tm("copy-mode", "-t", self.pane)
        self.legacy_send("[vibesquad] CONTROL-LEGACY")
        # tmux eats the text (its `q` binding even cancels the mode part-way), and
        # the trailing Enter reaches the app as a stray EMPTY submit.
        self.assertFalse([text for text in self.submits() if "CONTROL-LEGACY" in text])
        self.assertNotIn("CONTROL-LEGACY", self.screen())

    # -- swallowed Enter ---------------------------------------------------------
    def test_swallowed_enter_is_resubmitted_and_only_then_receipted(self):
        self.mode("flaky")
        result = self.notify("flaky-event", "NOTICE-FLAKY")
        self.assertEqual(result.returncode, 0, result.stderr)
        submitted = self.submits()
        self.assertEqual(len(submitted), 1, submitted)
        self.assertEqual(submitted[0].strip(), "[vibesquad] NOTICE-FLAKY")
        self.assertIn("delivery=submitted-verified", self.receipt("flaky-event").read_text())

    def test_legacy_sequence_leaves_the_notice_sitting_in_the_box_when_enter_is_swallowed(self):
        """Positive control: the old path wrote a receipt for text that was never submitted."""
        self.mode("flaky")
        self.legacy_send("[vibesquad] CONTROL-LEGACY")
        self.assertEqual(self.submits(), [])
        self.assertIn("CONTROL-LEGACY", self.screen())

    def test_unverifiable_submission_writes_no_receipt_and_is_not_resent(self):
        self.mode("stuck")  # the box takes text but never submits
        result = self.notify("stuck-event", "NOTICE-STUCK")
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertIn("NOT verified as submitted", result.stderr)
        self.assertFalse(self.receipt("stuck-event").exists(), "a receipt must record only what was proven")
        self.assertEqual(self.submits(), [])

    # -- bursts and duplicates -----------------------------------------------------
    def test_burst_of_notices_each_submitted_once_with_its_own_receipt(self):
        keys = [f"burst-{i}" for i in range(6)]
        procs = [subprocess.Popen(self.notify_cmd(key, f"NOTICE-BURST-{i}"), env=self.env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for i, key in enumerate(keys)]
        # Two extra senders racing on keys already in flight must not duplicate them.
        procs += [subprocess.Popen(self.notify_cmd(keys[0], "NOTICE-BURST-0"), env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                  for _ in range(2)]
        for proc in procs:
            _, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(sorted(self.submits()), sorted(f"[vibesquad] NOTICE-BURST-{i}" for i in range(6)))
        for key in keys:
            self.assertIn("delivery=submitted-verified", self.receipt(key).read_text())

    # -- a screen nobody recognises ----------------------------------------------------
    def test_an_unrecognised_screen_gets_the_notice_after_ten_minutes_labelled_unverified(self):
        self.tm("kill-server", check=False)
        self.start_pane("stty -echo; printf 'READY\\n'; exec /bin/cat", wait_for="READY")
        waiting = self.notify("cat-event", "NOTICE-CAT", CHRONO_NOTICE_WAITED_SECONDS="599")
        self.assertEqual(waiting.returncode, 3, waiting.stderr)
        self.assertIn("state=unknown", waiting.stderr)
        self.assertNotIn("NOTICE-CAT", self.screen())
        self.assertFalse(self.receipt("cat-event").exists())
        result = self.notify("cat-event", "NOTICE-CAT", CHRONO_NOTICE_WAITED_SECONDS="600")
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 3
        while "NOTICE-CAT" not in self.screen():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        text = self.receipt("cat-event").read_text()
        self.assertIn("\ndelivery=sent-unverified\n", text)
        self.assertIn("\npane_state=unknown\n", text)
        self.assertNotIn("submitted-verified", text)

    def test_harness_never_addresses_the_real_squad_session(self):
        self.assertNotEqual(self.SESSION, "squad")
        self.assertIn("-L nd", self.tmux.read_text())


class DeferredRetryTests(unittest.TestCase):
    """`schedule_chrono_notice_retry` in isolation, with a stubbed sender."""

    def run_retry(self, rcs, *, defer_seconds="30"):
        source = WATCHER.read_text()
        start = source.index("schedule_chrono_notice_retry() {")
        end = source.index("\n}\n", start) + 3
        function = source[start:end]
        root = Path(tempfile.mkdtemp(prefix="notify-retry-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        calls = root / "calls"
        script = (
            'PENDING_NOTICES="|"\n'
            f'CHRONO_NOTIFY_DEFER_SECONDS={defer_seconds}\n'
            'CHRONO_NOTIFY_DEFER_POLL_SECONDS=0.05\n'
            f'RCS=({" ".join(str(rc) for rc in rcs)}); N=0\n'
            'send_chrono_notification_once() {\n'
            f'  printf "%s|%s|%s\\n" "$1" "$2" "$3" >> {calls}\n'
            f'  bash -c \'echo "${{CHRONO_NOTICE_WAITED_SECONDS:-unset}}"\' >> {calls}.waited\n'
            '  rc="${RCS[$N]:-0}"; N=$((N+1)); return "$rc"\n'
            '}\n'
            + function +
            'schedule_chrono_notice_retry "k1" "msg"\n'
            'schedule_chrono_notice_retry "k1" "msg"\n'  # pending key: must not fork a second retrier
            'wait\n'
        )
        out = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=30)
        rows = calls.read_text().splitlines() if calls.exists() else []
        waited = Path(f"{calls}.waited")
        self.waited = waited.read_text().splitlines() if waited.exists() else []
        return out, rows

    def test_keeps_polling_while_the_pane_is_busy_then_stops_on_delivery(self):
        out, rows = self.run_retry([3, 3, 0])
        self.assertEqual(len(rows), 3, out.stderr)
        self.assertTrue(all(row == "k1|msg|0" for row in rows), rows)  # wait 0
        self.assertIn("retry finished (rc=0)", out.stdout)

    def test_each_retry_says_how_long_the_notice_has_waited(self):
        """A half-typed message is only set aside after 10 minutes, so the sender must know."""
        out, rows = self.run_retry([3] * 60 + [0])
        waited = [int(row) for row in self.waited]
        self.assertEqual(len(waited), len(rows), out.stderr)
        self.assertEqual(waited, sorted(waited))
        self.assertLessEqual(waited[0], 1)  # a second can tick over before the first try
        self.assertGreaterEqual(waited[-1], 2)

    def test_an_unverified_submission_is_never_retried(self):
        out, rows = self.run_retry([3, 4, 0])
        self.assertEqual(len(rows), 2, "rc 4 is final: resending could duplicate a notice that did land")

    def test_gives_up_after_the_bound_and_says_where_the_reply_is(self):
        # bash counts whole seconds, so a bound of 1 can end before the second try.
        out, rows = self.run_retry([3] * 1000, defer_seconds="2")
        self.assertGreater(len(rows), 1)
        self.assertLess(len(rows), 60)
        self.assertIn("retry expired; the reply file stays in the outbox", out.stderr)


if __name__ == "__main__":
    unittest.main()
