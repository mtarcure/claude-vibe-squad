"""The private repo's Squad Validate workflow runs on pushes and pull requests
and by hand, not on a daily timer.

Measured 2026-12-23: the daily run re-tested the commit GitHub already held
(6455579, 2026-11-05, 71 commits behind the squad's own main) and had failed
every day since 2026-10-28, and its self-hosted "Nightly and manual full tests"
job waited 24 hours for a runner that does not exist and was cancelled each
time. A timer cannot find anything a push does not, so it is off; the push and
pull-request triggers, the manual trigger and every job are unchanged.
"""
import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "squad-validate.yml"


class PublicValidationTests(unittest.TestCase):
    def test_public_workflow_exercises_work_type_validation_and_hook(self) -> None:
        text = WORKFLOW.with_name("public-validate.yml").read_text(encoding="utf-8")
        self.assertIn("bin/validate-specialists.sh", text)
        self.assertIn(".git/hooks/pre-commit", text)


@unittest.skipUnless(WORKFLOW.exists(), "the private workflow is not published")
class SquadValidateTriggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.on_block = re.search(r'^"on":\n((?:  .*\n|\n)+)', self.text, re.M).group(1)

    def test_no_daily_schedule(self) -> None:
        self.assertNotIn("schedule:", self.on_block)
        self.assertNotIn("cron:", self.text)

    def test_push_pull_request_and_manual_triggers_remain(self) -> None:
        for trigger in ("push:", "pull_request:", "workflow_dispatch:"):
            self.assertIn(trigger, self.on_block)

    def test_the_full_suite_job_is_manual_only(self) -> None:
        job = self.text.split("  test-full:", 1)[1].split("\n  dispatch-safety-checks:", 1)[0]
        self.assertIn("github.event_name == 'workflow_dispatch'", job)
        self.assertNotIn("schedule", job)

    def test_every_job_is_still_there(self) -> None:
        for name in ("one-fact-one-home", "validate-capabilities", "validate-specialists",
                     "shellcheck", "test-fast", "test-full", "dispatch-safety-checks",
                     "moat-boundary"):
            self.assertIn(f"  {name}:", self.text)


if __name__ == "__main__":
    unittest.main()
