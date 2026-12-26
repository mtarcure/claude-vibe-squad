"""bin/allowance: what is left on Claude, Codex, the Google plan and its separate Claude pool.

Grok cannot be read from a script yet, so it prints "unknown". The readers are
exercised two ways, neither of which touches a real account:

* the parsers run on made-up replies in the shape the three commands print
  (`claude -p /usage`, `agy usage --json`, and Codex `account/rateLimits/read`
  as documented), and
* the script itself runs with stub `claude`, `codex` and `agy` programs put
  first on PATH, so the whole path (spawn, strip keys, parse, print) is proven
  without a sign-in, a model call or a network request.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "bin" / "allowance"


def load_module():
    loader = importlib.machinery.SourceFileLoader("allowance_under_test", str(SCRIPT))
    spec = importlib.util.spec_from_loader("allowance_under_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


CLAUDE_STREAM = "\n".join(json.dumps(line) for line in (
    {"type": "system", "subtype": "init"},
    {"type": "assistant", "usage_report": {
        "session": {"total_cost_usd": 0},
        "rate_limits": {"limits": [
            {"kind": "weekly_all", "group": "weekly", "percent": 40,
             "resets_at": "2030-01-05T12:00:00+00:00", "scope": None, "severity": "normal", "is_active": True},
            {"kind": "weekly_scoped", "group": "weekly", "percent": 75,
             "resets_at": "2030-01-05T12:00:00+00:00",
             "scope": {"model": {"display_name": "Fable"}, "surface": None},
             "severity": "normal", "is_active": False},
        ], "extra_usage": {"is_enabled": False}}}},
    {"type": "result", "subtype": "success", "is_error": False},
)) + "\n"

AGY_JSON = json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [
    {"name": "Gemini Models", "buckets": [
        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.798,
         "reset_time": "2030-01-07T12:00:00Z"},
        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.996,
         "reset_time": "2030-01-01T17:00:00Z"}]},
    {"name": "Claude and GPT models", "buckets": [
        {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1},
        {"id": "3p-5h", "window": "5h", "remaining_fraction": 1}]},
]}}})

CODEX_RESULT = {"rateLimits": {"limitId": "codex", "limitName": None, "rateLimitReachedType": None,
                               "primary": {"usedPercent": 30, "windowDurationMins": 10080, "resetsAt": 1893931200},
                               "secondary": None},
                "rateLimitsByLimitId": {}, "rateLimitResetCredits": {"availableCount": 2}}


class ParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load_module()

    def test_claude_reports_left_not_used_and_marks_the_inactive_bucket(self) -> None:
        rows = self.mod.parse_claude(CLAUDE_STREAM)
        self.assertEqual(rows[0]["label"], "weekly, all models")
        self.assertEqual(rows[0]["left_percent"], 60)
        self.assertEqual(rows[0]["resets"], "2030-01-05T12:00:00+00:00")
        self.assertEqual(rows[1]["label"], "weekly, Fable only")
        self.assertEqual(rows[1]["left_percent"], 25)
        self.assertFalse(rows[1]["active"])

    def test_claude_without_a_usage_report_is_unknown_not_empty(self) -> None:
        with self.assertRaisesRegex(self.mod.Unreadable, "no usage report"):
            self.mod.parse_claude('{"type": "result", "is_error": true}\n')

    def test_google_splits_gemini_from_the_separate_claude_pool(self) -> None:
        groups = self.mod.parse_google(AGY_JSON)
        self.assertEqual([g["name"] for g in groups], ["Gemini models", "Claude pool in the Google plan"])
        gemini = {r["label"]: r for r in groups[0]["rows"]}
        self.assertEqual(gemini["weekly"]["left_percent"], 80)
        self.assertEqual(gemini["weekly"]["resets"], "2030-01-07T12:00:00Z")
        self.assertEqual(gemini["5-hour"]["left_percent"], 100)
        pool = {r["label"]: r for r in groups[1]["rows"]}
        self.assertEqual(pool["weekly"]["left_percent"], 100)
        self.assertIsNone(pool["weekly"]["resets"])

    def test_codex_prefers_the_codex_bucket_and_counts_earned_resets(self) -> None:
        data = self.mod.parse_codex(CODEX_RESULT)
        self.assertEqual(data["rows"][0]["label"], "weekly")
        self.assertEqual(data["rows"][0]["left_percent"], 70)
        self.assertEqual(data["rows"][0]["resets"], "2030-01-06T12:00:00+00:00")
        self.assertEqual(data["earned_resets"], 2)
        multi = {**CODEX_RESULT, "rateLimitsByLimitId": {"codex": {
            "primary": {"usedPercent": 10, "windowDurationMins": 300, "resetsAt": 1893931200},
            "secondary": {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": 1893931200}}}}
        rows = self.mod.parse_codex(multi)["rows"]
        self.assertEqual([r["label"] for r in rows], ["5-hour", "weekly"])
        self.assertEqual([r["left_percent"] for r in rows], [90, 80])

    def test_percent_is_clamped_and_whole(self) -> None:
        self.assertEqual(self.mod.left_percent(used=104), 0)
        self.assertEqual(self.mod.left_percent(used=-3), 100)
        self.assertEqual(self.mod.left_percent(remaining_fraction=0.005), 1)


class StubbedRunTests(unittest.TestCase):
    """Run the real script against stub programs. No account, no network, no model call."""

    def _stubs(self, directory: Path, *, claude_ok=True, agy_ok=True, codex_ok=True) -> dict[str, str]:
        (directory / "claude").write_text(
            "#!/bin/sh\n" + ("cat <<'EOF'\n" + CLAUDE_STREAM + "EOF\n" if claude_ok else "echo nope >&2; exit 3\n"))
        (directory / "agy").write_text(
            "#!/bin/sh\n" + ("cat <<'EOF'\n" + AGY_JSON + "\nEOF\n" if agy_ok else "exit 4\n"))
        (directory / "codex").write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            + ("for line in sys.stdin:\n"
               "    m = json.loads(line)\n"
               "    if m.get('method') == 'initialize':\n"
               "        print(json.dumps({'id': m['id'], 'result': {}}), flush=True)\n"
               "    elif m.get('method') == 'account/rateLimits/read':\n"
               f"        print(json.dumps({{'id': m['id'], 'result': json.loads({json.dumps(json.dumps(CODEX_RESULT))})}}), flush=True)\n"
               "        break\n" if codex_ok else "sys.exit(5)\n"))
        for name in ("claude", "agy", "codex"):
            (directory / name).chmod(0o755)
        return {"PATH": f"{directory}:/usr/bin:/bin", "HOME": str(directory),
                "ALLOWANCE_NO_DEFAULT_PATHS": "1",
                # keys that must never reach a reader, checked by the stubs' own environment below
                "ANTHROPIC_API_KEY": "test-not-a-key", "OPENAI_API_KEY": "test-not-a-key",
                "GEMINI_API_KEY": "test-not-a-key", "XAI_API_KEY": "test-not-a-key"}

    def _run(self, *args: str, **kw) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as raw:
            env = self._stubs(Path(raw), **kw)
            return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], env=env,
                                  capture_output=True, text=True, timeout=60)

    def test_plain_report_lists_every_service_and_grok_is_unknown(self) -> None:
        done = self._run()
        self.assertEqual(done.returncode, 0, done.stderr)
        out = done.stdout
        for needle in ("Claude", "weekly, all models: 60% left", "Fable only: 25% left",
                       "Codex", "weekly: 70% left", "2 earned resets",
                       "Google plan", "Gemini models", "weekly: 80% left",
                       "Claude pool in the Google plan", "Grok: unknown"):
            with self.subTest(needle=needle):
                self.assertIn(needle, out)
        self.assertNotIn("test-not-a-key", out + done.stderr)

    def test_json_form_is_for_chrono(self) -> None:
        done = self._run("--json")
        data = json.loads(done.stdout)
        self.assertEqual(set(data), {"claude", "codex", "google", "grok"})
        self.assertEqual(data["grok"]["status"], "unknown")
        self.assertEqual(data["claude"]["status"], "ok")
        self.assertEqual(data["claude"]["rows"][0]["left_percent"], 60)
        self.assertEqual(len(data["google"]["groups"]), 2)

    def test_one_failing_reader_says_unknown_and_the_others_still_print(self) -> None:
        done = self._run(claude_ok=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Claude: unknown", done.stdout)
        self.assertIn("weekly: 70% left", done.stdout)
        self.assertIn("weekly: 80% left", done.stdout)

    def test_a_reply_in_a_new_shape_says_unknown_and_the_others_still_print(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            env = self._stubs(Path(raw))
            changed = CLAUDE_STREAM.replace('"percent": 40', '"percent": null')
            self.assertNotEqual(changed, CLAUDE_STREAM)
            (Path(raw) / "claude").write_text("#!/bin/sh\ncat <<'EOF'\n" + changed + "EOF\n")
            (Path(raw) / "agy").write_text("#!/bin/sh\necho '" + json.dumps(
                {"command": {"data": {"groups": ["weekly"]}}}) + "'\n")
            done = subprocess.run([sys.executable, "-B", str(SCRIPT)], env=env,
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Claude: unknown (its reply has a shape this script does not know)", done.stdout)
        self.assertIn("Google plan: unknown (its reply has a shape this script does not know)", done.stdout)
        self.assertIn("weekly: 70% left", done.stdout)

    def test_a_silent_codex_does_not_hang_the_report(self) -> None:
        mod = load_module()
        mod.TIMEOUT_SECONDS = 1
        with tempfile.TemporaryDirectory() as raw:
            stub = Path(raw) / "codex"
            stub.write_text("#!/bin/sh\nexec sleep 20\n")
            stub.chmod(0o755)
            started = time.monotonic()
            report = mod.collect(("codex",), {"PATH": f"{raw}:/usr/bin:/bin", "ALLOWANCE_NO_DEFAULT_PATHS": "1"})
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(report["codex"], {"status": "unknown", "why": "Codex did not answer in 1 seconds"})

    def test_only_limits_which_readers_run(self) -> None:
        done = self._run("--only", "codex")
        self.assertIn("Codex", done.stdout)
        self.assertNotIn("Claude", done.stdout)
        self.assertNotIn("Google plan", done.stdout)

    def test_readers_never_see_a_provider_key(self) -> None:
        mod = load_module()
        env = mod.clean_environment({"PATH": "/x", "ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "b",
                                     "CODEX_API_KEY": "c", "GEMINI_API_KEY": "d", "GOOGLE_API_KEY": "e",
                                     "XAI_API_KEY": "f", "ANTHROPIC_AUTH_TOKEN": "g",
                                     "CLAUDE_CODE_OAUTH_TOKEN": "h", "HOME": "/h"})
        self.assertEqual(env, {"PATH": "/x", "HOME": "/h"})


if __name__ == "__main__":
    unittest.main()
