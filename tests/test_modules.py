"""Tests for 2.1: command, file, stat module validation and policy."""

import json
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ansible_agent_harness.schema import validate_playbook
from ansible_agent_harness.server import describe_module, environment_info


def playbook(*tasks):
    return [{"hosts": "lab", "gather_facts": False, "tasks": list(tasks)}]


def copy_task(dest="a.conf", content="x", mode="0640"):
    return {"ansible.builtin.copy": {"dest": dest, "content": content, "mode": mode}}


class CommandValidationTest(unittest.TestCase):
    def test_valid_argv(self):
        result = validate_playbook(
            playbook({"ansible.builtin.command": {"argv": ["echo", "hello"]}})
        )
        self.assertEqual(result["status"], "valid")
        task = result["tasks"][0]
        self.assertEqual(task["type"], "command")
        self.assertEqual(task["argv"], ["echo", "hello"])

    def test_argv_must_be_list_of_strings(self):
        for argv in ("echo", 123, [1, 2], None):
            with self.subTest(argv=argv):
                result = validate_playbook(playbook({"ansible.builtin.command": {"argv": argv}}))
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["errors"][0]["code"], "invalid_argument_type")

    def test_argv_must_not_be_empty(self):
        result = validate_playbook(playbook({"ansible.builtin.command": {"argv": []}}))
        self.assertEqual(result["errors"][0]["code"], "missing_argument")

    def test_argv_required(self):
        result = validate_playbook(playbook({"ansible.builtin.command": {}}))
        self.assertEqual(result["errors"][0]["code"], "missing_argument")

    def test_rejects_shell_raw_script(self):
        for module in ("ansible.builtin.shell", "ansible.builtin.raw", "ansible.builtin.script"):
            with self.subTest(module=module):
                result = validate_playbook(playbook({module: {"cmd": "ls"}}))
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["errors"][0]["code"], "module_not_executable_in_lab")

    def test_chdir_validation(self):
        result = validate_playbook(
            playbook({"ansible.builtin.command": {"argv": ["ls"], "chdir": 123}})
        )
        self.assertEqual(result["errors"][0]["code"], "invalid_argument_value")

    def test_creates_removes_path_validation(self):
        for key in ("creates", "removes"):
            with self.subTest(key=key):
                result = validate_playbook(
                    playbook({"ansible.builtin.command": {"argv": ["ls"], key: "../bad"}})
                )
                self.assertEqual(result["errors"][0]["code"], "invalid_argument_value")

    def test_unknown_argument_with_suggestion(self):
        result = validate_playbook(
            playbook({"ansible.builtin.command": {"argv": ["ls"], "shell": "/bin/sh"}})
        )
        self.assertEqual(result["errors"][0]["code"], "unknown_argument")


class FileValidationTest(unittest.TestCase):
    def test_valid_file_touch(self):
        result = validate_playbook(
            playbook({"ansible.builtin.file": {"path": "test.txt", "state": "touch"}})
        )
        self.assertEqual(result["status"], "valid")
        task = result["tasks"][0]
        self.assertEqual(task["type"], "file")
        self.assertEqual(task["state"], "touch")

    def test_path_required(self):
        result = validate_playbook(playbook({"ansible.builtin.file": {"state": "absent"}}))
        self.assertEqual(result["errors"][0]["code"], "missing_argument")

    def test_invalid_state(self):
        result = validate_playbook(
            playbook({"ansible.builtin.file": {"path": "f", "state": "link"}})
        )
        self.assertEqual(result["errors"][0]["code"], "invalid_argument_value")

    def test_valid_mode(self):
        result = validate_playbook(
            playbook({"ansible.builtin.file": {"path": "f", "state": "touch", "mode": "0600"}})
        )
        self.assertEqual(result["status"], "valid")

    def test_invalid_mode(self):
        result = validate_playbook(
            playbook({"ansible.builtin.file": {"path": "f", "state": "touch", "mode": "0777"}})
        )
        self.assertEqual(result["errors"][0]["code"], "invalid_mode")

    def test_rejects_recurse_keyword(self):
        result = validate_playbook(
            playbook({"ansible.builtin.file": {"path": "f", "recurse": True}})
        )
        self.assertEqual(result["errors"][0]["code"], "unsupported_argument")


class StatValidationTest(unittest.TestCase):
    def test_valid_stat(self):
        result = validate_playbook(playbook({"ansible.builtin.stat": {"path": "test.txt"}}))
        self.assertEqual(result["status"], "valid")
        task = result["tasks"][0]
        self.assertEqual(task["type"], "stat")

    def test_path_required(self):
        result = validate_playbook(playbook({"ansible.builtin.stat": {}}))
        self.assertEqual(result["errors"][0]["code"], "missing_argument")


class ModuleNotExecutableTest(unittest.TestCase):
    def test_documented_module_returns_not_executable(self):
        result = validate_playbook(playbook({"ansible.builtin.debug": {"msg": "test"}}))
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["errors"][0]["code"], "module_not_executable_in_lab")

    def test_unknown_module_returns_error(self):
        result = validate_playbook(playbook({"ansible.nonexistent.module": {"x": 1}}))
        self.assertEqual(result["status"], "invalid")


class ExecutableInLabTest(unittest.TestCase):
    def test_describe_module_shows_executable(self):
        result = describe_module({"module": "ansible.builtin.copy"})
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["executable_in_lab"])

    def test_describe_module_shows_not_executable(self):
        result = describe_module({"module": "ansible.builtin.debug"})
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["executable_in_lab"])

    def test_shell_module_not_executable(self):
        result = describe_module({"module": "ansible.builtin.shell"})
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["executable_in_lab"])

    def test_environment_info_lists_executable_modules(self):
        with (
            TemporaryDirectory() as collections,
            patch.dict("os.environ", ANSIBLE_COLLECTIONS_PATH=collections),
        ):
            info = environment_info()
        self.assertIn("executable_modules", info)
        for mod in (
            "ansible.builtin.copy",
            "ansible.builtin.command",
            "ansible.builtin.file",
            "ansible.builtin.stat",
        ):
            self.assertIn(mod, info["executable_modules"])


class RedactionTest(unittest.TestCase):
    def test_validate_returns_content(self):
        """Validation output includes task content (the model wrote it)."""
        result = validate_playbook(
            playbook({"ansible.builtin.command": {"argv": ["echo", "secret"]}})
        )
        self.assertEqual(result["status"], "valid")
        # Content is in task specs — the model provided it.
        self.assertIn("echo", json.dumps(result["tasks"]))

    def test_copy_validate_includes_content(self):
        """Copy validation includes file content in task specs."""
        result = validate_playbook(playbook(copy_task(content="secret-value")))
        self.assertEqual(result["status"], "valid")
        self.assertIn("secret-value", json.dumps(result["tasks"]))

    def test_unknown_module_no_input_echo(self):
        result = validate_playbook(playbook({"ansible.builtin.shell": {"cmd": "rm -rf /private"}}))
        self.assertEqual(result["status"], "invalid")
        dumped = json.dumps(result)
        self.assertNotIn("private", dumped)

    def test_detx_suggests_dest_without_echoing_bad_input(self):
        result = validate_playbook(
            playbook({"ansible.builtin.copy": {"detx": "private.txt", "mode": "0640"}})
        )
        self.assertEqual(result["status"], "invalid")
        errors = result["errors"]
        self.assertTrue(any(e["code"] == "unknown_argument" for e in errors))
        suggestions = [e.get("suggestion") for e in errors if e.get("suggestion")]
        self.assertIn("dest", suggestions)
        # Harness must not repeat bad input values.
        dumped = json.dumps(result)
        self.assertNotIn("detx", dumped)
        self.assertNotIn("private.txt", dumped)


class MixedTaskTypesTest(unittest.TestCase):
    def test_copy_and_stat_in_same_playbook(self):
        result = validate_playbook(
            playbook(
                copy_task("a.txt", "hello"),
                {"ansible.builtin.stat": {"path": "a.txt"}},
            )
        )
        self.assertEqual(result["status"], "valid")
        self.assertEqual(len(result["tasks"]), 2)
        self.assertEqual(result["tasks"][0]["type"], "copy")
        self.assertEqual(result["tasks"][1]["type"], "stat")

    def test_revision_covers_all_task_types(self):
        r1 = validate_playbook(
            playbook(
                copy_task("a.txt", "hello"),
                {"ansible.builtin.stat": {"path": "a.txt"}},
            )
        )["revision"]
        r2 = validate_playbook(
            playbook(
                copy_task("a.txt", "hello"),
                {"ansible.builtin.stat": {"path": "b.txt"}},
            )
        )["revision"]
        self.assertNotEqual(r1, r2)

    def test_copy_revisions_unchanged_from_blocked_modules(self):
        r1 = validate_playbook(playbook(copy_task()))["revision"]
        r2 = validate_playbook(playbook(copy_task()))["revision"]
        self.assertEqual(r1, r2)


if __name__ == "__main__":
    unittest.main()
