import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from ansible_agent_harness.playbook import MAX_PLAYBOOK_BYTES
from ansible_agent_harness.project import requirements_match
from ansible_agent_harness.requirements import analyze_requirements

CLI = [sys.executable, "-B", "-m", "ansible_agent_harness.requirements"]


class RequirementsAnalysisTest(unittest.TestCase):
    def test_combined_manifest_distinguishes_supported_entries_from_root(self):
        result = analyze_requirements(b"""
roles:
  - example.common
  - {name: example.web, src: https://example.invalid/repo, scm: git, version: main}
  - {include: extras.yml}
collections:
  - {name: example.content, version: "1.2.3"}
  - {name: example.ranged, version: ">=1.0.0,<2.0.0"}
  - example.latest
  - {name: ../local-collection, type: dir}
  - {name: example.signed, version: "1.0.0", type: galaxy,
     source: https://example.invalid/api, signatures: [https://example.invalid/signature]}
""")
        self.assertEqual(result["status"], "analyzed")
        self.assertFalse(result["harness_root_manifest_supported"])
        self.assertEqual(
            [(e["path"], e["form"], e["harness_entry_supported"]) for e in result["entries"]],
            [
                ("/roles/0", "shorthand", False),
                ("/roles/1", "mapping", False),
                ("/roles/2", "include", False),
                ("/collections/0", "mapping", True),
                ("/collections/1", "mapping", False),
                ("/collections/2", "shorthand", False),
                ("/collections/3", "mapping", False),
                ("/collections/4", "mapping", False),
            ],
        )
        self.assertIn(
            ("harness_exact_pin_required", "/collections/1/version"),
            {(d["code"], d["path"]) for d in result["diagnostics"]},
        )
        self.assertIn(
            ("include_not_expanded", "/roles/2/include"),
            {(d["code"], d["path"]) for d in result["diagnostics"]},
        )

    def test_harness_exact_format_matches_runtime_contract(self):
        for source in (
            'collections: [{name: example.content, version: "1.2.3"}]',
            "collections: []",
        ):
            with self.subTest(source=source):
                result = analyze_requirements(source.encode())
                self.assertTrue(result["harness_root_manifest_supported"])
                self.assertTrue(requirements_match(source, {"example.content": "1.2.3"}))
        for source in (
            'collections: [{name: example.content, version: "==1.2.3"}]',
            'collections: [{name: example.content, version: "1.2.3", type: galaxy}]',
            'collections: [{name: example.content, version: "1.2.3"}]\nroles: []',
            "collections: [example.content]",
            "- {name: example.common}",
        ):
            with self.subTest(source=source):
                result = analyze_requirements(source.encode())
                self.assertEqual(result["status"], "analyzed")
                self.assertFalse(result["harness_root_manifest_supported"])
                with self.assertRaises(ValueError):
                    requirements_match(source, {"example.content": "1.2.3"})
        legacy = analyze_requirements(b"- {name: example.common}")
        self.assertEqual(legacy["format"], "role_list")
        self.assertEqual(legacy["entries"][0]["path"], "/0")

    def test_reports_structure_errors_at_known_fields_or_entries(self):
        result = analyze_requirements(b"""
roles: {name: example.common}
collections:
  - 42
  - {version: 2.0, signatures: secret}
  - {name: example.content, type: secret, unknown_key: secret}
""")
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(
            {(d["code"], d["path"]) for d in result["diagnostics"] if d["severity"] == "error"},
            {
                ("expected_list", "/roles"),
                ("invalid_entry", "/collections/0"),
                ("expected_string", "/collections/1/version"),
                ("missing_collection_name", "/collections/1/name"),
                ("invalid_signatures", "/collections/1/signatures"),
                ("unknown_entry_field", "/collections/2"),
                ("unknown_collection_type", "/collections/2/type"),
            },
        )

    def test_rejects_bad_yaml_encoding_and_project_limits(self):
        cases = (
            (b"collections: [", "invalid_yaml"),
            (b"collections: []\ncollections: []", "invalid_yaml"),
            (b"collections: []\n---\nroles: []", "invalid_yaml"),
            (b"collections: [&a foo, *a]", "invalid_yaml"),
            (b"collections: [!!bool secret-value]", "invalid_yaml"),
            (b"collections: " + b"[" * 17 + b"]" * 17, "invalid_yaml"),
            (b"collections: [" + b"x," * 4096 + b"]", "invalid_yaml"),
            (b"\xff", "invalid_encoding"),
            (b" " * (MAX_PLAYBOOK_BYTES + 1), "input_too_large"),
            (b"scalar", "invalid_root"),
        )
        for source, code in cases:
            with self.subTest(code=code, sample=source[:50]):
                result = analyze_requirements(source)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["diagnostics"][0]["code"], code)

    def test_cli_reports_json_for_file_stdin_and_unsuccessful_read(self):
        source = b"collections: [{name: example.content, version: '1.2.3'}]"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "secret-filename.yml"
            path.write_bytes(source)
            file_run = subprocess.run([*CLI, str(path)], capture_output=True, timeout=10)
            path.unlink()
            missing = subprocess.run([*CLI, str(path)], capture_output=True, timeout=10)
        stdin_run = subprocess.run([*CLI, "-"], input=source, capture_output=True, timeout=10)
        self.assertEqual(file_run.returncode, 0, file_run.stderr)
        self.assertEqual(stdin_run.returncode, 0, stdin_run.stderr)
        self.assertEqual(file_run.stdout, stdin_run.stdout)
        self.assertTrue(json.loads(file_run.stdout)["harness_root_manifest_supported"])
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(json.loads(missing.stdout)["diagnostics"][0]["code"], "read_error")
        self.assertNotIn(b"secret-filename", missing.stdout + missing.stderr)

    def test_cli_never_echoes_input_values_unknown_keys_or_parser_errors(self):
        secret = b"do-not-echo-this"
        for source in (
            b"roles: [{src: 'https://example.invalid/" + secret + b"'}]",
            secret + b": value",
            b"collections: [{" + secret + b": token}]",
            b"collections: ['" + secret + b"'",
            b"collections: [!!bool " + secret + b"]",
        ):
            with self.subTest(source=source):
                run = subprocess.run([*CLI, "-"], input=source, capture_output=True, timeout=10)
                result = json.loads(run.stdout)
                self.assertEqual(run.returncode, 0 if result["status"] == "analyzed" else 2)
                self.assertEqual(run.stderr, b"")
                self.assertNotIn(secret, run.stdout)
                self.assertNotIn(b"https://", run.stdout)
