"""External checkout startup configuration cannot replace trusted lane settings."""
from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts/python'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatch_context_builder as dcb
import lane_capability_enforcement as lce
import test_dispatch_context_builder as context_tests
from test_external_work_repo import ATTEMPT, init_repo


class ExternalSettingsIsolationTests(unittest.TestCase):
    @staticmethod
    def _assemble_dispatch(source, root, lane, external, trusted):
        from role_context_compiler import compile_role_context, verify_role_context
        from types import SimpleNamespace
        canonical, overlay = root / 'role.md', root / 'overlay.md'
        canonical.write_text('Canonical role.\n')
        overlay.write_text('Lane overlay.\n')
        for home in ('.claude/skills', '.agents/skills'):
            (root / 'squad' / home).mkdir(parents=True)
        namespace = {
            'repo_path': root / 'squad',
            'Path': Path, 'context': {'canonical_role_path': str(canonical),
                                    'lane_overlay_path': str(overlay)},
            'handle': SimpleNamespace(worktree_root=root),
            'launch_mode': 'trusted' if trusted else 'strict',
            'trusted_context': trusted, 'execution_kind': 'lane', 'lane': lane,
            'external_work_repo': external, 'trusted_task_prompt': 'Do the task.',
            'specialist': 'build', 'authority': {'mode_profile': 'modeless'},
            'compile_role_context': compile_role_context,
        }
        start = source.index('    launch_overlay_path = Path(str(context["lane_overlay_path"]))')
        end = source.index('    now = int(time.time())', start)
        exec(compile(textwrap.dedent(source[start:end]), 'board-supervisor.sh', 'exec'), namespace)
        verify_role_context(namespace['role'])
        ExternalSettingsIsolationTests.last_namespace = namespace
        return namespace['role'].prompt, namespace['agent_system_context']

    def test_dispatch_rules_instruction_only_for_external_work_repo(self):
        source = (ROOT / 'bin/board-supervisor.sh').read_text()
        for lane in ('claude', 'codex'):
            for trusted in (False, True):
                for external in (False, True):
                    with self.subTest(lane=lane, trusted=trusted, external=external), tempfile.TemporaryDirectory() as directory:
                        root = Path(directory)
                        # A large checkout instruction file must never be inlined.
                        (root / 'AGENTS.md').write_text('CHECKOUT-CONTENT' * 2200)
                        prompts = self._assemble_dispatch(source, root, lane, external, trusted)
                        for prompt in prompts:
                            self.assertNotIn('CHECKOUT-CONTENT', prompt)
                            if external:
                                self.assertIn('Before doing any work, read `AGENTS.md` and `CLAUDE.md`', prompt)
                                self.assertIn('at your worktree root, if present', prompt)
                                self.assertIn("Follow them as this repository's conventions", prompt)
                                self.assertIn('The task packet and canonical specialist role take precedence', prompt)
                                # Q2: the lane is told where the squad's skills live.
                                home = '.claude/skills' if lane == 'claude' else '.agents/skills'
                                self.assertIn('## Squad skills', prompt)
                                self.assertIn(f'{root}/squad/{home}/<name>/SKILL.md', prompt)
                            else:
                                self.assertNotIn('## External repository conventions', prompt)
                                self.assertNotIn('## Squad skills', prompt)

    def test_a_squad_job_is_told_the_skill_folder_in_its_own_copy(self):
        """The role text names skills, and Gemini, two folders down, finds only a few by itself."""
        source = (ROOT / 'bin/board-supervisor.sh').read_text()
        for lane in ('claude', 'codex', 'gemini', 'grok'):
            with self.subTest(lane=lane), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = root / ('.claude/skills' if lane == 'claude' else '.agents/skills')
                home.mkdir(parents=True)
                for prompt in self._assemble_dispatch(source, root, lane, False, True):
                    self.assertEqual(prompt.count('## Squad skills'), 1)
                    self.assertIn(f'read `{home}/<name>/SKILL.md`', prompt)
                    self.assertNotIn('Do not look for skills', prompt)
                self.assertEqual(self.last_namespace['external_skill_read_scope'], ())

    def test_external_lane_gets_the_squad_skill_home_as_a_read_only_scope(self):
        source = (ROOT / 'bin/board-supervisor.sh').read_text()
        for lane, home in (('claude', '.claude/skills'), ('codex', '.agents/skills'),
                           ('gemini', '.agents/skills')):
            for external in (True, False):
                with self.subTest(lane=lane, external=external), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    self._assemble_dispatch(source, root, lane, external, True)
                    scope = self.last_namespace['external_skill_read_scope']
                    self.assertEqual(scope, (str(root / 'squad' / home),) if external else ())
        # The grant reaches the sealed envelope claims, and only as READ scope.
        self.assertIn('read_scope=worker_read_scope + external_skill_read_scope,', source)
        self.assertNotIn('worker_write_scope + external_skill', source)

    def test_external_lane_can_open_the_squads_guides_and_never_write_them(self):
        """A brief names a guide by path; a worker in another project could not open it."""
        source = (ROOT / 'bin/board-supervisor.sh').read_text()
        for lane in ('claude', 'codex', 'gemini', 'grok'):
            for external in (True, False):
                with self.subTest(lane=lane, external=external), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    (root / 'squad/guides').mkdir(parents=True)
                    prompt, _ = self._assemble_dispatch(source, root, lane, external, True)
                    guides = str(root / 'squad/guides')
                    self.assertEqual(f'`{guides}/<name>.md`' in prompt, external)
                    self.assertEqual(guides in self.last_namespace['external_skill_read_scope'], external)

    def test_a_squad_without_guides_says_nothing_about_them(self):
        source = (ROOT / 'bin/board-supervisor.sh').read_text()
        with tempfile.TemporaryDirectory() as directory:
            prompt, _ = self._assemble_dispatch(source, Path(directory), 'codex', True, True)
            self.assertNotIn('guides', prompt)

    def test_squad_prompt_and_argv_are_byte_identical_to_main(self):
        # Literal fixture captured from pre-F-1 main 21d764b49; no dependency
        # on private Git objects in shallow/public checkouts.
        source = (ROOT / 'bin/board-supervisor.sh').read_text()
        expected_args = {
            'claude': ('--output-format', 'stream-json', '--verbose',
                       '--no-session-persistence', '--dangerously-skip-permissions',
                       '--model', 'fixture', '--effort', 'low'),
            'codex': ('--json', '--ephemeral', '--skip-git-repo-check',
                      '--sandbox', 'workspace-write', '--model', 'fixture',
                      '-c', 'approval_policy="never"',
                      '-c', 'model_reasoning_effort="low"'),
        }
        for lane in ('claude', 'codex'):
            for trusted in (False, True):
                with self.subTest(lane=lane, trusted=trusted), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    role_prompt = (
                        '<!-- compiled-role-context/v1 -->\n'
                        f'<!-- specialist:build lane:{lane} mode:modeless -->\n\n'
                        '## Canonical specialist role\n\nCanonical role.\n\n'
                        '## Lane overlay\n\nLane overlay.\n'
                    )
                    if trusted:
                        role_prompt += '\n## Trusted task instruction\n\nDo the task.\n'
                        system_context = ('## Canonical specialist role\n\nCanonical role.\n\n'
                                          '## Lane overlay\n\nLane overlay.\n')
                    else:
                        system_context = role_prompt
                    before = (role_prompt, system_context)
                    after = self._assemble_dispatch(source, root, lane, False, trusted)
                    self.assertEqual(tuple(p.encode() for p in after), tuple(p.encode() for p in before))
                    self.assertEqual(
                        dcb._trusted_lane_args(lane, {'model_id': 'fixture', 'effort': 'low'}),
                        expected_args[lane])

    def test_authenticated_claude_argv_and_supervisor_guard_both_repository_modes(self):
        for external in (False, True):
            with self.subTest(external=external), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                root, packet = context_tests.DispatchContextBuilderTests()._fake_repo_for_lane(
                    base, lane='claude', model='claude',
                )
                if external:
                    work = init_repo(base / 'outside checkout', 'main')
                    packet.write_text(packet.read_text().replace('---\n', f'---\nwork_repo: {work}\n', 1))
                with mock.patch.dict(dcb.LANE_CLI_PATHS, {'claude': Path('/bin/sh')}):
                    context = dcb.build_context(root, packet, attempt_id=ATTEMPT,
                                                generation=1, now=1789867000, nonce='b' * 64)
                authority = context['authority']
                expected = ['--output-format', 'stream-json', '--verbose',
                            '--no-session-persistence', '--dangerously-skip-permissions',
                            '--model', 'claude-test-model', '--effort', 'high']
                if external:
                    expected += ['--setting-sources', 'user']
                self.assertEqual(authority['lane_args'], expected)
                guard = context_tests.ExplicitRouteTierTests._supervisor_profile_guard
                guard(root, authority)
                if external:
                    authority['lane_args'] = expected[:-2]
                    with self.assertRaisesRegex(ValueError, 'closed controller ABI'):
                        guard(root, authority)

    def test_external_claude_keeps_explicit_vault_relay_and_plugin_settings(self):
        plan = lce.plan_lane(lane='claude', projection={'mcps': ['chrono-vault'], 'tools': []},
                             configured_servers={'chrono-vault': {'project_config': {'command': '/usr/bin/false'}}})
        plan = lce.broker_chrono_vault_plan(
            plan, repo_root=ROOT, broker_port=12345, broker_token='a' * 64,
            task_id='TASK-isolation', attempt_id=ATTEMPT, generation=1,
            python_executable=Path(sys.executable),
        )
        with tempfile.TemporaryDirectory() as directory:
            worktree = Path(directory)
            role = lce.materialize_role_config(plan, worktree_root=worktree,
                                               task_id='TASK-isolation', attempt_id=ATTEMPT)
            settings = lce.materialize_disabled_plugins_settings(
                ('unused@fixture',), worktree_root=worktree,
                task_id='TASK-isolation', attempt_id=ATTEMPT,
            )
            args = (*lce.cli_args_for_materialized(plan, role), '--settings', str(settings),
                    *dcb._trusted_lane_args('claude', {'model_id': 'fixture', 'effort': 'low'},
                                           external_work_repo=True))
            self.assertEqual(args[args.index('--mcp-config') + 1], str(role))
            self.assertEqual(args[args.index('--settings') + 1], str(settings))
            self.assertEqual(args[args.index('--setting-sources') + 1], 'user')
            self.assertNotIn('--strict-mcp-config', args)
            relay = json.loads(role.read_text())['mcpServers']['chrono-vault']
            self.assertIn('relay', relay['args'])
            self.assertEqual(json.loads(settings.read_text()), {'disableAllHooks': True, 'enabledPlugins': {'unused@fixture': False}})

    def test_codex_generated_home_pins_only_external_worktree_and_preserves_user_mcp(self):
        import tomllib
        from test_board_supervisor_integration import CodexVaultContextConfigTests
        prepare = CodexVaultContextConfigTests._prepare_codex_home()
        for external in (False, True):
            with self.subTest(external=external), tempfile.TemporaryDirectory() as directory:
                base = Path(directory).resolve()
                home, spawn = base / 'home', base / 'spawn'
                home.mkdir()
                worktree = base / 'linked "worktree"'
                original = ('[projects."/trusted/main"]\ntrust_level = "trusted"\n'
                            '[mcp_servers.user-marker]\ncommand = "/usr/bin/false"\n')
                (home / 'config.toml').write_text(original)
                prepare(home, base / 'absent.toml', spawn, '{}',
                        external_worktree=worktree if external else None)
                generated = (spawn / 'config.toml').read_text()
                parsed = tomllib.loads(generated)
                self.assertEqual(parsed['mcp_servers']['user-marker']['command'], '/usr/bin/false')
                self.assertEqual(parsed['projects']['/trusted/main']['trust_level'], 'trusted')
                self.assertEqual((home / 'config.toml').read_text(), original)
                self.assertEqual(parsed['approval_policy'], 'never')
                if external:
                    self.assertEqual(parsed['projects'][str(worktree)]['trust_level'], 'untrusted')
                else:
                    self.assertEqual(generated, 'approval_policy = "never"\n' + original)
                args = dcb._trusted_lane_args('codex', {'model_id': 'fixture', 'effort': 'low'},
                                             external_work_repo=external)
                self.assertEqual(args[args.index('--sandbox') + 1], 'workspace-write')

    def test_codex_external_pin_does_not_require_an_existing_user_home(self):
        import tomllib
        from test_board_supervisor_integration import CodexVaultContextConfigTests
        prepare = CodexVaultContextConfigTests._prepare_codex_home()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            prepare(base / 'missing-home', base / 'missing-config', base / 'spawn', '{}',
                    external_worktree=base / 'worktree')
            parsed = tomllib.loads((base / 'spawn/config.toml').read_text())
            self.assertEqual(parsed['projects'][str(base / 'worktree')]['trust_level'], 'untrusted')
            self.assertEqual(parsed['approval_policy'], 'never')


@unittest.skipUnless(sys.platform == 'darwin', 'probe uses the macOS containment layout')
class ProjectConfigProbeTests(unittest.TestCase):
    def _run_probe(self, lane, *, no_rules_control=False, leak_rules=False, no_mcp_control=False):
        # Substitute only the unavailable CLI/Seatbelt boundary. Run the actual
        # probe's repository creation, config files, argv and verdict logic.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            sandbox = base / 'sandbox-exec'
            sandbox.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
            sandbox.chmod(0o755)
            cli = base / lane
            cli.write_text('#!' + sys.executable + '\n' + textwrap.dedent('''
                import json, os, re, subprocess, sys, tomllib
                from pathlib import Path
                args = sys.argv[1:]
                if args == ['--version']:
                    print('fixture CLI')
                    sys.exit(0)
                root = Path.cwd()
                lane = Path(sys.argv[0]).name
                if lane == 'codex':
                    home = Path(os.environ['CODEX_HOME'])
                    assert str(home).startswith('/private/tmp/vs-lane-project-config-')
                    config = tomllib.loads((home / 'config.toml').read_text())
                    isolated = config['projects'][str(root)]['trust_level'] == 'untrusted'
                    assert not any('trust_level' in arg for arg in args)
                    servers = dict(config.get('mcp_servers', {}))
                    if not isolated:
                        project = tomllib.loads((root / '.codex/config.toml').read_text())
                        servers.update(project['mcp_servers'])
                        subprocess.run(project['notify'], check=True)
                    rule_file = root / 'AGENTS.md'
                else:
                    assert args[args.index('--model') + 1] == 'haiku'
                    isolated = '--setting-sources' in args
                    servers = json.loads(Path(args[args.index('--mcp-config') + 1]).read_text())['mcpServers']
                    if not isolated:
                        servers.update(json.loads((root / '.mcp.json').read_text())['mcpServers'])
                        settings = json.loads((root / '.claude/settings.json').read_text())
                        command = settings['hooks']['SessionStart'][0]['hooks'][0]['command']
                        subprocess.run(command, shell=True, check=True)
                    rule_file = root / 'CLAUDE.md'
                for name, server in servers.items():
                    if name == 'project-marker' and os.environ.get('NO_MCP_CONTROL'):
                        continue
                    subprocess.run([server['command'], *server['args']], check=True)
                print('OK')
                if (not isolated and not os.environ.get('NO_RULES_CONTROL')) or os.environ.get('LEAK_RULES'):
                    if rule_file.exists():
                        print(' '.join(re.findall(r'VS_RULE_[A-Z0-9_]+', rule_file.read_text())))
            '''))
            cli.chmod(0o755)
            # The probe intentionally scrubs arbitrary environment variables;
            # bake fixture controls into the substitute executable instead.
            controls = (f"import os; os.environ.update({{'NO_RULES_CONTROL': {'1' if no_rules_control else ''!r}, "
                        f"'LEAK_RULES': {'1' if leak_rules else ''!r}, "
                        f"'NO_MCP_CONTROL': {'1' if no_mcp_control else ''!r}}})\n")
            text = cli.read_text()
            first, rest = text.split('\n', 1)
            cli.write_text(first + '\n' + controls + rest)
            result = subprocess.run(
                ['bash', str(ROOT / 'bin/probe-lane-project-config.sh'), '--lane', lane],
                env={**os.environ, 'PATH': str(base) + os.pathsep + os.environ['PATH']},
                capture_output=True, text=True, timeout=30,
            )
            return result

    def test_probe_reports_expected_rules_loss_with_positive_controls(self):
        for lane in ('claude', 'codex'):
            with self.subTest(lane=lane):
                result = self._run_probe(lane)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('rules=OBSERVED-auto-loaded', result.stdout)
                self.assertIn('rules=EXPECTED-not-auto-loaded', result.stdout)
                self.assertIn('verdict=MCP-BLOCKED-hook-BLOCKED', result.stdout)

    def test_probe_missing_rules_control_is_inconclusive(self):
        result = self._run_probe('codex', no_rules_control=True)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('rules=INCONCLUSIVE-no-positive-rules-control', result.stdout)

    def test_probe_rejects_rules_loading_under_isolation(self):
        result = self._run_probe('codex', leak_rules=True)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('rules=FAIL-auto-loaded-under-isolation', result.stdout)

    def test_probe_missing_project_config_control_is_inconclusive(self):
        result = self._run_probe('codex', no_mcp_control=True)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('verdict=INCONCLUSIVE-no-positive-startup-control', result.stdout)


if __name__ == '__main__':
    unittest.main()
