"""Dispatch admits exactly four work types and four lanes.

Each pair must build with its checked-in brief and adapter. This suite also
covers the dispatch safeguards.

* every type routes to all four lanes and can be built for each one without
  starting a worker;
* only Security gets the security text and the blind-discovery rule;
* every type is still refused the nine held actions;
* a type with an empty safety level would silently get the security text, so
  each row must set one;
* the types that need to look at a page get a browser on Codex and Claude;
* an unnamed second opinion comes from the family the owner picked;
* the text says only what a worker cannot see for itself: no order to read a file
  that is already in the prompt;
* each type names the few tools and skills that fit its kind of work (owner,
  2026-12-24), every one of them exists on every lane, the rest stays open, and
  one paragraph says what stays off limits.

The in-process builds use the real repository tree, not a fixture, so a row that
validates but cannot dispatch fails here.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "scripts" / "python"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

import dispatch_context_builder as dcb  # noqa: E402
import lane_adapter_registry as adapters  # noqa: E402
import lane_capability_enforcement as lce  # noqa: E402
from held_action_gate import HELD_CATEGORIES  # noqa: E402
from role_context_compiler import compile_role_context  # noqa: E402
from scripts.python.tests.public_checkout import is_withheld  # noqa: E402
from verification_contract import ARCHIVED_CONTRACT_MODES, derive_verification_contract  # noqa: E402

RUNTIME_MAP = ROOT / "shared" / "specialist-runtime-map.tsv"
TOOLKIT = ROOT / "shared" / "dispatch-toolkit.sh"
TYPES = ("light", "build", "media", "security")
LANES = ("codex", "claude", "gemini", "grok")
MODEL_OF = {"codex": "gpt-codex", "claude": "claude", "gemini": "gemini", "grok": "grok"}
EXPECTED = {
    # type: (safety_level, workload class, primary lane, blind rule)
    "light": ("low", "cpu-light", "gemini", False),
    "build": ("medium", "repo-build-test", "codex", False),
    "media": ("medium", "browser-media", "gemini", False),
    "security": ("high", "repo-build-test", "codex", True),
}
SECURITY_TEXT = "## Security toolchain available to this dispatch"
VERDICT_TEXT = "## Verdict discipline"


def runtime_rows() -> dict[str, dict[str, str]]:
    with RUNTIME_MAP.open(encoding="utf-8", newline="") as handle:
        return {r["specialist"]: r for r in csv.DictReader(handle, delimiter="\t")}


def render_toolkit(specialist: str, lane: str = "claude") -> str:
    proc = subprocess.run(
        ["bash", str(TOOLKIT), "coding", lane, "modeless", specialist],
        capture_output=True, text=True, cwd=str(ROOT), timeout=120, check=True,
    )
    return proc.stdout


def staged_packet(directory: Path, specialist: str, lane: str, **extra: str | None) -> Path:
    """A minimal packet for the REAL tree, with a derived verification contract. None drops a field."""
    task_id = f"TASK-2026-12-23-0000-type-{specialist}-{lane}"
    artifact = f"departments/coding/outbox/{task_id}-response.md"
    contract = derive_verification_contract({
        "task_id": task_id, "run_id": "none", "mode": "modeless", "result_type": "normal",
        "to_model": MODEL_OF[lane], "dispatch_kind": "single", "capability": None,
        "expected_gates": [],
    })
    text = json.dumps(contract, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(text.encode("ascii")).hexdigest()
    fields = {
        "id": task_id, "run_id": "none", "mode": "modeless", "to_model": MODEL_OF[lane],
        "specialist": specialist, "source_namespace": "shared",
        "model_override_reason": "Trying every lane in a test, nothing is started.",
        "write_scope": f"[{artifact}]", "return_artifact": artifact,
        "verification_contract": text, "verification_contract_sha256": digest,
        **({"risk": "[]"} if specialist == "build" else {}), **extra,
    }
    path = directory / "packet.md"
    path.write_text(
        "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items() if v is not None)
        + "---\n\nDry build only.\n",
        encoding="utf-8",
    )
    return path


def second_opinion(specialist: str, lane: str) -> dict[str, str]:
    """Security always needs a second opinion from another family (v3 spec section 1)."""
    if specialist != "security":
        return {}
    return {"mandatory_review": "true", "review_triggers": "[blast_radius]",
            "review_model": "gpt-codex" if lane == "claude" else "claude"}


def dry_build(specialist: str, lane: str, **extra: str) -> dict:
    with tempfile.TemporaryDirectory() as raw:
        packet = staged_packet(Path(raw), specialist, lane, **second_opinion(specialist, lane), **extra)
        with mock.patch.dict(dcb.LANE_CLI_PATHS, {lane: Path("/bin/sh")}, clear=True):
            return dcb.build_context(
                ROOT, packet, attempt_id="d-" + "0" * 32, generation=1,
                now=1_800_000_000, nonce="1" * 64, staged=True,
            )


class WorkTypeRowTests(unittest.TestCase):
    def test_each_type_row_exists_and_is_marked(self) -> None:
        rows = runtime_rows()
        for name in TYPES:
            with self.subTest(type=name):
                self.assertIn(name, rows)
                self.assertEqual(rows[name]["source_namespace"], "shared")
                self.assertIn("work-type", rows[name]["tags"])
                self.assertTrue((ROOT / "shared" / "specialists" / f"{name}.md").is_file())

    def test_only_four_work_types_are_admitted(self) -> None:
        with RUNTIME_MAP.open(encoding="utf-8", newline="") as handle:
            self.assertCountEqual(
                [row["specialist"] for row in csv.DictReader(handle, delimiter="\t")], TYPES
            )
        self.assertEqual(dcb.WORK_TYPES, TYPES)
        for path in ("bin/send-task.sh", "scripts/send-task.sh"):
            with self.subTest(path=path):
                self.assertIn("|".join(TYPES) + ") ;;", (ROOT / path).read_text(encoding="utf-8"))

    def test_a_forged_runtime_row_cannot_register_an_extra_work_type(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            table = root / "shared" / RUNTIME_MAP.name
            table.parent.mkdir()
            rows = runtime_rows()
            forged = {**rows["light"], "specialist": "unknown-task"}
            with table.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(forged), delimiter="\t")
                writer.writeheader()
                writer.writerows([*rows.values(), forged])
            self.assertEqual(dcb.dispatcher_workload_class(root, "light"), "cpu-light")
            for lookup in (dcb._runtime_row, dcb.dispatcher_workload_class):
                with self.subTest(lookup=lookup.__name__), self.assertRaisesRegex(
                    dcb.DispatchContextError, "light, build, media or security and omit mode"
                ):
                    lookup(root, "unknown-task")

    def test_unsupported_packets_explain_how_to_resubmit(self) -> None:
        hint = "Use specialist: light, build, media or security and omit mode"
        for name in ("retired-work", "invalid-role", "unknown-task", "none"):
            with self.subTest(name=name), self.assertRaisesRegex(dcb.DispatchContextError, hint):
                dry_build(name, "codex")
        for mode in ARCHIVED_CONTRACT_MODES:
            for name in ("build", "retired-work"):
                with self.subTest(mode=mode, name=name), self.assertRaisesRegex(dcb.DispatchContextError, hint):
                    dry_build(name, "codex", mode=mode)

    def test_a_packet_cannot_add_authority_with_a_card_or_snapshot(self) -> None:
        for field in ("capability", "capability_id", "capability_card_path", "capability_card_sha256",
                      "capability_derived_state", "capability_gates", "capability_snapshot", "capability_state"):
            with self.subTest(field=field), self.assertRaisesRegex(dcb.DispatchContextError, "capability card"):
                dry_build("build", "codex", **{field: "fixture/example"})

    def test_safety_level_is_set_and_matches_the_type(self) -> None:
        rows = runtime_rows()
        for name, (level, _cls, _lane, _blind) in EXPECTED.items():
            with self.subTest(type=name):
                self.assertEqual(rows[name]["safety_level"], level)

    def test_workload_class_matches_the_machine_limits_in_the_design(self) -> None:
        for name, (_level, workload, _lane, _blind) in EXPECTED.items():
            with self.subTest(type=name):
                self.assertEqual(dcb.dispatcher_workload_class(ROOT, name), workload)

    def test_every_type_can_route_to_all_four_lanes(self) -> None:
        rows = runtime_rows()
        for name, (_l, _c, primary, _b) in EXPECTED.items():
            row = rows[name]
            self.assertEqual(row["primary_lane"], primary)
            routed = {row[f"{tier}_lane"] for tier in ("primary", "backup", "escalate", "review")}
            self.assertEqual(routed, set(LANES), name)

    def test_every_lane_has_an_adapter_for_every_type(self) -> None:
        paths = {
            "codex": "model-lanes/gpt-codex/.codex/agents/{}.toml",
            "claude": "model-lanes/claude/.claude/agents/{}.md",
            "gemini": "model-lanes/gemini/.gemini/agents/{}.md",
            "grok": "model-lanes/grok/.grok/agents/{}.yaml",
        }
        for name in TYPES:
            for lane, template in paths.items():
                with self.subTest(type=name, lane=lane):
                    self.assertTrue((ROOT / template.format(name)).is_file())


class WorkTypeReviewerTests(unittest.TestCase):
    """Gemini checks Build (owner, 2026-12-23); Claude checks Media and Security."""

    REVIEWERS = {
        "build": ("gemini", "gemini.neon.high"),
        "media": ("claude", "claude.opus56.high"),
        "security": ("claude", "claude.opus56.high"),
    }

    def test_the_reviewer_column(self) -> None:
        rows = runtime_rows()
        for name, reviewer in self.REVIEWERS.items():
            with self.subTest(type=name):
                self.assertEqual((rows[name]["review_lane"], rows[name]["review_profile"]), reviewer)

    def test_security_on_claude_is_opus_and_never_mythos_by_default(self) -> None:
        row = runtime_rows()["security"]
        self.assertEqual(dcb.packet_profile_id(ROOT, row, "claude", {}), "claude.opus56.high")
        self.assertFalse([v for k, v in row.items() if k.endswith("_profile") and "mythos" in v])

    def _packet(self, specialist: str, author: str, **env: str) -> tuple[int, str]:
        """Run the real wrapper on the real role table; only the dispatcher is a stub."""
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            for sub in ("tools", "shared", "bin"):
                (root / sub).mkdir()
            (root / "body.md").write_text("Exercise the wrapper.\n", encoding="utf-8")
            for name in ("lead-windows.sh", "namespaces.sh", "specialist-runtime-map.tsv"):
                (root / "shared" / name).write_bytes((ROOT / "shared" / name).read_bytes())
            stub = root / "bin/send-task.sh"
            stub.write_text('#!/bin/bash\ncat "$1" > "$PACKET_CAPTURE"\n', encoding="utf-8")
            stub.chmod(0o755)
            capture = root / "packet.md"
            done = subprocess.run(
                ["bash", str(ROOT / "scripts/send-task.sh"), "coding", str(root / "body.md"),
                 specialist, author, "--mode", "modeless"],
                env={**os.environ, "PACKET_CAPTURE": str(capture), "REVIEWS": "none",
                     "REVIEW_TRIGGERS": "[blast_radius]", "VAULT_ROOT": str(root),
                     "MODEL_OVERRIDE_REASON": "Trying every author in a test.", "RISK": "[]", **env},
                capture_output=True, text=True, check=False, timeout=30,
            )
            if not capture.exists():
                return done.returncode, done.stdout + done.stderr
            line = next(l for l in capture.read_text(encoding="utf-8").splitlines()
                        if l.startswith("review_model: "))
            return done.returncode, line.removeprefix("review_model: ")

    def test_an_unnamed_reviewer_comes_from_the_table(self) -> None:
        for name, author, want in (("build", "codex", "gemini"), ("media", "gemini", "claude"),
                                   ("media", "codex", "claude")):
            with self.subTest(type=name, author=author):
                self.assertEqual(self._packet(name, author), (0, want))

    def test_codex_checks_what_claude_wrote(self) -> None:
        for name in ("build", "media"):
            with self.subTest(type=name):
                self.assertEqual(self._packet(name, "claude"), (0, "gpt-codex"))

    def test_security_never_falls_back_to_the_table(self) -> None:
        # It always owes a second opinion, so whoever sends it says who gives it.
        for author in ("codex", "claude"):
            with self.subTest(author=author):
                code, message = self._packet("security", author)
                self.assertEqual(code, 1)
                self.assertIn("a second opinion is required for security work", message)
        self.assertEqual(self._packet("security", "codex", REVIEW_MODEL="claude"), (0, "claude"))

    def test_a_named_reviewer_wins_and_an_unknown_type_is_refused(self) -> None:
        self.assertEqual(self._packet("build", "claude", REVIEW_MODEL="gemini"), (0, "gemini"))
        code, message = self._packet("retired-work", "claude")
        self.assertEqual(code, 1)
        self.assertIn("light, build, media or security and omit mode", message)


class WorkTypeBrowserTests(unittest.TestCase):
    """What the launch planner hands a worker, read from the real adapters."""

    BROWSERS = {"playwright", "chrome-devtools"}

    def _plan(self, name: str, lane: str, absent: set[str] = frozenset()) -> lce.LaneCapabilityPlan:
        adapter = lce.adapter_path_for(repo_root=ROOT, lane=lane, specialist=name)
        projection = lce.load_projection(
            lane=lane, specialist=name, adapter_path=adapter, overlay_path=adapter)
        servers = (set(projection["mcps"]) | self.BROWSERS) - absent
        return lce.plan_lane(
            lane=lane, projection=projection,
            configured_servers={s: {"live_name": s, "tool_namespace": s} for s in servers},
            tool_lookup=lambda tool: tool,
            tool_classes=lce.load_tool_classes(repo_root=ROOT, lane=lane, specialist=name),
        )

    def test_build_media_and_security_get_a_browser_on_codex_and_claude(self) -> None:
        for name in ("build", "media", "security"):
            for lane in ("codex", "claude"):
                with self.subTest(type=name, lane=lane):
                    self.assertLessEqual(self.BROWSERS, set(self._plan(name, lane).authorized_mcps))

    def test_light_does_not(self) -> None:
        for lane in ("codex", "claude"):
            self.assertFalse(self.BROWSERS & set(self._plan("light", lane).authorized_mcps))

    def test_a_missing_browser_never_stops_a_launch(self) -> None:
        for lane in ("codex", "claude"):
            plan = self._plan("build", lane, absent=self.BROWSERS)
            self.assertEqual(set(plan.unhealthy_mcps), self.BROWSERS)


class WorkTypeSafetyTextTests(unittest.TestCase):
    def test_only_security_gets_the_security_text(self) -> None:
        for name in TYPES:
            out = render_toolkit(name)
            with self.subTest(type=name):
                if EXPECTED[name][0] == "high":
                    self.assertIn(SECURITY_TEXT, out)
                    self.assertIn(VERDICT_TEXT, out)
                else:
                    self.assertNotIn(SECURITY_TEXT, out)
                    self.assertNotIn(VERDICT_TEXT, out)

    def test_an_empty_safety_level_would_add_the_security_text(self) -> None:
        # Why every row must set one: a name the map cannot resolve fails open.
        out = render_toolkit("a-type-with-no-row")
        self.assertIn(SECURITY_TEXT, out)

    def test_only_security_carries_the_blind_discovery_rule(self) -> None:
        declared = dcb.blind_discovery_declarations(ROOT)
        for name, (_l, _c, _p, blind) in EXPECTED.items():
            with self.subTest(type=name):
                self.assertIs(declared[name], blind)

    def test_security_is_floored_cold_on_a_blind_target_and_light_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            vault = Path(raw)
            (vault / "Chrono" / "dossiers" / "acme" / "_blind").mkdir(parents=True)
            self.assertEqual(
                dcb.enforce_blind_floor("rich", "acme", "security", vault, repo_root=ROOT), "cold")
            self.assertEqual(
                dcb.enforce_blind_floor("rich", "acme", "light", vault, repo_root=ROOT), "rich")
            self.assertEqual(
                dcb.enforce_blind_floor("rich", "acme", "build", vault, repo_root=ROOT), "rich")


class WorkTypePlainTextTests(unittest.TestCase):
    """In one week 57 jobs went looking for instruction files that were not in their copy."""

    SURFACE = "## Expected Model Lane Tool Surface"
    READ_ORDERS = ("Read that file", "Read your adapter", "Read the canonical role",
                   "lane-capabilities.tsv", "before use", "before relying")
    NOTES = {
        "gpt-codex": "Lane: `gpt-codex`.",
        "claude": "Lane: `claude`.",
        "gemini": "Lane: `gemini`. You can search Google, and make pictures yourself.",
        "grok": "Lane: `grok`. You can search X, and the web except in security work.",
    }

    # Named in the lists and no skill of the squad: servers, a lane's own skill, a heading.
    NO_SQUAD_SKILL = {"playwright", "chrome-devtools", "chrono-research-arsenal", "imagegen"}

    @staticmethod
    def _section(name: str, heading: str) -> str:
        text = (ROOT / "shared" / "specialists" / f"{name}.md").read_text(encoding="utf-8")
        return text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0].strip()

    def test_a_worker_may_choose_and_everything_stays_open(self) -> None:
        for name in TYPES:
            with self.subTest(type=name):
                tools = self._section(name, "Tools available to me")
                self.assertIn("pick what helps, also when the brief does not name it; nothing extra is fine", tools)
                self.assertIn("everything else in your tool list and in the squad's skill folder is open too", tools)
                # Security works blind: its text must not send a worker to look the answer up.
                self.assertEqual("the web" in tools, name != "security")

    def test_each_list_is_short_and_names_only_what_every_lane_can_open(self) -> None:
        for name in TYPES:
            entries = [line for line in self._section(name, "Tools available to me").splitlines()
                       if line.startswith("- ")]
            self.assertTrue(3 <= len(entries) <= 7, (name, len(entries)))
            named = set(re.findall(r"`([a-z0-9]+(?:-[a-z0-9]+)*)`", "\n".join(entries))) - self.NO_SQUAD_SKILL
            self.assertGreaterEqual(len(named), 4, name)
            for skill in named:
                for home in (".claude/skills", ".agents/skills"):
                    with self.subTest(type=name, skill=skill, home=home):
                        self.assertTrue((ROOT / home / skill / "SKILL.md").is_file())

    def test_only_codex_is_sent_to_the_browser_servers(self) -> None:
        # Claude's two are attached to the owner's signed-in Chrome, and Grok reads Claude's list.
        for name in TYPES:
            entries = [line for line in self._section(name, "Tools available to me").splitlines()
                       if line.startswith("- ") and "`playwright`" in line]
            self.assertEqual(len(entries), 1 if name in ("build", "media") else 0, name)
            for line in entries:
                with self.subTest(type=name):
                    self.assertIn("Codex: only the servers `playwright` and `chrome-devtools`", line)
                    self.assertIn("ther lanes: from the shell in a fresh profile, `playwright screenshot "
                                  "--channel chrome", line)
                    path = lce.adapter_path_for(repo_root=ROOT, lane="codex", specialist=name)
                    projection = lce.load_projection(
                        lane="codex", specialist=name, overlay_path=path, adapter_path=path)
                    for server in ("playwright", "chrome-devtools"):
                        self.assertIn(server, projection["mcps"])
                    self.assertNotIn("9222", path.read_text(encoding="utf-8"))

    def test_codex_browser_configuration_cannot_use_the_owner_profile(self) -> None:
        config = ROOT / "model-lanes/gpt-codex/.codex/config.toml"
        if is_withheld(config):
            self.skipTest("the Codex lane config is private")
        with config.open("rb") as handle:
            servers = tomllib.load(handle)["mcp_servers"]
        for server in ("playwright", "chrome-devtools"):
            self.assertNotIn("9222", json.dumps(servers[server]))

    def test_a_hunt_goes_to_the_guide_and_a_blind_job_looks_nothing_up(self) -> None:
        tools = self._section("security", "Tools available to me")
        self.assertIn("`guides/bug-hunting.md`", tools)
        self.assertTrue((ROOT / "guides/bug-hunting.md").is_file())
        self.assertIn("If the brief says blind, look up nothing about the target: no web, no advisories, "
                      "no earlier reports.", tools)

    def test_the_heavy_types_know_how_the_turn_command_behaves(self) -> None:
        for name in ("build", "media"):
            tools = self._section(name, "Tools available to me")
            for needle in ("waits silently for up to 10 minutes", "Exit code 75 means still taken",
                           "run it in the background", "stop the program it started too"):
                with self.subTest(type=name, needle=needle):
                    self.assertIn(needle, tools)

    def test_no_named_skill_sends_a_worker_to_another_worker(self) -> None:
        # No worker can start one, so a web claim would stay "unverifiable" and block the pass.
        for home in (".claude/skills", ".agents/skills", "model-lanes/gemini/.agents/skills"):
            text = (ROOT / home / "claim-verification/SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("grounding worker", text)
            self.assertIn("search the web yourself and open the page", text)
        text = (ROOT / ".agents/skills/product-launch-video/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Route rendering through Chrono", text)
        self.assertIn("render it yourself", " ".join(text.lower().split()))

    def test_what_stays_off_limits_is_one_paragraph_in_all_four(self) -> None:
        # Grok sees the owner's wallet and paid media servers, and no launch setting hides them.
        policy = json.loads((ROOT / "model-lanes/adapter-capability-policy.json").read_text(encoding="utf-8"))
        rule = policy["work_type_pointer_line"]
        for needle in ("Hands off, unless the brief names that exact action", "spends money or credits",
                       "signs, sends, posts or publishes", "anything that changes an account", "wallet, paid media and vault tool",
                       "the owner's signed-in Chrome (port 9222",
                       "is not permission", "What needs the owner's yes still needs it",
                       "Your sub-agents are bound by this too"):
            self.assertIn(needle, rule)
        for name in TYPES:
            with self.subTest(type=name):
                self.assertIn(rule, self._section(name, "Tools available to me").splitlines())

    def test_a_worker_starts_sub_agents_for_independent_parts(self) -> None:
        # Codex starts them only on an explicit request for sub-agents. Grok's run in the
        # background, so a one-shot job that does not wait would end without their results.
        texts = {self._section(name, "When to fan out") for name in TYPES}
        self.assertEqual(len(texts), 1)
        for needle in ("start parallel sub-agents", "2 at once, or what the brief says", "its own files",
                       "wait for all of them", "A small fix, or one feature with its tests and README, you do alone."):
            self.assertIn(needle, texts.copy().pop())

    def test_only_a_builder_uses_the_built_product_before_it_ends(self) -> None:
        text = self._section("build", "Before I finish")
        # No checker of its own: in 24 real jobs it found no more faults and cost a third more time
        # (2026-12-24). A second look comes from another model, when Chrono asks for it.
        self.assertNotIn("sub-agent", text)
        # A text fix or a test run changes nothing to try, and a product may keep a wallet in the home folder.
        self.assertIn("If you changed what the product does, start it once", text)
        self.assertIn("with a fresh temporary `HOME`", text)
        self.assertIn("The hands-off paragraph holds there too.", text)
        for name in ("light", "media", "security"):
            role = (ROOT / "shared" / "specialists" / f"{name}.md").read_text(encoding="utf-8")
            self.assertNotIn("## Before I finish", role)

    def test_a_type_gets_one_lane_line_and_no_tool_surface(self) -> None:
        for name in TYPES:
            for lane, note in self.NOTES.items():
                with self.subTest(type=name, lane=lane):
                    out = render_toolkit(name, lane)
                    self.assertNotIn(self.SURFACE, out)
                    self.assertIn(note, out.splitlines())

    def test_inventory_verifier_gets_a_lane_surface_without_a_type(self) -> None:
        for lane in self.NOTES:
            with self.subTest(lane=lane):
                out = render_toolkit("", lane)
                self.assertIn(self.SURFACE, out)
                self.assertIn(f"Lane: `{lane}`.", out.splitlines())

    def test_no_adapter_of_a_type_orders_a_read(self) -> None:
        for name in TYPES:
            for lane in MODEL_OF.values():
                text = adapters._target(ROOT, lane, name).read_text(encoding="utf-8")
                if lane == "grok":
                    text += (ROOT / "model-lanes/grok/.grok/prompts" / f"{name}.md").read_text(encoding="utf-8")
                for order in self.READ_ORDERS:
                    with self.subTest(type=name, lane=lane, order=order):
                        self.assertNotIn(order, text)

    def test_the_program_writes_exactly_the_adapters_of_the_types(self) -> None:
        for name in TYPES:
            for lane in MODEL_OF.values():
                with self.subTest(type=name, lane=lane):
                    self.assertEqual(adapters.render_adapter(ROOT, lane, name).encode("utf-8"),
                                     adapters._target(ROOT, lane, name).read_bytes())

    def _roots_block(self, name: str, lane: str, **extra: str) -> tuple[str, dict]:
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw).resolve() / "client"
            for args in (["init", "-q", "-b", "main", str(work)],
                         ["-C", str(work), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                          "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", "base"]):
                subprocess.run(["git", *args], check=True, capture_output=True)
            context = dry_build(name, lane, work_repo=str(work), **extra)
        return context["task_prompt"].split("\n## Repository roots\n", 1)[1], context

    def test_a_job_elsewhere_already_holds_role_adapter_and_packet(self) -> None:
        for name in TYPES:
            for lane in LANES:
                with self.subTest(type=name, lane=lane):
                    block, context = self._roots_block(name, lane)
                    self.assertNotIn("Read the canonical role", block)
                    self.assertIn("Squad configuration and mailbox source", block)
                    self.assertIn("Dry build only.", context["task_prompt"])
                    # The supervisor pastes these two in front of the task.
                    authority = context["authority"]
                    role = compile_role_context(
                        Path(authority["canonical_role_path"]), Path(authority["lane_overlay_path"]),
                        specialist=name, lane=lane).prompt
                    self.assertIn(f"specialist: {name}\n", role)
                    self.assertIn("END SPECIALIST CAPABILITY PROJECTION", role)

    def test_an_external_repository_cannot_restore_a_retired_role(self) -> None:
        with self.assertRaisesRegex(dcb.DispatchContextError, "light, build, media or security"):
            self._roots_block("retired-work", "codex", source_namespace="coding")


class WorkTypeDryBuildTests(unittest.TestCase):
    """Build the trusted launch context for every type on every lane, in memory."""

    def _check(self, name: str) -> None:
        for lane in LANES:
            with self.subTest(type=name, lane=lane):
                context = dry_build(name, lane)
                authority = context["authority"]
                self.assertEqual(authority["lane"], lane)
                self.assertEqual(authority["specialist"], name)
                self.assertEqual(authority["workload_class"], EXPECTED[name][1])
                self.assertEqual(authority["mode_profile"], "modeless")
                self.assertEqual(authority["budgets"]["timeout_seconds"], 7200 if name == "security" else 5400)
                for key, path in (
                    ("canonical_role", ROOT / "shared" / "specialists" / f"{name}.md"),
                    ("lane_overlay", adapters._target(ROOT, MODEL_OF[lane], name)),
                ):
                    self.assertEqual(Path(authority[f"{key}_path"]), path)
                    self.assertEqual(authority[f"{key}_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                # The nine held actions are refused for every type on every lane.
                self.assertEqual(set(authority["operator_gates"]), set(HELD_CATEGORIES))
                self.assertEqual(len(HELD_CATEGORIES), 9)
                self.assertFalse(set(authority["action_scope"]) & set(HELD_CATEGORIES))
                self.assertIn(f"shared/specialists/{name}.md", authority["read_scope"])

    def test_light_builds_on_every_lane(self) -> None:
        self._check("light")

    def test_build_builds_on_every_lane(self) -> None:
        self._check("build")

    def test_media_builds_on_every_lane(self) -> None:
        self._check("media")

    def test_security_builds_on_every_lane(self) -> None:
        self._check("security")


def plain_packet(directory: Path, specialist: str, lane: str) -> Path:
    """A hand-written packet as Chrono's wrapper writes it, before the contract is added."""
    task_id = f"TASK-2026-12-23-0000-dry-{specialist}-{lane}"
    artifact = f"departments/coding/outbox/{task_id}-response.md"
    primary = EXPECTED[specialist][2]
    reason = "" if lane == primary else "model_override_reason: Trying every lane in a dry run.\n"
    risk = "risk: []\n" if specialist == "build" else ""
    review = second_opinion(specialist, lane) or {
        "mandatory_review": "false", "review_triggers": "[]", "review_model": "none"}
    path = directory / "packet.md"
    path.write_text(
        f"---\nid: {task_id}\nrun_id: none\nfrom: chrono\nmode: modeless\nphase: none\ntype: TASK\n"
        f"priority: normal\nstatus: new\nwrite_scope: [{artifact}]\nauthorized_delete_paths: []\n"
        f"reviews: none\nreturn_artifact: {artifact}\ncompatibility_namespace: coding\n"
        f"specialist: {specialist}\nto_model: {MODEL_OF[lane]}\n{reason}{risk}source_namespace: shared\n"
        f"review_model: {review['review_model']}\nmandatory_review: {review['mandatory_review']}\n"
        f"review_triggers: {review['review_triggers']}\nparallel_safe: false\n"
        "direct_lane_work_allowed: false\noperator_approved: true\n---\n\nDry run only.\n",
        encoding="utf-8",
    )
    return path


class WorkTypeSendTaskDryRunTests(unittest.TestCase):
    """The real wrapper, with --dry-run: nothing is registered, copied or launched."""

    def test_simple_wrapper_preflights_every_type(self) -> None:
        """Exercise toolkit assembly even in an export with no registry or installed CLIs."""
        from scripts.python.tests.ci_host_independence import hermetic_lane_cli_environment
        from scripts.python.tests.dispatch_checkout import normal_checkout_root

        root = normal_checkout_root(ROOT)
        with tempfile.TemporaryDirectory() as raw:
            body = Path(raw) / "brief.md"
            body.write_text("Check the example in this checkout. Dry run only.\n", encoding="utf-8")
            env = hermetic_lane_cli_environment(self, LANES, base={
                "PATH": os.environ["PATH"], "HOME": raw, "TMPDIR": raw,
                "VAULT_ROOT": str(root), "SQUAD_BASE_BRANCH": "main",
                "PYTHONDONTWRITEBYTECODE": "1", "REVIEWS": "none",
            })
            for name in TYPES:
                with self.subTest(type=name):
                    fields = {}
                    if name == "build":
                        fields["RISK"] = "[]"
                    if name == "security":
                        fields.update(REVIEW_TRIGGERS="[blast_radius]", REVIEW_MODEL="claude")
                    result = subprocess.run(
                        ["bash", "scripts/send-task.sh", "coding", str(body), name, "--dry-run"],
                        cwd=root, env={**env, **fields}, text=True, capture_output=True, timeout=100,
                    )
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 2, output)
                    self.assertIn(f"Work type: {name}", output)
                    self.assertIn("[DRY RUN] launch preflight PASSED", output)
                    self.assertNotIn("Traceback", output)

    @unittest.skipUnless(
        all(Path(p).is_file() for p in dcb.LANE_CLI_PATHS.values()),
        "needs the four lane CLIs installed on this host",
    )
    def _run(self, name: str) -> None:
        from scripts.python.tests.dispatch_checkout import normal_checkout_root

        root = normal_checkout_root(ROOT)
        for lane in LANES:
            with self.subTest(type=name, lane=lane), tempfile.TemporaryDirectory() as raw:
                result = subprocess.run(
                    ["bash", str(root / "bin" / "send-task.sh"),
                     str(plain_packet(Path(raw), name, lane)), "--dry-run"],
                    env={**os.environ, "VAULT_ROOT": str(root), "SQUAD_BASE_BRANCH": "main",
                         "PYTHONDONTWRITEBYTECODE": "1"},
                    capture_output=True, text=True, timeout=100,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("launch preflight PASSED", result.stdout + result.stderr)

    def test_light_dry_run(self) -> None:
        self._run("light")

    def test_build_dry_run(self) -> None:
        self._run("build")

    def test_media_dry_run(self) -> None:
        self._run("media")

    def test_security_dry_run(self) -> None:
        self._run("security")


if __name__ == "__main__":
    unittest.main()
