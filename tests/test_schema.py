import json
import subprocess
import sys
import unittest
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ansible_agent_harness.schema import (
    COPY_MODULE,
    _installed_copy,
    describe_copy,
    validate_playbook,
)


def copy_task(dest="example.conf", content="value\n", mode="0640"):
    return {COPY_MODULE: {"dest": dest, "content": content, "mode": mode}}


def playbook(*tasks):
    return [{"hosts": "lab", "tasks": list(tasks)}]


class CopySchemaTest(unittest.TestCase):
    def test_native_yaml_uses_the_same_revision_as_json(self):
        source = """---
- name: Проверка
  hosts: lab
  gather_facts: false
  tasks:
    - name: Записать файл
      ansible.builtin.copy:
        dest: demo
        content: |
          native YAML
        mode: "0640"
"""
        yaml_report = validate_playbook(source)
        json_report = validate_playbook(
            [
                {
                    "hosts": "lab",
                    "tasks": [
                        {
                            "ansible.builtin.copy": {
                                "dest": "demo",
                                "content": "native YAML\n",
                                "mode": "0640",
                            }
                        }
                    ],
                }
            ]
        )
        self.assertEqual(yaml_report["status"], "valid")
        self.assertEqual(yaml_report, json_report)

    def test_yaml_rejects_duplicate_alias_and_multiple_documents(self):
        for yaml in (
            "- hosts: lab\n  hosts: secret-marker\n",
            "- hosts: &a lab\n  tasks: *a\n",
            "- hosts: lab\n---\n- hosts: secret-marker\n",
            "- hosts: [secret-marker\n",
        ):
            with self.subTest(yaml=yaml):
                result = validate_playbook(yaml)
                self.assertEqual(result["errors"][0]["code"], "invalid_yaml")
                self.assertNotIn("secret-marker", json.dumps(result))

    def test_description_matches_installed_cli(self):
        with TemporaryDirectory() as work:
            config = Path(work) / "ansible.cfg"
            config.touch()
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", "-m", "ansible.cli.doc", "-j", COPY_MODULE],
                cwd=work,
                env={"HOME": work, "ANSIBLE_CONFIG": str(config)},
                check=True,
                capture_output=True,
                timeout=15,
            )
        options = json.loads(result.stdout)[COPY_MODULE]["doc"]["options"]
        description = describe_copy()
        self.assertEqual(description["status"], "ok")
        self.assertEqual(description["ansible_core"], version("ansible-core"))
        self.assertEqual(description["options"], options)
        self.assertEqual(description["allowed_arguments"], ["dest", "content", "mode"])

    def test_invalid_module_documentation_is_an_error_and_hides_cli_output(self):
        _installed_copy.cache_clear()
        self.addCleanup(_installed_copy.cache_clear)
        failed = subprocess.CalledProcessError(1, ["ansible-doc"], stderr=b"private diagnostics")
        with patch("ansible_agent_harness.schema.subprocess.run", side_effect=failed):
            description = describe_copy()
            validation = validate_playbook(playbook(copy_task()))
        self.assertEqual(description["status"], "error")
        self.assertEqual(validation["status"], "invalid")
        self.assertEqual(validation["errors"][0]["code"], "module_documentation_unavailable")
        self.assertNotIn("private diagnostics", json.dumps([description, validation]))

    def test_diagnoses_misspelling_and_rejects_documented_extra_arguments(self):
        task = {COPY_MODULE: {"detx": "/private", "content": "private value", "mode": "0640"}}
        result = validate_playbook(playbook(task))
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["errors"][0]["code"], "unknown_argument")
        self.assertEqual(result["errors"][0]["suggestion"], "dest")
        self.assertEqual(result["errors"][0]["path"], '$[0].tasks[0]["ansible.builtin.copy"]')
        self.assertNotIn("private", json.dumps(result))

        for key in ("src", "attr"):
            with self.subTest(key=key):
                task = copy_task()
                task[COPY_MODULE][key] = "/private"
                result = validate_playbook(playbook(task))
                self.assertEqual(result["errors"][0]["code"], "unsupported_argument")
                self.assertNotIn("private", json.dumps(result))

    def test_rejects_extra_actions_play_fields_and_task_directives(self):
        cases = [
            ([], "invalid_playbook"),
            ([{}, {}], "invalid_playbook"),
            (playbook(), "invalid_tasks"),
            (playbook(*[copy_task(f"{i}.conf") for i in range(17)]), "invalid_tasks"),
            ([{"hosts": "all", "tasks": [copy_task()]}], "invalid_hosts"),
            ([dict(playbook(copy_task())[0], gather_facts=0)], "invalid_gather_facts"),
            (
                [dict(playbook(copy_task())[0], vars={"sensitive-key": "private"})],
                "unsupported_play_field",
            ),
            (
                playbook({"ansible.builtin.debug": {"msg": "private"}}),
                "module_not_executable_in_lab",
            ),
            (playbook(dict(copy_task(), delegate_to="private")), "invalid_task"),
            (playbook({COPY_MODULE: "private"}), "invalid_arguments"),
            (playbook({COPY_MODULE: {"dest": "dest", "content": ""}}), "missing_argument"),
            (playbook(copy_task(mode=0o640)), "invalid_mode"),
            (playbook(copy_task(mode="0777")), "invalid_mode"),
            (playbook(copy_task(content={"secret": "private"})), "invalid_content"),
        ]
        for data, code in cases:
            with self.subTest(code=code):
                result = validate_playbook(data)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["errors"][0]["code"], code)
                self.assertNotIn("private", json.dumps(result))

    def test_destination_validation_and_uniqueness(self):
        for name in (
            "/tmp/private",
            "../private",
            "a\\private",
            ".",
            "..",
            ".env",
            "a..b",
            "abc\n",
            "a" * 129,
            "{{ private }}",
            "файл.conf",
        ):
            with self.subTest(name=name):
                result = validate_playbook(playbook(copy_task(name)))
                self.assertEqual(result["errors"][0]["code"], "invalid_destination")
        result = validate_playbook(playbook(copy_task("ANSIBLE.CFG")))
        self.assertEqual(result["errors"][0]["code"], "reserved_destination")
        result = validate_playbook(playbook(copy_task("a.conf"), copy_task("A.conf")))
        self.assertEqual(result["errors"][0]["code"], "duplicate_destination")

    def test_literal_utf8_and_limits(self):
        literal = '{{ literal }} \u2603\r\n"price=$5" C:\\staging\x00'
        result = validate_playbook(
            playbook(copy_task(content=literal), copy_task("empty.conf", ""))
        )
        self.assertEqual(result["status"], "valid")
        self.assertEqual([t["content"] for t in result["tasks"]], [literal, ""])
        self.assertEqual(
            validate_playbook(playbook(copy_task(content="\ud800")))["errors"][0]["code"],
            "invalid_utf8",
        )
        exact = "я" * 32768
        self.assertEqual(validate_playbook(playbook(copy_task(content=exact)))["status"], "valid")
        result = validate_playbook(playbook(copy_task(content=exact + "a")))
        self.assertEqual(result["errors"][0]["code"], "content_too_large")
        tasks = [copy_task(f"{i}.conf", exact) for i in range(4)]
        self.assertEqual(validate_playbook(playbook(*tasks))["status"], "valid")
        result = validate_playbook(playbook(*tasks, copy_task("excess.conf", "a")))
        self.assertEqual(result["errors"][0]["code"], "total_content_too_large")

    def test_revision_uses_canonical_file_specs_and_preserves_task_order(self):
        task = copy_task("a.conf")
        expected = sha256(
            b'[{"content":"value\\n","dest":"a.conf","mode":"0640","type":"copy"}]'
        ).hexdigest()
        self.assertEqual(validate_playbook(playbook(task))["revision"], expected)
        reordered_arguments = {COPY_MODULE: dict(reversed(list(task[COPY_MODULE].items())))}
        reordered_play = [dict(tasks=[reordered_arguments], gather_facts=False, hosts="lab")]
        self.assertEqual(validate_playbook(reordered_play)["revision"], expected)

        other = copy_task("b.conf", mode="0600")
        self.assertNotEqual(
            validate_playbook(playbook(task, other))["revision"],
            validate_playbook(playbook(other, task))["revision"],
        )
        self.assertNotEqual(
            validate_playbook(playbook(copy_task("a.conf", mode="0644")))["revision"], expected
        )
