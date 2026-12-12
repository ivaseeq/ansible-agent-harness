import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from ansible_agent_harness.project_layout import (
    MAX_CONFIG_LINE_LENGTH,
    MAX_SNAPSHOT_JSON_BYTES,
    analyze_snapshot,
)
from ansible_agent_harness.snapshot import project_revision

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-B", "-m", "ansible_agent_harness.project_layout"]


def example():
    return json.loads((ROOT / "examples/project-layout/snapshot.json").read_bytes())


class ProjectLayoutTest(unittest.TestCase):
    def test_stock_selection_and_layout_match_the_repository_profiles(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        stock_catalog = json.loads((ROOT / "examples/environments.json").read_bytes())
        for profile in ("compat", "current"):
            with self.subTest(profile=profile):
                snapshot = {**example(), "stock_profile": profile}
                result = analyze_snapshot(snapshot)
                selection = result["selection"]
                self.assertEqual(selection["status"], "stock_default")
                self.assertFalse(selection["project_config_selected"])
                stage = dockerfile.split(f" AS {stock_catalog[profile]['target']}\n", 1)[1]
                stage = stage.split("\nFROM ", 1)[0]
                self.assertIn(f"touch {selection['selected_config']}", stage)
                self.assertIn(f"ANSIBLE_CONFIG={selection['selected_config']}", stage)
                self.assertIn(f"ANSIBLE_COLLECTIONS_PATH={selection['collections_path']}", stage)
                self.assertFalse(result["layout"]["entrypoint_at_root"])
                self.assertFalse(result["layout"]["project_root"]["roles"])
                self.assertTrue(result["layout"]["entrypoint_directory"]["roles"])
                self.assertTrue(result["layout"]["entrypoint_directory"]["group_vars"])

    def test_included_role_assets_change_revision_without_disclosing_contents(self):
        snapshot = example()
        files, entry = snapshot["files"], snapshot["entrypoint"]
        files[entry] = "- hosts: lab\n  roles: [sample]\n"
        role = "playbooks/roles/sample"
        assets = {
            "tasks/main.yml": "- ansible.builtin.include_tasks: render.yml\n",
            "tasks/render.yml": (
                "- ansible.builtin.template: {src: message.j2, dest: /tmp/fixture}\n"
                "  notify: Report\n"
            ),
            "templates/message.j2": "fixture-only {{ message }}\n",
            "handlers/main.yml": "- name: Report\n  ansible.builtin.debug: {msg: done}\n",
            "defaults/main.yml": "message: sample\n",
        }
        files.update({f"{role}/{path}": body for path, body in assets.items()})
        result = analyze_snapshot(snapshot)
        self.assertTrue(result["layout"]["entrypoint_directory"]["roles"])
        self.assertFalse(result["layout"]["project_root"]["roles"])
        self.assertNotIn("fixture-only", json.dumps(result))
        revision = project_revision(files, entry)
        for path in assets:
            with self.subTest(path=path):
                name = f"{role}/{path}"
                edited = {**files, name: files[name] + "# changed-marker\n"}
                self.assertNotEqual(project_revision(edited, entry), revision)
                self.assertEqual(analyze_snapshot({**snapshot, "files": edited}), result)

    def test_reports_lexical_path_forms_without_reading_files_or_environment(self):
        snapshot = example()
        snapshot["files"]["ansible.cfg"] = (
            "[defaults]\n"
            "roles_path = /private/secret:../shared:bundled/roles ; comment-secret\n"
            "collections_path = ~/secret:$EXAMPLE_PRIVATE\n"
            "inventory = {{CWD}}/inventory.ini, hosts.ini\n"
            "unrecognized_option = do-not-echo-this\n"
        )
        snapshot["files"]["other-secret/ansible.cfg"] = "unknown-secret"
        with (
            patch("builtins.open", side_effect=AssertionError("unexpected open")),
            patch.object(Path, "open", side_effect=AssertionError("unexpected path open")),
            patch("os.stat", side_effect=AssertionError("unexpected stat")),
            patch("os.lstat", side_effect=AssertionError("unexpected lstat")),
            patch("os.readlink", side_effect=AssertionError("unexpected readlink")),
            patch.object(os.environ, "get", side_effect=AssertionError("unexpected env read")),
        ):
            result = analyze_snapshot(snapshot)
        configs = result["snapshot_configs"]
        self.assertEqual(configs["other_count"], 1)
        settings = configs["project_root"]["path_settings"]
        self.assertEqual(settings["roles_path"], {
            "forms": ["absolute", "relative"],
            "contains_parent_component": True,
            "environment_override": "ANSIBLE_ROLES_PATH",
        })
        self.assertEqual(settings["collections_path"]["forms"], ["unexpanded_reference"])
        self.assertEqual(settings["inventory"]["forms"], ["cwd_relative", "relative"])
        self.assertEqual(
            configs["entrypoint_directory"]["path_settings"]["inventory"]["forms"],
            ["cwd_relative"],
        )
        for value in ("secret", "hosts.ini", "inventory.ini", "EXAMPLE_PRIVATE"):
            self.assertNotIn(value, json.dumps(result))

    def test_unknown_runtime_reports_only_snapshot_evidence(self):
        snapshot = {
            "entrypoint": "site.yml",
            "files": {
                "site.yml": "[]",
                "ansible.cfg": "[defaults]\nroles_path = /secret\n",
                "collections/ansible_collections/example/content/README.md": "",
            },
        }
        for metadata in ({}, {"stock_profile": "private-image-name"}):
            result = analyze_snapshot({**snapshot, **metadata})
            self.assertEqual(result["selection"]["status"], "unknown")
            self.assertNotIn("selected_config", result["selection"])
            self.assertNotIn("private-image-name", json.dumps(result))
            self.assertTrue(result["layout"]["entrypoint_at_root"])
            self.assertTrue(result["layout"]["project_root"]["collections"])
            self.assertIsNone(result["snapshot_configs"]["entrypoint_directory"])

    def test_bad_or_large_ini_does_not_disclose_diagnostics_or_change_stock_default(self):
        for cfg, status in (
            ("bad-config-secret", "invalid_ini"),
            ("x" * (MAX_CONFIG_LINE_LENGTH + 1), "inspection_limit"),
        ):
            snapshot = example()
            snapshot["files"]["ansible.cfg"] = cfg
            result = analyze_snapshot(snapshot)
            self.assertEqual(result["snapshot_configs"]["project_root"]["status"], status)
            self.assertEqual(result["selection"]["status"], "stock_default")
            self.assertNotIn(cfg, json.dumps(result))

    def test_uses_snapshot_validation_for_paths_entrypoint_and_text_files(self):
        for path, content in (
            ("../outside.yml", ""),
            ("/outside.yml", ""),
            ("ansible.cfg/child", ""),
            ("linked-file", {"symlink": "/outside.yml"}),
            ("byte-file", [255]),
            ("non-utf8-file", "\ud800"),
        ):
            with self.subTest(path=path):
                snapshot = example()
                snapshot["files"][path] = content
                result = analyze_snapshot(snapshot)
                self.assertEqual(result["diagnostics"][0]["code"], "invalid_snapshot")
        snapshot = example()
        snapshot["entrypoint"] = "missing.yml"
        self.assertEqual(analyze_snapshot(snapshot)["diagnostics"][0]["code"], "invalid_snapshot")

    def test_cli_reads_stdin_and_hides_input_on_errors(self):
        sources = (
            (json.dumps(example()).encode(), 0, None),
            (b'{"secret-input": ', 2, "invalid_json"),
            (b'{"secret-input":0,"secret-input":1}', 2, "invalid_json"),
            (b" " * (MAX_SNAPSHOT_JSON_BYTES + 1), 2, "input_too_large"),
        )
        for source, code, diagnostic in sources:
            with self.subTest(diagnostic=diagnostic):
                result = subprocess.run(CLI, input=source, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stderr, b"")
                self.assertNotIn(b"secret-input", result.stdout)
                if diagnostic:
                    reported = json.loads(result.stdout)["diagnostics"][0]["code"]
                    self.assertEqual(reported, diagnostic)
