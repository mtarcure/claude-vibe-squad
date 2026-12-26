"""Exercise MCP audit and its doctor summary with local stubs for every CLI and probe."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor_fixture  # noqa: E402


ROOT = Path(__file__).resolve().parents[3]


class McpAuditRegistrationTest(unittest.TestCase):
    def audit(self, *, registered=("codex", "agy"), broken=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            commands = home / ".local/bin"
            (root / "bin").mkdir()
            (root / "shared").mkdir()
            shutil.copy2(ROOT / "bin/mcp-audit.sh", root / "bin")
            shutil.copy2(ROOT / "shared/repo-root.sh", root / "shared")
            (root / "scripts/python").mkdir(parents=True)
            (root / "scripts/python/mcp_probe.py").touch()
            for plugin in ("chrono-vault", "chrono-research-arsenal", "chrono-media-studio", "chrono-recon"):
                server = root / "plugins" / plugin / "mcp_server.py"
                server.parent.mkdir(parents=True)
                server.touch()

            for cli in ("claude", "codex", "agy", "grok", "jq"):
                body = "#!/bin/bash\n"
                if cli in registered:
                    body += "echo 'chrono-vault chrono-obsidian chrono-research-arsenal chrono-media-studio chrono-recon'\n"
                doctor_fixture.write_stub(commands, cli, body)
            interpreter = doctor_fixture.write_stub(commands, "stub-python", "#!/bin/bash\nexit 90\n")
            doctor_fixture.write_stub(commands, "timeout", """#!/bin/bash
if [[ "$BROKEN" == 1 && "$*" == *"--call health"* ]]; then echo usable=false
else echo usable=true
fi
""")
            source = (ROOT / "bin/doctor.sh").read_text()
            start = source.index("# bin/mcp-audit.sh prints exactly one")
            end = source.index("# --- 2b.", start)
            script = """
note_ok() { echo "OK $1"; }
note_warn() { echo "WARN $1"; }
note_unknown() { echo "UNKNOWN $1"; }
""" + source[start:end] + """
printf '%s\\n' "$MCP_AUDIT_RAW"
echo "daily: required=[$MCP_UNUSABLE_REQUIRED] optional=[$MCP_UNUSABLE_OPTIONAL]"
"""
            result = subprocess.run(
                ["/bin/bash", "-c", script], cwd=root, text=True, capture_output=True,
                timeout=20, check=True,
                env={
                    "PATH": "/usr/bin:/bin", "HOME": str(home), "VAULT_ROOT": str(root),
                    "TMPDIR": str(root), "CHRONO_PY": str(interpreter), "BROKEN": str(int(broken)),
                },
            )
            return result.stdout.splitlines()[0], result.stdout

    def test_missing_registrations_on_separately_managed_clients_are_informational(self):
        status, audit = self.audit()
        self.assertIn("registered=false", audit)
        self.assertIn("summary: issues=0 ", audit)
        self.assertEqual(status, "OK MCP usability audit passed")

    def test_working_server_missing_registration_is_named_with_its_client(self):
        status, audit = self.audit(registered=())
        self.assertIn("summary: issues=4 ", audit)
        self.assertIn("daily: required=[] optional=[]", audit)
        self.assertIn("not registered", status)
        self.assertIn("chrono-vault (codex)", status)
        self.assertIn("chrono-vault (agy)", status)
        for word in ("claude", "grok", "unusable"):
            self.assertNotIn(word, status)

    def test_one_failed_probe_is_named_once_even_with_a_registration_gap(self):
        status, audit = self.audit(registered=("codex",), broken=True)
        self.assertIn("daily: required=[chrono-vault] optional=[]", audit)
        self.assertIn("not registered", status)
        self.assertIn("unusable (required: chrono-vault)", status)
        self.assertNotIn("registered but unusable", status)
        self.assertEqual(status.count("chrono-vault"), 2)
