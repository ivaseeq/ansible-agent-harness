"""Exercise project packaging and validation without invoking Ansible."""

import sys
import sysconfig
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ansible_agent_harness.inventory_runs import read_tree
from ansible_agent_harness.playbook import load_playbook
from ansible_agent_harness.profiles import load_catalog
from ansible_agent_harness.project import project_revision, requirements_match, run_project
from ansible_agent_harness.project_layout import analyze_snapshot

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


class CatalogLabContractTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.profiles = load_catalog(root / "examples/environments.json")
        files = read_tree(root / "tests/fixtures/builtin-local")
        self.local_revision = project_revision(files, "site.yml")
        files["site.yml"] = files["site.yml"].replace("hosts: localhost", "hosts: lab", 1)
        (play,) = load_playbook(files["site.yml"])
        self.assertEqual((play["hosts"], play["connection"]), ("lab", "local"))
        # A worker-local path token only. The fake backend never opens it.
        self.output = f"/tmp/harness-fixture-{uuid4().hex}"
        self.request = {
            "files": files,
            "entrypoint": "site.yml",
            "operation": "preview",
            "args": ["--limit", "lab", "--extra-vars", f"fixture_dir={self.output}"],
        }

    def preview(self, profile, reported_hosts):
        def backend(directory, inventory, entrypoint, args, **options):
            self.assertEqual(read_tree(directory), self.request["files"])
            self.assertEqual(entrypoint, "site.yml")
            self.assertEqual(options["requested_operation"], "preview")
            self.assertEqual(
                args,
                [
                    "--check",
                    "--diff",
                    "--limit",
                    "lab",
                    "--extra-vars",
                    f"fixture_dir={self.output}",
                ],
            )
            local = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}
            self.assertEqual(inventory, {"all": {"hosts": {"lab": local}}})
            return {
                "status": "passed",
                "effective_mode": "check",
                "hosts": {host: {"failures": 0, "dark": 0} for host in reported_hosts},
            }

        with patch("ansible_agent_harness.project.run_native", side_effect=backend) as run:
            result = run_project(self.request, lambda: self.profiles[profile], lambda: False)
        run.assert_called_once()
        self.assertFalse(run.call_args.args[0].exists())
        return result

    def test_exact_lab_preview(self):
        revision = project_revision(self.request["files"], "site.yml")
        self.assertNotEqual(revision, self.local_revision)
        for profile in ("compat", "current"):
            with self.subTest(profile=profile):
                result = self.preview(profile, ["lab"])
                self.assertEqual(result["status"], "passed")
                self.assertEqual(result["revision"], revision)
                self.assertEqual(result["effective_mode"], "check")
                self.assertEqual([p["phase"] for p in result["phases"]], ["check"])

    def test_catalog_rejects_caller_supplied_inventory_before_backend(self):
        request = {**self.request, "inventory": {"all": {"hosts": {"other": {}}}}}
        with patch("ansible_agent_harness.project.run_native") as backend:
            result = run_project(request, lambda: self.profiles["current"], lambda: False)
        backend.assert_not_called()
        self.assertEqual(result, {"status": "invalid", "errors": [{"code": "invalid_project"}]})

    def test_preview_rejects_unexpected_host_outcomes(self):
        for hosts in ([], ["localhost"], ["lab", "other"]):
            with self.subTest(hosts=hosts):
                result = self.preview("current", hosts)
                self.assertEqual(result["status"], "failed")
                (phase,) = result["phases"]
                self.assertEqual(phase["errors"], [{"code": "unexpected_host_outcomes"}])


class BuiltinLocalTest(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_schema_and_snapshot_only(self):
        # Discovery only. The execution contract expects a lab host, not localhost.
        root = Path(__file__).resolve().parents[1]
        catalog = root / "examples/environments.json"
        profiles = load_catalog(catalog)
        files = read_tree(root / "tests/fixtures/builtin-local")
        entry = "site.yml"
        documents = {
            name: load_playbook(body) for name, body in files.items() if name.endswith(".yml")
        }
        (play,) = documents[entry]
        self.assertEqual(documents["requirements.yml"], {"collections": []})
        self.assertEqual((play["hosts"], play["connection"]), ("localhost", "local"))
        with TemporaryDirectory() as tmp:
            params = StdioServerParameters(
                command=str(Path(sysconfig.get_path("scripts")) / "ansible-harness-stdio"),
                args=["--catalog", str(catalog), "--history", str(Path(tmp) / "history.db")],
                env={"HOME": tmp},
            )
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                schema = next(tool.inputSchema for tool in tools if tool.name == "run_project")

        included = "roles/message/tasks/render.yml"
        edited = {**files, included: files[included] + "# revision probe\n"}
        self.assertNotEqual(project_revision(files, entry), project_revision(edited, entry))
        validator = Draft202012Validator(schema)
        for profile in ("compat", "current"):
            with self.subTest(profile=profile):
                snapshot = {"files": files, "entrypoint": entry}
                validator.validate({**snapshot, "profile": profile, "operation": "preview"})
                info = analyze_snapshot({**snapshot, "stock_profile": profile})
                self.assertEqual(info["status"], "analyzed")
                self.assertEqual(info["selection"]["profile"], profile)
                self.assertTrue(info["layout"]["project_root"]["roles"])
                self.assertTrue(
                    requirements_match(files["requirements.yml"], profiles[profile]["collections"])
                )
                self.assertEqual(
                    project_revision(files, entry),
                    "527b605fd086efbc5b984a8fa27c46378fe33a02d78ca7518606944fd50da88a",
                )
