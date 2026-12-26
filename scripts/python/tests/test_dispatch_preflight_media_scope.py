from __future__ import annotations

import os
from pathlib import Path
import sys
from unittest import mock

import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts/python'))
import dispatch_preflight as preflight
from scripts.python.tests.test_work_types import staged_packet


class MediaScopeTest(unittest.TestCase):
    """Dependency-free versions of the same media-scope contract cases."""

    @staticmethod
    def packet(tmp_path, scope, **extra):
        artifact = 'departments/coding/outbox/TASK-2026-12-23-0000-type-media-gemini-response.md'
        return staged_packet(tmp_path, 'media', 'gemini',
                             write_scope=f'[{artifact}, {scope}]', **extra)

    def refused_media(self, tmp_path, scope):
        packet = self.packet(tmp_path, scope)
        verdict = preflight.evaluate_packet(ROOT, packet)
        self.assertEqual(verdict.decision, 'deny')
        self.assertEqual(verdict.exit_code, preflight.EXIT_REFUSE)
        self.assertIn("WORK_REPO=/path/to/your/project", verdict.refusals[0]['message'])

    def test_media_without_work_repo_is_refused(self):
        for scope in ('media/brand/new/edit.mp4', 'media/evidence/proof.png', 'media', './media/new/'):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as temp:
                self.refused_media(Path(temp), scope)

    def test_environment_alone_cannot_replace_packet_binding(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(
            os.environ, {'WORK_REPO': str(Path.home() / 'my-project')}
        ):
            self.refused_media(Path(temp), 'media/brand/new.mp4')

    def test_media_with_validated_work_repo_reaches_normal_contract_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            packet = self.packet(Path(temp), 'media/brand/final.mp4', work_repo='/outside/my-project')
            fields, body = preflight.context_builder.parse_task_packet(packet)
            raw = packet.read_text()
        with mock.patch.object(preflight.context_builder, 'resolve_work_repo',
                               return_value=(Path('/outside/my-project'), 'main')) as resolver:
            result = preflight._validate_contract(ROOT, fields, body, raw)
        resolver.assert_called_once()
        self.assertEqual(result.specialist, 'media')

    def test_non_media_scope_positive_control(self):
        for scope in ('media-notes/report.md', 'docs/media/guide.md', 'ops/media-notes/report.md'):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as temp:
                packet = self.packet(Path(temp), scope)
                self.assertEqual(preflight.evaluate_packet(ROOT, packet).decision, 'allow')


if __name__ == '__main__':
    unittest.main()
