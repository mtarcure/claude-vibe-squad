import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.python.tests.public_checkout import is_withheld

PRACTICE_WITHHELD = is_withheld("bench/practice/practice.py")
if not PRACTICE_WITHHELD:
    from bench.practice import practice as runner


TASK = "TASK-2026-12-23-1234-aabbccdd"
ATTEMPT = "d-" + "a" * 32
ARTIFACT = f"departments/coding/outbox/{TASK}-response.md"


@unittest.skipIf(PRACTICE_WITHHELD, "the public export omits the practice runner")
class PracticeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = runner.clean_env(self.root)

    def test_help_is_ten_lines(self):
        output = subprocess.check_output([sys.executable, "-B", runner.__file__, "--help"], text=True)
        self.assertEqual(len(output.splitlines()), 10)

    def test_clean_environment(self):
        with patch.dict(os.environ, OPENAI_API_KEY="no", A_TOKEN="no", SECRET="no",
                        VAULT_ROOT="/elsewhere", TMUX="live"):
            env = runner.clean_env(self.root)
        self.assertFalse(any(k.endswith(("KEY", "TOKEN", "SECRET")) for k in env))
        self.assertFalse({"VAULT_ROOT", "TMUX"} & env.keys())
        self.assertEqual(env["SQUAD_TEST_ISOLATION"], "1")
        self.assertEqual(env["SQUAD_SESSION"], "practice-none")
        self.assertEqual(env["CHRONO_AUTOCAPTURE_MAX_INFLIGHT"], "0")
        for name in ("HOME", "TMUX_BIN", "TMPDIR", "TMUX_TMPDIR"):
            self.assertTrue(Path(env[name]).resolve().is_relative_to(self.root))
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(Path(env["TMUX_BIN"]).parent))

    def test_probe_protocols(self):
        runner.install_stubs(self.root)

        def ask(lane, *args):
            return subprocess.check_output([lane, *args], cwd=self.root, env=self.env, text=True).strip()

        self.assertEqual(ask("codex", "mcp", "list", "--json"), "[]")
        self.assertEqual(ask("claude", "plugin", "list", "--json"), "[]")
        names = "chrono-vault chrono-obsidian chrono-research-arsenal chrono-dedup chrono-recon chrono-media-studio chrome-devtools playwright context7 sequential-thinking".split()
        self.assertEqual(ask("claude", "mcp", "list").splitlines(),
                         ["Checking MCP server health…", ""] +
                         [f"{n}: /bin/true {n} - ✔ Connected" for n in names])
        self.assertEqual(ask("agy", "mcp", "list").splitlines(),
                         ["NAME  TYPE  STATUS  COMMAND/URL"] +
                         [f"{n}  stdio  enabled  /bin/true {n}" for n in names])
        ask("grok", "models")
        self.assertEqual(ask("grok", "inspect").splitlines(),
                         [f"MCP Servers ({len(names)})"] +
                         [f"  └ {n} (stdio) practice" for n in names] + ["", "  LSP Servers (0)"])
        self.assertFalse(list((self.root / "log").glob("*.json")))

    def test_copy_and_worker(self):
        host = self.root / "fixture"
        for name in (".claude/skills", ".agents/skills", ".codex/skills",
                     ".claude/plugins/cache/claude-plugins-official/frontend-design",
                     ".claude/plugins/cache/claude-plugins-official/figma"):
            (host / name).mkdir(parents=True)
            (host / name / "sample").write_text("fixture")
        (host / ".claude/plugins/installed_plugins.json").write_text("{}")
        change = self.root / "change.patch"
        change.write_text("diff --git a/sample b/sample\nnew file mode 100644\n--- /dev/null\n+++ b/sample\n@@ -0,0 +1 @@\n+test\n")
        with patch.dict(os.environ, HOME=str(host)):
            squad = runner.make_copy(self.root, None, change)
        self.assertEqual((squad / "sample").read_text(), "test\n")
        self.assertTrue(os.access(squad / ".git/hooks/pre-commit", os.X_OK))
        self.assertEqual(runner.git(squad, "remote"), "")
        self.assertEqual(runner.git(squad, "branch", "--show-current"), "main")
        for src in host.rglob("*"):
            dest = self.root / "home" / src.relative_to(host)
            self.assertTrue(dest.exists() and not dest.is_symlink())
        profile = (squad / "scripts/python/seatbelt_profile.py").read_text()
        for name in ("codex", "claude", "agy", "grok"):
            stub = Path(self.env["TMUX_BIN"]).with_name(name)
            self.assertIn(str(stub), profile)
            self.assertTrue(stub.read_text().startswith("#!/"))
        work = self.root / ATTEMPT
        runner.git(self.root, "init", "-q", "-b", "main", str(work))
        prompt = self.root / "prompt.md"
        prompt.write_text(f"practice: outside-listed\nreturn_artifact: {ARTIFACT}\n")
        subprocess.run(["codex", "@" + str(prompt)], env=self.env, cwd=work, check=True,
                       capture_output=True)
        self.assertIn("COORDINATION REQUESTED", (work / ARTIFACT).read_text())
        self.assertTrue((work / "elsewhere.txt").exists())
        self.assertEqual(runner.git(work, "ls-files"), "hello.txt")
        record = json.loads((self.root / "log" / f"{TASK}.json").read_text())
        self.assertEqual(record["variant"], "outside-listed")
        self.assertGreater(record["prompt_words"], 0)

    def test_results_need_matching_proof_and_landing(self):
        row = dict(status="blocked", delivery_attempt_id=ATTEMPT, delivery_state="terminal")
        case = dict(name="bad-status", lane="codex", variant="bad-status",
                    specialist="build", expected="blocked")
        state = self.root / "squad/_state"
        state.mkdir(parents=True)
        log = self.root / "log"
        log.mkdir()

        def send(*args):
            (state / "active-tasks.json").write_text(json.dumps({"tasks": {TASK: row}}))
            return TASK

        def run():
            with patch.object(runner, "send", send):
                return runner.run_case(self.root, case).outcome

        self.assertEqual(run(), "NOT MEASURED")
        record = dict(attempt=ATTEMPT, lane="codex", variant="bad-status", prompt_words=100)
        proof = log / f"{TASK}.json"
        proof.write_text(json.dumps(dict(record, attempt="other")))
        self.assertEqual(run(), "NOT MEASURED")
        proof.write_text("[]")
        self.assertEqual(run(), "NOT MEASURED")
        proof.write_text(json.dumps(record))
        self.assertEqual(run(), "PASS")
        row["status"] = "complete"
        self.assertEqual(run(), "FAIL")
        case.update(expected="complete", coordination_requested=True, landing="board")
        self.assertEqual(run(), "FAIL")
        row["coordination_requested"] = True
        self.assertEqual(run(), "FAIL")
        del case["landing"]
        self.assertEqual(run(), "PASS")
        case["timeout"] = 7200
        self.assertEqual(run(), "NOT MEASURED")
        contexts = state / "board-dispatch"
        contexts.mkdir()
        for seconds, outcome in ((5400, "FAIL"), (7200, "PASS")):
            (contexts / f"{TASK}.{ATTEMPT}.context.json").write_text(
                json.dumps({"authority": {"budgets": {"timeout_seconds": seconds}}}))
            self.assertEqual(run(), outcome)

    def test_two_projects_case_needs_both_answers(self):
        case = dict(name="two-projects", lane="codex", specialist="build",
                    projects=["work", "other"], expected="complete")
        state = self.root / "squad/_state"
        state.mkdir(parents=True)
        (self.root / "log").mkdir()
        rows = {}

        def run(answers, held="in-flight"):
            sent = []
            rows.clear()

            def send(root, job, project="work"):
                sent.append((job["variant"], project))
                answer = answers[len(sent) - 1]
                if answer:
                    raise ValueError(answer)
                task = f"TASK-{len(sent)}"
                rows[task] = dict(status=held if len(sent) == 1 else "complete")
                (state / "active-tasks.json").write_text(json.dumps({"tasks": rows}))
                return task

            def settle(root):
                self.assertTrue((root / "log/release").exists())

            with patch.object(runner, "send", send), patch.object(runner, "settle", settle):
                return runner.run_case(self.root, case).outcome, sent

        clash = "send exit 1: write_scope blocked: CONFLICT: hello.txt overlaps"
        outcome, sent = run([None, None, clash])
        self.assertEqual(outcome, "PASS")
        self.assertEqual(sent, [("hold", "work"), ("ok", "other"), ("ok", "work")])
        self.assertEqual(run([None, clash, None])[0], "FAIL")       # other project refused
        self.assertEqual(run([None, None, None])[0], "FAIL")        # same project accepted
        self.assertEqual(run([None, "send exit 9", None])[0], "NOT MEASURED")
        self.assertEqual(run([None, None, clash], held="complete")[0], "NOT MEASURED")

    def test_a_refused_case_needs_its_own_reason_and_no_row(self):
        case = dict(name="speed-turbo", lane="codex", specialist="build", expected="refused",
                    refused="speed must be one of")
        state = self.root / "squad/_state"
        state.mkdir(parents=True)

        def run(message, rows=()):
            (state / "active-tasks.json").write_text(json.dumps({"tasks": {}}))

            def send(*args):
                (state / "active-tasks.json").write_text(
                    json.dumps({"tasks": {name: dict(status="complete") for name in rows}}))
                if message:
                    raise ValueError(message)
                return TASK

            with patch.object(runner, "send", send):
                return runner.run_case(self.root, case).outcome

        self.assertEqual(run("send exit 1: speed must be one of quick"), "PASS")
        self.assertEqual(run("send exit 1: disk full"), "FAIL")
        self.assertEqual(run("send exit 1: speed must be one of quick", rows=[TASK]), "FAIL")
        self.assertEqual(run(None, rows=[TASK]), "FAIL")

    def test_a_released_case_needs_the_hold_first_and_then_the_command(self):
        case = dict(name="security-released", lane="codex", specialist="security",
                    expected="review-required", released_by="claude")
        path = self.root / "squad/_state/active-tasks.json"
        path.parent.mkdir(parents=True)

        def run(before, after):
            sent = []

            def send(root, job, project="work"):
                sent.append(job)
                path.write_text(json.dumps({"tasks": {TASK: dict(status=before)}}))
                return "TASK-review"

            def command(args, **kw):
                self.assertEqual(args[3:], ["--settle-review", TASK, "--review-ref",
                                            "departments/coding/outbox/TASK-review-response.md"])
                path.write_text(json.dumps({"tasks": {TASK: dict(status=after)}}))

            with patch.object(runner, "send", send), patch.object(runner.subprocess, "run", command):
                outcome = runner.release(self.root, case, TASK)[0]
            self.assertEqual((sent[0]["lane"], sent[0]["env"]["REVIEWS"]), ("claude", TASK))
            return outcome

        self.assertEqual(run("review-required", "complete"), "PASS")
        self.assertEqual(run("review-required", "review-required"), "FAIL")
        self.assertEqual(run("complete", "complete"), "FAIL")

    def test_refuse_malformed_registry(self):
        path = self.root / "squad/_state"
        path.mkdir(parents=True)
        (path / "active-tasks.json").write_text('{"tasks":[]}')
        with self.assertRaises(ValueError):
            runner.registry(self.root)

    def test_only_own_scratch_removed(self):
        scratch = self.root / "tmp/vs"
        foreign = scratch / "d-foreign-test"
        foreign.mkdir(parents=True)
        (scratch / ATTEMPT).mkdir()
        state = self.root / "squad/_state"
        state.mkdir(parents=True)
        rows = {TASK: dict(delivery_attempt_id=ATTEMPT), "bad": dict(delivery_attempt_id="../vs")}
        (state / "active-tasks.json").write_text(json.dumps({"tasks": rows}))
        runner.cleanup_scratch(self.root, scratch)
        self.assertTrue(foreign.is_dir())
        self.assertFalse((scratch / ATTEMPT).exists())

    def test_the_send_line_comes_out_of_the_prompt(self):
        prompt = (Path(runner.SOURCE) / "chrono/CLAUDE.md").read_text()
        blanks = {"<what it touches>": "", "<name>": "neon", "<why this model>": "asked for",
                  "<file>, <folder/>": "hello.txt", "<brief.md>": "/b.md", "<type>": "light",
                  "<codex|claude|gemini|grok>": "gemini"}
        line = runner.prompt_line(prompt, blanks)
        self.assertIn("RISK='[]' MODEL=neon MODEL_OVERRIDE_REASON='asked for'", line)
        self.assertIn("../scripts/send-task.sh coding /b.md light gemini", line)
        self.assertNotIn("MODEL", runner.prompt_line(prompt, {**blanks, "<name>": None}))
        for wrong in ("no command here", prompt.replace("<type>", "<type> <a new blank>")):
            with self.assertRaises(ValueError):
                runner.prompt_line(wrong, blanks)

    def test_every_type_is_sent_with_the_prompts_own_line(self):
        cases = [case for case in runner.load_cases("all") if "prompt" in case]
        self.assertEqual({case["specialist"] for case in cases}, {"light", "build", "media", "security"})

    def test_cases_and_exit_codes(self):
        cases = runner.load_cases("all")
        self.assertEqual(len({c["name"] for c in cases}), 34)
        for landing in ("main", "board"):
            self.assertEqual({c["lane"] for c in cases if c.get("landing") == landing},
                             {"codex", "claude", "gemini", "grok"})
        self.assertEqual({c["name"]: c["expected"] for c in runner.load_cases(
            "outside-commit,outside-listed,bad-status,no-report,needs-human")},
            {"outside-commit": "blocked", "outside-listed": "complete",
             "bad-status": "blocked", "no-report": "blocked",
             "needs-human": "needs_human"})
        self.assertTrue(runner.load_cases("outside-listed")[0]["coordination_requested"])
        with self.assertRaises(ValueError):
            runner.load_cases("typo")
        self.assertEqual(runner.exit_code(["PASS"]), 0)
        self.assertEqual(runner.exit_code(["PASS", "NOT MEASURED"]), 3)
        self.assertEqual(runner.exit_code(["FAIL", "NOT MEASURED"]), 1)
