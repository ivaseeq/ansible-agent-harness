"""Exercise project packaging and validation without invoking Ansible."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from ansible_agent_harness.inventory_runs import read_tree
from ansible_agent_harness.project import project_revision, run_project

ENTRYPOINT = "playbooks/site.yml"
PROJECT_FILES = {
    ENTRYPOINT: "- hosts: lab\n  gather_facts: false\n  roles: [message]\n",
    "playbooks/roles/message/defaults/main.yml": "message_text: café\n",
    "playbooks/roles/message/meta/main.yml": "dependencies:\n  - role: common\n",
    "playbooks/roles/common/tasks/main.yml": "- ansible.builtin.debug:\n    msg: common\n",
    "playbooks/roles/message/tasks/main.yml": (
        "- ansible.builtin.template:\n"
        "    src: message.j2\n"
        "    dest: /tmp/compat-fixture-message.txt\n"
        "  notify: Record fixture change\n"
    ),
    "playbooks/roles/message/handlers/main.yml": (
        "- name: Record fixture change\n  ansible.builtin.debug:\n    msg: changed\n"
    ),
    "playbooks/roles/message/templates/message.j2": "Message: {{ message_text }}\r\n",
    "playbooks/roles/requirements.yml": "- name: example.common\n",
    "playbooks/group_vars/all.yml": "message_text: fixture override\n",
    "ansible.cfg": "[defaults]\nretry_files_enabled = false\n",
}


class ProjectCompatibilityTest(unittest.TestCase):
    def test_snapshot_round_trip_preserves_nested_layout_and_bytes(self):
        def inspect_project(directory, inventory, entrypoint, args, **_options):
            self.assertEqual(entrypoint, ENTRYPOINT)
            self.assertEqual(args, ["--check", "--diff"])
            self.assertEqual(set(inventory["all"]["hosts"]), {"lab"})
            self.assertEqual(
                {
                    p.relative_to(directory).as_posix(): p.read_bytes()
                    for p in directory.rglob("*")
                    if p.is_file()
                },
                {name: value.encode("utf-8") for name, value in PROJECT_FILES.items()},
            )
            return {
                "status": "passed",
                "effective_mode": "check",
                "hosts": {"lab": {"failures": 0, "dark": 0}},
            }

        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, value in PROJECT_FILES.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value.encode("utf-8"))
            (root / ".git").mkdir()
            (root / ".git" / "index").write_bytes(b"\xff")
            files = read_tree(root)

        self.assertEqual(files, PROJECT_FILES)
        with patch("ansible_agent_harness.project.run_native", side_effect=inspect_project) as run:
            result = run_project(
                {"files": files, "entrypoint": ENTRYPOINT, "operation": "preview"},
                Mock(side_effect=AssertionError("No environment lookup expected")),
                lambda: False,
            )
        run.assert_called_once()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["revision"], project_revision(PROJECT_FILES, ENTRYPOINT))

    def test_snapshot_rejects_binary_file_outside_git(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "asset.bin").write_bytes(b"\xff")
            with self.assertRaises(UnicodeDecodeError):
                read_tree(root)

    def test_snapshot_rejects_symlink_to_regular_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "real.yml").write_text("---\n")
            (root / "linked.yml").symlink_to("real.yml")
            with self.assertRaisesRegex(ValueError, "Only regular project files"):
                read_tree(root)

    def test_root_requirements_reject_galaxy_forms_and_missing_version_before_run(self):
        cases = (
            ("- name: example.common\n", "invalid_project"),
            ("roles: [example.common]\ncollections: []\n", "invalid_project"),
            (
                'collections: [{name: example.content, version: ">=1.0.0"}]\n',
                "invalid_project",
            ),
            (
                "collections: [{name: example.content, version: 1.0.0}]\n",
                "collection_version_mismatch",
            ),
        )
        for requirements, code in cases:
            with self.subTest(requirements=requirements):
                files = {**PROJECT_FILES, "requirements.yml": requirements}
                with patch("ansible_agent_harness.project.run_native") as run:
                    result = run_project(
                        {"files": files, "entrypoint": ENTRYPOINT, "operation": "preview"},
                        lambda: {"collections": {}},
                        lambda: False,
                    )
                run.assert_not_called()
                self.assertEqual(result, {"status": "invalid", "errors": [{"code": code}]})
