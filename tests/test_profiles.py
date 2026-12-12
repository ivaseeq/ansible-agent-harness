import asyncio
import json
import os
import subprocess
import sysconfig
import tempfile
import unittest
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from ansible_agent_harness.client import docker_command

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(
    os.environ.get("HARNESS_TEST_PROFILES"), "Set HARNESS_TEST_PROFILES to exercise Docker builds"
)
class ProfilesTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_catalog_build_and_yaml_operations(self):
        catalog = json.loads((ROOT / "examples/environments.json").read_bytes())
        for entry in catalog.values():
            entry["context"] = str(ROOT)
        catalog["bad"] = {**catalog["current"], "python": "0.0.0"}
        yaml = (ROOT / "examples/copy.yml").read_text()
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "catalog.json"
            incompatible = Path(directory) / "incompatible"
            incompatible.mkdir()
            base = next(
                line
                for line in (ROOT / "Dockerfile").read_text().splitlines()
                if line.endswith(" AS current")
            )
            (incompatible / "Dockerfile").write_text(
                base + "\nRUN --network=none pip install --no-index ansible-core==0.0.0\n",
            )
            catalog["unresolved"] = {**catalog["current"], "context": str(incompatible)}
            policy.write_text(json.dumps(catalog))
            params = StdioServerParameters(
                command=str(Path(sysconfig.get_path("scripts")) / "ansible-harness-stdio"),
                args=["--catalog", str(policy)],
                env={
                    key: os.environ[key]
                    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")
                    if key in os.environ
                },
            )
            async with (
                stdio_client(params) as (read, write),
                ClientSession(
                    read,
                    write,
                    read_timeout_seconds=timedelta(minutes=12),
                ) as client,
            ):
                initialized = await client.initialize()
                self.assertEqual(initialized.protocolVersion, "2025-11-25")
                self.assertEqual(initialized.serverInfo.version, version("ansible-agent-harness"))
                marker = "private_catalog_marker"
                for arguments in ({"content": marker}, {"profile": "current", "content": marker}):
                    with self.subTest(arguments=arguments):
                        with self.assertRaises(McpError) as caught:
                            await client.call_tool(marker, arguments)
                        self.assertEqual(caught.exception.error.code, -32602)
                        self.assertEqual(caught.exception.error.message, "Unknown tool")
                        self.assertIsNone(caught.exception.error.data)
                invalid_catalog = await client.call_tool("list_environments", {"content": marker})
                self.assertTrue(invalid_catalog.isError)
                self.assertEqual(
                    invalid_catalog.structuredContent["errors"][0]["code"], "invalid_tool_arguments"
                )
                self.assertNotIn(marker, invalid_catalog.model_dump_json())
                tools = {item.name: item for item in (await client.list_tools()).tools}
                schema = tools["preview_playbook"].outputSchema
                self.assertEqual(schema["type"], "object")
                self.assertTrue(schema["anyOf"])
                self.assertIn("profile", tools["preview_playbook"].inputSchema["required"])
                for tool in tools.values():
                    Draft202012Validator.check_schema(tool.inputSchema)
                    if tool.outputSchema is not None:
                        Draft202012Validator.check_schema(tool.outputSchema)
                config = await client.call_tool("list_environments")
                self.assertEqual(len(config.structuredContent["profiles"]), 4)
                unknown = await client.call_tool("prepare_environment", {"profile": "missing"})
                self.assertEqual(
                    unknown.structuredContent["errors"][0]["code"], "unknown_environment_profile"
                )
                unprepared = await client.call_tool("describe_copy", {"profile": "current"})
                self.assertTrue(unprepared.isError)
                Draft202012Validator(tools["describe_copy"].outputSchema).validate(
                    unprepared.structuredContent
                )
                self.assertEqual(
                    unprepared.structuredContent["errors"][0]["code"], "environment_not_prepared"
                )
                selection = {
                    k: catalog["current"][k] for k in ("python", "ansible_core", "collections")
                }
                unavailable = await client.call_tool(
                    "prepare_environment",
                    {**selection, "python": "3.11.13", "ansible_core": "2.20.11"},
                )
                self.assertEqual(
                    unavailable.structuredContent["errors"][0]["code"],
                    "environment_version_conflict",
                )
                by_version = await client.call_tool("prepare_environment", selection)
                self.assertEqual(by_version.structuredContent["profile"], "current")
                tested_images = {}
                ids = set()
                revisions = set()
                for profile in ("current", "compat"):
                    args = {"profile": profile}
                    response = await client.call_tool("prepare_environment", args)
                    self.assertFalse(response.isError, response.structuredContent)
                    description = response.structuredContent
                    for field in ("python", "ansible_core", "ansible_runner", "collections"):
                        self.assertEqual(description[field], catalog[profile][field])
                    ids.add(description["environment_id"])
                    tested_images[profile] = description["environment_id"]
                    module = (
                        "ansible.builtin.copy"
                        if profile == "current"
                        else "ansible.posix.synchronize"
                    )
                    discovered = await client.call_tool(
                        "search_modules",
                        {
                            **args,
                            "query": "synchronize",
                            "collection": "ansible.posix",
                        },
                    )
                    self.assertFalse(discovered.isError)
                    self.assertEqual(
                        discovered.structuredContent["environment_id"],
                        description["environment_id"],
                    )
                    matches = [row["module"] for row in discovered.structuredContent["modules"]]
                    self.assertEqual(matches, [] if profile == "current" else [module])
                    documented = await client.call_tool(
                        "describe_module", {**args, "module": module}
                    )
                    self.assertFalse(documented.isError, documented.structuredContent)
                    self.assertEqual(
                        documented.structuredContent["environment_id"],
                        description["environment_id"],
                    )
                    self.assertIn("dest", documented.structuredContent["options"])
                    result = await client.call_tool(
                        "preview_playbook", {**args, "playbook": yaml, "include_diff": True}
                    )
                    self.assertFalse(result.isError, result.structuredContent)
                    report = result.structuredContent
                    self.assertEqual(report["environment_id"], description["environment_id"])
                    revisions.add(report["revision"])
                    (phase,) = report["phases"]
                    self.assertEqual(phase["phase"], "check")
                    self.assertEqual(phase["postcondition"]["expected"], "absent")
                    self.assertIn("owner=", phase["diff"]["copy-1"][0]["after"])
                    invalid = await client.call_tool("preview_playbook", {**args, "playbook": []})
                    self.assertTrue(invalid.isError)
                    Draft202012Validator(schema).validate(invalid.structuredContent)
                    self.assertEqual(
                        invalid.structuredContent["environment_id"], description["environment_id"]
                    )
                    result = await client.call_tool("apply_playbook", {**args, "playbook": yaml})
                    self.assertFalse(result.isError, result.structuredContent)
                    (phase,) = result.structuredContent["phases"]
                    self.assertEqual(phase["phase"], "apply")
                    self.assertEqual(phase["postcondition"]["expected"], "exact")
                    self.assertNotIn("owner=", json.dumps(result.structuredContent))
                    directory = ROOT / "examples/project"
                    files = {
                        p.relative_to(directory).as_posix(): p.read_text()
                        for p in directory.rglob("*")
                        if p.is_file()
                    }
                    literal = 'price=$5, quote="hi", slash=\\tmp\nsecond line'
                    files["roles/message/tasks/main.yml"] += (
                        "\n- name: Check exact variable bytes\n  ansible.builtin.assert:\n    that: fixture_text == expected_text\n"
                    )
                    files["roles/message/defaults/main.yml"] = json.dumps(
                        {"expected_text": literal}
                    )
                    native_args = {
                        **args,
                        "files": files,
                        "entrypoint": "site.yml",
                        "operation": "test",
                        "args": [
                            "--tags",
                            "message",
                            "--limit",
                            "lab",
                            "--force-handlers",
                            "--extra-vars",
                            json.dumps({"fixture_text": literal}, ensure_ascii=False),
                        ],
                    }
                    native = await client.call_tool("run_project", native_args)
                    if profile == "compat":
                        self.assertFalse(native.isError, native.structuredContent)
                        phases = native.structuredContent["phases"]
                        self.assertEqual(
                            [item["phase"] for item in phases], ["check", "apply", "repeat"]
                        )
                        self.assertEqual([item["counts"]["changed"] for item in phases], [3, 3, 0])
                        self.assertEqual(native.structuredContent["requested_operation"], "test")
                        self.assertEqual(native.structuredContent["effective_mode"], "unknown")
                        self.assertEqual(
                            [p["effective_mode"] for p in phases], ["check", "apply", "apply"]
                        )
                        for args, mode in [
                            (["--check"], "check"),
                            (["-C"], "check"),
                            (["--syntax-check"], "informational"),
                            (["--list-hosts"], "informational"),
                        ]:
                            invocation = {
                                **native_args,
                                "operation": "apply",
                                "args": [*native_args["args"], *args],
                            }
                            result = await client.call_tool("run_project", invocation)
                            self.assertFalse(result.isError, result.structuredContent)
                            self.assertEqual(result.structuredContent["effective_mode"], mode)
                        slow = {
                            **native_args,
                            "operation": "apply",
                            "args": [],
                            "files": {
                                "site.yml": "- hosts: lab\n  gather_facts: false\n"
                                "  tasks:\n    - ansible.builtin.command: /bin/true\n"
                                "    - ansible.builtin.command: sleep 30\n"
                            },
                        }
                        running = asyncio.create_task(client.call_tool("run_project", slow))
                        for _ in range(80):
                            await asyncio.sleep(0.15)
                            rows = (await client.call_tool("list_runs", {})).structuredContent[
                                "runs"
                            ]
                            if rows[0]["execution_state"] == "running":
                                rid = rows[0]["run_id"]
                                events = (
                                    await client.call_tool(
                                        "get_run_events",
                                        {
                                            "run_id": rid,
                                        },
                                    )
                                ).structuredContent
                                if events.get("phases") and events["phases"][0]["tasks"]:
                                    break
                        else:
                            self.fail("The worker did not report its first task")
                        await client.call_tool("cancel_run", {"run_id": rid})
                        canceled = await asyncio.wait_for(running, 15)
                        self.assertTrue(canceled.isError)
                        self.assertEqual(canceled.structuredContent["status"], "canceled")
                        self.assertTrue(
                            canceled.structuredContent["phases"][0]["tasks"][0]["changed"]
                        )
                        miss = await client.call_tool(
                            "run_project",
                            {
                                **native_args,
                                "operation": "apply",
                                "args": ["--limit", "missing"],
                            },
                        )
                        self.assertTrue(miss.isError)
                        self.assertEqual(
                            miss.structuredContent["phases"][0]["errors"],
                            [{"code": "no_host_outcomes"}],
                        )
                        self.assertNotIn("price=", native.model_dump_json())
                        command = docker_command(description["environment_id"])
                        command[-1:-1] = ["--entrypoint", "python"]
                        direct = subprocess.run(
                            [*command, "-I", "-c", (ROOT / "tests/project_cli.py").read_text()],
                            input=json.dumps(native_args),
                            capture_output=True,
                            text=True,
                            timeout=150,
                        )
                        self.assertEqual(direct.returncode, 0, direct.stderr)
                        self.assertEqual(
                            [item["counts"] for item in phases], json.loads(direct.stdout)
                        )
                    else:
                        self.assertTrue(native.isError)
                        self.assertEqual(
                            native.structuredContent["errors"][0]["code"],
                            "collection_version_mismatch",
                        )
                extra = {
                    **selection,
                    "ansible_core": "2.20.11",
                    "python": "3.13.17",
                    "collections": {"ansible.posix": "2.1.0"},
                }
                resolved = await client.call_tool("prepare_environment", extra)
                self.assertFalse(resolved.isError, resolved.structuredContent)
                again = await client.call_tool("prepare_environment", extra)
                self.assertEqual(resolved.structuredContent, again.structuredContent)
                receipt = resolved.structuredContent
                self.assertEqual(receipt["ansible_core"], "2.20.11")
                self.assertEqual(receipt["python"], "3.13.17")
                self.assertNotIn(receipt["environment_id"], ids)
                self.assertEqual(receipt["collections"], extra["collections"])
                doc = await client.call_tool(
                    "describe_module",
                    {"profile": receipt["profile"], "module": "ansible.posix.mount"},
                )
                self.assertIn("fstab", doc.structuredContent["options"])
                self.assertEqual(len(ids), 2)
                self.assertEqual(len(revisions), 1)
                mismatch = await client.call_tool("prepare_environment", {"profile": "bad"})
                self.assertTrue(mismatch.isError)
                self.assertEqual(
                    mismatch.structuredContent["errors"][0]["code"], "environment_version_mismatch"
                )
                failed_build = await client.call_tool(
                    "prepare_environment", {"profile": "unresolved"}
                )
                self.assertTrue(failed_build.isError)
                self.assertEqual(
                    failed_build.structuredContent["errors"][0]["code"], "environment_build_failed"
                )
                reused = await client.call_tool("prepare_environment", {"profile": "current"})
                self.assertFalse(reused.isError)
                self.assertEqual(
                    reused.structuredContent["ansible_core"], catalog["current"]["ansible_core"]
                )

                if record := os.environ.get("HARNESS_TESTED_PROFILES"):
                    Path(record).write_text(json.dumps(tested_images), encoding="utf-8")
