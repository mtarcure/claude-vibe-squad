"""Speed (quick, normal, thorough) and the second opinion that money, a live system
and security always get.

Speed is one packet field. It does not name a model: it moves the chosen model to
another effort row of the SAME model in the profile table (quick = medium,
normal = high, thorough = the highest row the model has, never the `ultra`
delegation row). A model with no row at the wanted effort takes the nearest higher
one, else the nearest lower, and says so in one line. A model with no effort rows
at all (Grok today) keeps its one profile. Security never goes below high.

The second opinion is required for the four work types when the row is high
safety (Security) or when the packet's `risk` names money or a live system, at every
speed. The highest effort alone owes none: Chrono decides. Required means: review owed
(`mandatory_review: true` with triggers) and a `review_model` from another
family.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import dispatch_context_builder as dcb  # noqa: E402
import dispatch_preflight as preflight  # noqa: E402
import test_work_types as twt  # noqa: E402  (shares the staged-packet helper)


def row_of(name: str) -> dict[str, str]:
    with (ROOT / "shared" / "specialist-runtime-map.tsv").open(encoding="utf-8", newline="") as h:
        return next(r for r in csv.DictReader(h, delimiter="\t") if r["specialist"] == name)


def profile_for(specialist: str, lane: str, speed: str | None) -> str:
    fields = {} if speed is None else {"speed": speed}
    return dcb.packet_profile_id(ROOT, row_of(specialist), lane, fields)


class SpeedFieldTests(unittest.TestCase):
    def test_absent_speed_changes_nothing(self) -> None:
        self.assertIsNone(dcb.packet_speed({}))
        self.assertEqual(profile_for("build", "codex", None), "codex.sol.high")

    def test_only_the_three_speeds_are_valid(self) -> None:
        for good in ("quick", "normal", "thorough"):
            self.assertEqual(dcb.packet_speed({"speed": good}), good)
        self.assertEqual(dcb.packet_speed({"speed": '"quick"'}), "quick")
        for bad in ("fast", "slow", "", "Quick", "medium", "quick,normal"):
            with self.subTest(value=bad), self.assertRaisesRegex(
                dcb.DispatchContextError, "speed must be one of quick, normal, thorough"
            ):
                dcb.packet_speed({"speed": bad})

    def test_quick_normal_thorough_pick_medium_high_and_highest_that_fits(self) -> None:
        expected = {
            # type, lane: (quick, normal, thorough)
            ("build", "codex"): ("codex.astra.default", "codex.sol.high", "codex.astra.max"),
            ("build", "gemini"): ("gemini.neon.medium", "gemini.neon.high", "gemini.neon.xhigh"),
            ("build", "claude"): ("claude.opus56.medium", "claude.opus56.high", "claude.opus56.max"),
            ("light", "gemini"): ("gemini.neon.medium", "gemini.neon.high", "gemini.neon.xhigh"),
            ("light", "claude"): ("claude.opus56.medium", "claude.opus56.high", "claude.opus56.max"),
        }
        for (name, lane), picks in expected.items():
            for speed, want in zip(("quick", "normal", "thorough"), picks):
                with self.subTest(type=name, lane=lane, speed=speed):
                    self.assertEqual(profile_for(name, lane, speed), want)

    def test_the_effort_really_reaches_the_launch_arguments(self) -> None:
        for speed, effort in (("quick", "medium"), ("normal", "high"), ("thorough", "max")):
            profile = dcb._profile_row(ROOT, lane="codex", profile_id=profile_for("build", "codex", speed))
            args = dcb._trusted_lane_args("codex", profile)
            self.assertEqual(args[-2:], ("-c", f'model_reasoning_effort="{effort}"'))
        claude = dcb._profile_row(ROOT, lane="claude", profile_id=profile_for("build", "claude", "quick"))
        self.assertIn("medium", dcb._trusted_lane_args("claude", claude))

    def test_the_ultra_delegation_row_is_never_the_highest_that_fits(self) -> None:
        for lane in ("codex",):
            self.assertNotEqual(profile_for("build", lane, "thorough"), "codex.sol.ultra")

    def test_a_model_with_no_row_at_the_wanted_effort_takes_the_nearest(self) -> None:
        # Nearest higher first, else nearest lower, and one line that says so.
        cases = (
            ("claude", "claude.mythos52.max", "quick", "claude.mythos52.max",
             "speed quick: claude.mythos has only max; using max"),
            ("claude", "claude.mythos52.max", "normal", "claude.mythos52.max",
             "speed normal: claude.mythos has only max; using max"),
            ("claude", "claude.mythos52.max", "thorough", "claude.mythos52.max", None),
            ("claude", "claude.fable.max", "quick", "claude.fable.high",
             "speed quick: claude.fable has only high, xhigh, max; using high"),
            ("gemini", "gemini.carbon.high", "quick", "gemini.carbon.high",
             "speed quick: gemini.carbon has only high; using high"),
            ("codex", "codex.terra.default", "normal", "codex.terra.default",
             "speed normal: codex.terra has only medium; using medium"),
            ("claude", "claude.opus56.high", "quick", "claude.opus56.medium", None),
        )
        for lane, profile, speed, want, line in cases:
            with self.subTest(profile=profile, speed=speed):
                self.assertEqual(dcb._speed_choice(ROOT, lane, profile, speed), (want, line))
                self.assertEqual(dcb._profile_for_speed(ROOT, lane, profile, speed), want)

    def test_every_type_lane_and_speed_has_a_profile(self) -> None:
        for name in twt.TYPES:
            for lane in twt.LANES:
                for speed in dcb.SPEEDS:
                    with self.subTest(type=name, lane=lane, speed=speed):
                        profile = dcb._profile_row(ROOT, lane=lane, profile_id=profile_for(name, lane, speed))
                        if lane != "grok":
                            want = {"quick": ("medium",), "normal": ("high",), "thorough": ("xhigh", "max")}[speed]
                            if name == "security" and speed == "quick":
                                want = ("high",)
                            self.assertIn(profile["effort"], want)

    def test_quick_security_job_runs_at_high(self) -> None:
        self.assertEqual(profile_for("security", "codex", "quick"), "codex.sol.high")
        self.assertEqual(profile_for("security", "claude", "quick"), "claude.opus56.high")
        self.assertEqual(profile_for("security", "gemini", "quick"),
                         profile_for("security", "gemini", "normal"))

    def test_security_is_never_moved_below_high_by_a_named_model(self) -> None:
        reason = "The owner asked for this model."
        for fields in ({"model_name": "terra"}, {"model_name": "terra", "speed": "normal"},
                       {"route_profile": "codex.astra.default"}):
            with self.subTest(fields=fields), self.assertRaisesRegex(
                dcb.DispatchContextError, "security work needs high effort"
            ):
                dcb.packet_profile_id(
                    ROOT, row_of("security"), "codex", {**fields, "model_override_reason": reason})

    def test_the_nearest_row_line_is_printed_when_the_job_is_checked(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            packet = twt.staged_packet(Path(raw), "light", "gemini", speed="quick", model_name="carbon")
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(dcb.LANE_CLI_PATHS, {"gemini": Path("/bin/sh")}, clear=True), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(dcb.main(["check", "--repo-root", str(ROOT), "--task-file", str(packet),
                                           "--staged"]), 0)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(preflight.main(["--repo-root", str(ROOT), "--packet", str(packet)]), 0)
        line = "speed quick: gemini.carbon has only high; using high"
        self.assertEqual(out.getvalue().count(line), 1)
        self.assertEqual(err.getvalue().count(line), 1)

    def test_a_lane_without_effort_rows_keeps_its_profile(self) -> None:
        for speed in ("quick", "normal", "thorough"):
            self.assertEqual(profile_for("light", "grok", speed), "grok.4.7.default")

    def test_speed_and_an_explicit_profile_together_are_refused(self) -> None:
        fields = {"speed": "quick", "route_profile": "codex.sol.high"}
        with self.assertRaisesRegex(dcb.DispatchContextError, "speed and route_profile"):
            dcb.packet_profile_id(ROOT, row_of("build"), "codex", fields)

    def test_speed_needs_no_model_override_reason(self) -> None:
        # The packet is on the row's own lane; only effort moves.
        self.assertEqual(profile_for("build", "codex", "quick"), "codex.astra.default")

    def test_the_dry_build_launches_the_speed_profile(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            packet = twt.staged_packet(Path(raw), "build", "codex", speed="quick")
            with mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True):
                context = dcb.build_context(
                    ROOT, packet, attempt_id="d-" + "0" * 32, generation=1,
                    now=1_800_000_000, nonce="1" * 64, staged=True,
                )
        self.assertEqual(context["authority"]["lane_args"][-1], 'model_reasoning_effort="medium"')

    def test_all_primary_routes_keep_the_map_profile_without_speed(self) -> None:
        for specialist in twt.TYPES:
            row = row_of(specialist)
            with self.subTest(specialist=specialist):
                self.assertEqual(profile_for(specialist, row["primary_lane"], None), row["primary_profile"])


class SecondOpinionTests(unittest.TestCase):
    def problem(self, specialist: str, **fields: str) -> str | None:
        base = {"to_model": "gpt-codex", "review_model": "none", "mandatory_review": "false",
                "review_triggers": "[]"}
        return dcb.second_opinion_problem(row_of(specialist), {**base, **fields})

    REVIEWED = {"mandatory_review": "true", "review_triggers": "[blast_radius]", "review_model": "claude"}

    def test_security_always_needs_one_at_every_speed(self) -> None:
        for speed in ({}, {"speed": "quick"}, {"speed": "normal"}, {"speed": "thorough"}):
            with self.subTest(speed=speed):
                self.assertIn("security", self.problem("security", **speed))
                self.assertIsNone(self.problem("security", **speed, **self.REVIEWED))

    def test_money_and_a_live_system_need_one_even_at_quick_speed(self) -> None:
        for risk in ("[money]", "[live_system]", "[money, live_system]"):
            with self.subTest(risk=risk):
                text = self.problem("build", speed="quick", risk=risk)
                self.assertIn("second opinion", text)
                self.assertIsNone(self.problem("build", speed="quick", risk=risk, **self.REVIEWED))

    def test_no_speed_needs_one_by_itself(self) -> None:
        self.assertIsNone(self.problem("build", speed="thorough"))
        self.assertIsNone(self.problem("build", speed="thorough", **self.REVIEWED))
        self.assertIsNone(self.problem("build", speed="quick"))
        self.assertIsNone(self.problem("build", speed="normal"))
        self.assertIsNone(self.problem("light"))

    def test_the_reviewer_must_be_another_family(self) -> None:
        for review_model in ("none", "gpt-codex"):
            with self.subTest(review_model=review_model):
                fields = {**self.REVIEWED, "review_model": review_model}
                self.assertIn("another model family", self.problem("security", **fields))

    def test_a_review_flag_without_triggers_does_not_count(self) -> None:
        fields = {**self.REVIEWED, "mandatory_review": "false", "review_triggers": "[]"}
        self.assertIsNotNone(self.problem("security", **fields))

    def test_review_of_a_security_job_is_admitted(self) -> None:
        for name, extra in (("security", {}), ("build", {"risk": "[money]"})):
            with self.subTest(type=name):
                self.assertIsNone(self.problem(name, reviews="TASK-2026-12-23-0900-aabbccdd", **extra))
                self.assertIsNotNone(self.problem(name, reviews="none", **extra))

    def test_a_review_that_writes_more_than_its_report_is_a_job_like_any_other(self) -> None:
        task = "TASK-2026-12-23-0901-bbccddee"
        review = {"id": task, "reviews": "TASK-2026-12-23-0900-aabbccdd",
                  "return_artifact": "notes/review.md"}
        report, envelope = review["return_artifact"], f"departments/coding/outbox/{task}-response.md"
        old_mailbox = f"departments/security/outbox/{task}-response.md"
        for scope in ("[]", f"[{report}]", f"[{report}, {envelope}]", f"[{old_mailbox}]"):
            with self.subTest(scope=scope):
                self.assertIsNone(self.problem("security", **review, write_scope=scope))
        # Another job's report, or the folder that holds every report, is not its own.
        for extra in ("src/list.ts", "tests/poc.py", "departments/coding/outbox",
                      "departments/coding/outbox/TASK-2026-12-23-0900-aabbccdd-response.md"):
            with self.subTest(extra=extra):
                self.assertIn("security work", self.problem(
                    "security", **review, write_scope=f"[{report}, {extra}]") or "")
        text = self.problem("build", **review, write_scope=f"[{report}, src/payments/charge.ts]")
        self.assertIn("money (src/payments/charge.ts)", text or "")

    def test_a_money_or_live_write_area_counts_as_risk(self) -> None:
        def scope(path: str) -> dict[str, str]:
            return {"write_scope": f"[departments/coding/outbox/T-response.md, {path}]",
                    "return_artifact": "departments/coding/outbox/T-response.md"}

        for path, reason in (("src/payments.ts", "money"), ("src/payout/run.py", "money"),
                             ("app/Refunds.tsx", "money"), ("lib/signer.go", "money"),
                             ("treasury", "money"), ("web/wallet.js", "money"),
                             ("contracts/src/Vault.sol", "money"), ("ops/deploy.sh", "live system"),
                             ("deploy/site", "live system")):
            with self.subTest(path=path):
                text = self.problem("build", **scope(path))
                self.assertIn(f"{reason} ({path})", text)
                self.assertIsNone(self.problem("build", **scope(path), **self.REVIEWED))
                # The write area is a fact, so saying "no risk" does not clear it.
                self.assertIsNotNone(self.problem("build", risk="[]", **scope(path)))
        for path in ("docs/payments.md", "tests/test_refunds.py", "src/wallet.test.ts",
                     "art/treasury.png", "ui/designer.ts", "src/list.ts"):
            with self.subTest(path=path):
                self.assertIsNone(self.problem("build", **scope(path)))
        self.assertIn("money", self.problem("media", **scope("src/payments.ts")))

    def test_risk_values_are_a_closed_list(self) -> None:
        self.assertEqual(dcb.packet_risk({}), ())
        self.assertEqual(dcb.packet_risk({"risk": "[]"}), ())
        self.assertEqual(dcb.packet_risk({"risk": "[money, live_system]"}), ("money", "live_system"))
        for bad in ("money", "[cash]", "[money, money]", "[]x"):
            with self.subTest(value=bad), self.assertRaisesRegex(dcb.DispatchContextError, "risk"):
                dcb.packet_risk({"risk": bad})
        # The usual slip is leaving out the brackets, so the answer shows them.
        with self.assertRaisesRegex(dcb.DispatchContextError, r"RISK='\[money\]'"):
            dcb.packet_risk({"risk": "money"})

    def test_declaring_risk_requires_review_for_every_work_type(self) -> None:
        for kind in twt.TYPES:
            with self.subTest(kind=kind):
                self.assertIn("money", self.problem(kind, risk="[money]"))
                self.assertIsNone(self.problem(kind, risk="[money]", **self.REVIEWED))

    def test_the_dry_build_refuses_a_security_job_without_a_second_opinion(self) -> None:
        def build(**extra: str) -> dict:
            with tempfile.TemporaryDirectory() as raw:
                packet = twt.staged_packet(Path(raw), "security", "codex", **extra)
                with mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True):
                    return dcb.build_context(
                        ROOT, packet, attempt_id="d-" + "0" * 32, generation=1,
                        now=1_800_000_000, nonce="1" * 64, staged=True,
                    )

        with self.assertRaisesRegex(dcb.DispatchContextError, "second opinion"):
            build(speed="quick")
        context = build(
            speed="quick", mandatory_review="true", review_triggers="[blast_radius]",
            review_model="claude",
        )
        self.assertEqual(context["authority"]["specialist"], "security")

    def test_preflight_refuses_the_same_packet(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            packet = twt.staged_packet(Path(raw), "security", "codex", speed="normal")
            text = packet.read_text(encoding="utf-8")
            fields, body = dcb.parse_task_packet(packet)
            with self.assertRaisesRegex(preflight.ExactContractViolation, "second opinion"):
                preflight._validate_contract(ROOT, fields, body, text)  # noqa: SLF001


class RiskUnsaidTests(unittest.TestCase):
    """A build job says what it touches, even if that is nothing. All briefs here are made up."""

    ASKS = r"^say what this build job touches: RISK='\[money\]', RISK='\[live_system\]', or RISK='\[\]'"

    def _refusal(self, specialist: str, body: str, risk: str | None = None, **extra: str):
        """What the launch builder and the preflight each say about one job."""
        with tempfile.TemporaryDirectory() as raw:
            artifact = f"departments/coding/outbox/TASK-2026-12-23-0000-type-{specialist}-codex-response.md"
            namespace = twt.runtime_rows()[specialist]["source_namespace"]
            packet = twt.staged_packet(Path(raw), specialist, "codex", **{
                "source_namespace": namespace, "write_scope": f"[{artifact}, src/list.ts]", "risk": risk, **extra})
            text = packet.read_text(encoding="utf-8").replace("Dry build only.\n", body)
            packet.write_text(text, encoding="utf-8")
            fields, own = dcb.parse_task_packet(packet)
            answers = []
            for check in (
                lambda: dcb.build_context(ROOT, packet, attempt_id="d-" + "0" * 32, generation=1,
                                          now=1_800_000_000, nonce="1" * 64, staged=True),
                lambda: preflight._validate_contract(ROOT, fields, own, text),  # noqa: SLF001
            ):
                with mock.patch.dict(dcb.LANE_CLI_PATHS, {"codex": Path("/bin/sh")}, clear=True):
                    try:
                        check()
                        answers.append(None)
                    except (dcb.DispatchContextError, preflight.ExactContractViolation) as exc:
                        answers.append(str(exc))
        return tuple(answers)

    def test_a_build_job_that_does_not_say_is_refused_by_both_gates(self) -> None:
        for body in ("Deploy the shop.\n", "Change the colour of a button.\n"):
            for answer in self._refusal("build", body):
                self.assertRegex(answer or "", self.ASKS)
        self.assertEqual(self._refusal("build", "Change the colour of a button.\n", risk="[]"), (None, None))

    def test_saying_money_or_live_system_asks_for_the_second_opinion_instead(self) -> None:
        for risk in ("[money]", "[live_system]"):
            for answer in self._refusal("build", "Raise the limit.\n", risk=risk):
                self.assertIn("a second opinion is required for", answer or "")

    def test_light_and_media_are_not_asked(self) -> None:
        for name in ("light", "media"):
            with self.subTest(name=name):
                self.assertEqual(self._refusal(name, "Say how the refund page works.\n"), (None, None))

    def test_a_job_with_its_second_opinion_named_and_a_review_are_not_asked(self) -> None:
        self.assertEqual(self._refusal("build", "Deploy the shop.\n", **SecondOpinionTests.REVIEWED), (None, None))
        report = "departments/coding/outbox/TASK-2026-12-23-0000-type-build-codex-response.md"
        self.assertEqual(self._refusal("build", "Repeat the finding.\n", write_scope=f"[{report}]",
                                       reviews="TASK-2026-12-23-0900-aabbccdd"), (None, None))

    def test_a_review_id_does_not_free_a_job_that_writes_code(self) -> None:
        review = {"reviews": "TASK-2026-12-23-0900-aabbccdd"}
        for answer in self._refusal("build", "Fix what you find.\n", **review):
            self.assertRegex(answer or "", self.ASKS)
        report = "departments/coding/outbox/TASK-2026-12-23-0000-type-build-codex-response.md"
        for answer in self._refusal("build", "Fix what you find.\n", risk="[]", **review,
                                    write_scope=f"[{report}, src/payments/charge.ts]"):
            self.assertIn("a second opinion is required for money (src/payments/charge.ts)", answer or "")
        self.assertEqual(self._refusal("build", "Fix what you find.\n", risk="[]", **review), (None, None))


class WrapperSpeedTests(unittest.TestCase):
    """`scripts/send-task.sh` writes `speed:` and `risk:` only on request, and only valid ones.

    The hardened dispatcher is stubbed to capture the packet, so nothing is staged,
    registered or launched.
    """

    def _run(self, specialist: str = "light", **env: str) -> tuple[subprocess.CompletedProcess, Path]:
        stack = tempfile.TemporaryDirectory()
        self.addCleanup(stack.cleanup)
        root = Path(stack.name)
        for sub in ("tools", "shared", "bin"):
            (root / sub).mkdir()
        (root / "body.md").write_text("Exercise the wrapper.\n", encoding="utf-8")
        (root / "shared/lead-windows.sh").write_text(
            "COMPATIBILITY_NAMESPACES=(coding security content sysmgmt research)\n"
            "MODEL_LANES=(gpt-codex claude gemini grok)\n"
            'is_compatibility_namespace() { [[ "$1" == coding ]]; }\n', encoding="utf-8")
        fields = ["light", "shared", "judgment", "medium"] + ["x"] * 2 + ["claude"] + ["x"] * 6 + ["gpt-codex"]
        table = "\t".join(fields) + "\n"
        if specialist != "light":  # a real row needs the real table
            table = (ROOT / "shared/specialist-runtime-map.tsv").read_text(encoding="utf-8")
        (root / "shared/specialist-runtime-map.tsv").write_text(table, encoding="utf-8")
        stub = root / "bin/send-task.sh"
        stub.write_text('#!/bin/bash\ncp "$1" "$PACKET_CAPTURE"\n', encoding="utf-8")
        stub.chmod(0o755)
        uuidgen = root / "tools/uuidgen"
        uuidgen.write_text("#!/bin/sh\nprintf '12345678-1234-1234-1234-123456789abc\\n'\n", encoding="utf-8")
        uuidgen.chmod(0o755)
        capture = root / "packet-capture.md"
        completed = subprocess.run(
            ["bash", str(ROOT / "scripts/send-task.sh"), "coding", str(root / "body.md"), specialist,
             "claude"],
            env={**os.environ, "PACKET_CAPTURE": str(capture), "PATH": f"{root / 'tools'}:/usr/bin:/bin",
                 "REVIEWS": "none", "VAULT_ROOT": str(root), **env},
            capture_output=True, text=True, check=False, timeout=30,
        )
        return completed, capture

    def test_unset_emits_neither_field(self) -> None:
        done, capture = self._run()
        self.assertEqual(done.returncode, 0, done.stderr)
        text = capture.read_text(encoding="utf-8")
        self.assertNotIn("speed:", text)
        self.assertNotIn("risk:", text)

    def test_valid_values_reach_the_frontmatter(self) -> None:
        done, capture = self._run(SPEED="quick", RISK="[money]",
                                  REVIEW_TRIGGERS="[blast_radius]", REVIEW_MODEL="codex")
        self.assertEqual(done.returncode, 0, done.stderr)
        frontmatter = capture.read_text(encoding="utf-8").split("\n---\n", 1)[0]
        self.assertIn("\nspeed: quick\n", frontmatter)
        self.assertIn("\nrisk: [money]\n", frontmatter)

    def test_a_bad_value_is_refused_before_anything_is_staged(self) -> None:
        for env in ({"SPEED": "fast"}, {"SPEED": "turbo"}, {"SPEED": ""}, {"RISK": "[cash]"}):
            with self.subTest(env=env):
                done, capture = self._run(**env)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("invalid SPEED or RISK", done.stderr)
                self.assertFalse(capture.exists())

    def test_a_job_that_owes_a_second_opinion_must_name_the_reviewer(self) -> None:
        owes = {"security": {}, "build": {"RISK": "[money]"},
                "media": {"WRITE_SCOPE": "site/deploy.sh"}}
        for name, extra in owes.items():
            with self.subTest(type=name):
                env = {"REVIEW_TRIGGERS": "[blast_radius]", "MODEL_OVERRIDE_REASON": "Trying it in a test.", **extra}
                done, capture = self._run(name, **env)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("a second opinion is required for", done.stderr)
                self.assertIn("REVIEW_MODEL", done.stderr)
                self.assertFalse(capture.exists())
                done, capture = self._run(name, REVIEW_MODEL="codex", **env)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn("\nreview_model: gpt-codex\n", capture.read_text(encoding="utf-8"))

    def test_a_job_that_owes_none_and_a_review_itself_need_no_reviewer(self) -> None:
        self.assertEqual(self._run("build", MODEL_OVERRIDE_REASON="Trying it in a test.")[0].returncode, 0)
        done, _capture = self._run("security", MODEL_OVERRIDE_REASON="Trying it in a test.",
                                   REVIEWS="TASK-2026-12-23-0900-aabbccdd")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_review_that_writes_more_than_its_report_must_name_the_reviewer(self) -> None:
        for name, path in (("build", "src/payments/charge.ts"), ("security", "tests/poc.py")):
            with self.subTest(type=name):
                done, capture = self._run(name, MODEL_OVERRIDE_REASON="Trying it in a test.",
                                          REVIEWS="TASK-2026-12-23-0900-aabbccdd", WRITE_SCOPE=path)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("a second opinion is required for", done.stderr)
                self.assertFalse(capture.exists())


if __name__ == "__main__":
    unittest.main()
