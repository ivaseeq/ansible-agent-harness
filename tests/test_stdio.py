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
from uuid import uuid4

IMAGE = os.environ.get("HARNESS_TEST_IMAGE")
FILENAME = "private-destination-marker.txt"
MARKER = "PRIVATE_CONTENT_MARKER"
CONTENT = MARKER + ' Привет\x00 {{ "rendered" }}\r\nowner="ops" price=$5 path=C:\\staging\n'


def playbook(**overrides):
    args = {"dest": FILENAME, "content": CONTENT, "mode": "0640", **overrides}
    return [{"hosts": "lab", "tasks": [{"ansible.builtin.copy": args}]}]


@unittest.skipUnless(IMAGE, "Set HARNESS_TEST_IMAGE to a pinned local image ID")
class StdioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from ansible_agent_harness.client import session

        self.assertRegex(IMAGE, r"\Asha256:[0-9a-f]{64}\Z")
        self.session = session

    async def test_installed_launcher_initializes_and_lists_tools(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        command = Path(sysconfig.get_path("scripts")) / "ansible-harness-stdio"
        params = StdioServerParameters(
            command=str(command),
            args=["--image", IMAGE],
            env={
                key: os.environ[key]
                for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")
                if key in os.environ
            },
        )
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write, read_timeout_seconds=timedelta(seconds=45)) as client,
        ):
            initialized = await client.initialize()
            self.assertEqual(initialized.protocolVersion, "2025-11-25")
            self.assertIsNotNone(initialized.capabilities.tools)
            self.assertEqual(initialized.serverInfo.version, version("ansible-agent-harness"))
            tools = {tool.name for tool in (await client.list_tools()).tools}
            self.assertIn("environment_info", tools)
            self.assertIn("preview_playbook", tools)
            self.structured(await client.call_tool("environment_info"), "ok")

    def structured(self, result, status, *, errors=False):
        self.assertEqual(result.isError, errors)
        data = result.structuredContent
        self.assertIsInstance(data, dict)
        self.assertEqual(data["status"], status, data)
        self.assertEqual(data["environment_id"], IMAGE)
        self.assertNotIn("files", data)
        (text,) = result.content
        self.assertEqual(text.type, "text")
        self.assertEqual(json.loads(text.text), data)
        for marker in (MARKER, FILENAME):
            self.assertNotIn(marker, text.text)
            self.assertNotIn(marker, json.dumps(data))
        return data

    async def test_cancel_via_mcp_keeps_active_runner_separate_from_retry(self):
        from mcp import types
        from mcp.shared.exceptions import McpError

        payload = playbook()
        payload[0]["tasks"] = [
            playbook(dest=f"cancel-{index}.txt")[0]["tasks"][0] for index in range(16)
        ]
        async with self.session(IMAGE) as client:
            request_id = (
                client._request_id
            )  # SDK закреплён. Уведомление ссылается на ID запроса JSON-RPC.
            running = asyncio.create_task(client.call_tool("test_playbook", {"playbook": payload}))
            try:
                await asyncio.sleep(0)
                async with asyncio.timeout(10):
                    while True:
                        probe = await client.call_tool("validate_playbook", {"playbook": []})
                        if probe.structuredContent["errors"][0]["code"] == "lab_busy":
                            break
                        await asyncio.sleep(0.05)
                await client.send_notification(
                    types.ClientNotification(
                        types.CancelledNotification(
                            params=types.CancelledNotificationParams(requestId=request_id),
                        )
                    )
                )
                with self.assertRaisesRegex(McpError, "Request cancelled"):
                    await running
                busy_probe = await client.call_tool("validate_playbook", {"playbook": []})
                self.assertEqual(busy_probe.structuredContent["errors"][0]["code"], "lab_busy")
                async with asyncio.timeout(90):
                    while True:
                        probe = await client.call_tool("validate_playbook", {"playbook": []})
                        if probe.structuredContent["status"] == "invalid":
                            break
                        await asyncio.sleep(0.1)
                result = await client.call_tool(
                    "apply_playbook", {"playbook": playbook(dest="cancel-0.txt")}
                )
                report = self.structured(result, "passed")
                (phase,) = report["phases"]
                self.assertEqual(phase["hosts"]["lab"]["changed"], 1)
            finally:
                if not running.done():
                    running.cancel()
                    await asyncio.gather(running, return_exceptions=True)

    async def test_runner_resource_failure_is_redacted_and_container_is_removed(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from ansible_agent_harness.client import docker_command, docker_local

        name = f"ansible-harness-test-{uuid4().hex}"
        executable, *args = docker_command(IMAGE)
        position = args.index("--pids-limit=96")
        args[position : position + 1] = ["--pids-limit=7", "--name", name]
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
            async with (
                stdio_client(
                    StdioServerParameters(command=executable, args=args), errlog=stderr
                ) as (read, write),
                ClientSession(read, write, read_timeout_seconds=timedelta(seconds=45)) as client,
            ):
                await client.initialize()
                result = await client.call_tool("apply_playbook", {"playbook": playbook()})
                report = self.structured(result, "failed", errors=True)
                (phase,) = report["phases"]
                self.assertEqual(phase["postcondition"]["status"], "failed")
                self.assertTrue(phase["errors"])
            stderr.seek(0)
            self.assertNotIn(MARKER, stderr.read())
        async with asyncio.timeout(10):
            while True:
                running = await asyncio.to_thread(
                    subprocess.check_output,
                    [*docker_local(), "container", "ls", "-aq", "--filter", f"name=^/{name}$"],
                    text=True,
                )
                if not running.strip():
                    break
                await asyncio.sleep(0.1)

    async def test_parallel_clients_use_independent_targets(self):
        async def apply(content):
            async with self.session(IMAGE) as client:
                result = await client.call_tool(
                    "apply_playbook", {"playbook": playbook(content=content)}
                )
                return self.structured(result, "passed")

        first, second = await asyncio.gather(apply("first"), apply("second"))
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertNotEqual(first["revision"], second["revision"])
        for result in (first, second):
            (phase,) = result["phases"]
            self.assertEqual(phase["hosts"]["lab"]["changed"], 1)
            self.assertEqual(phase["postcondition"]["status"], "passed")

    async def test_tool_schemas_and_literal_file_convergence(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        command = Path(sysconfig.get_path("scripts")) / "ansible-harness-stdio"
        self.assertTrue(command.is_file(), "Install ansible-harness-stdio in the test environment")
        launch = StdioServerParameters(
            command=str(command),
            args=["--image", IMAGE],
            env={
                key: os.environ[key]
                for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")
                if key in os.environ
            },
        )
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
            async with (
                stdio_client(launch, errlog=stderr) as (read, write),
                ClientSession(
                    read,
                    write,
                    read_timeout_seconds=timedelta(minutes=4),
                ) as client,
            ):
                await client.initialize()
                listed = {tool.name: tool for tool in (await client.list_tools()).tools}
                no_args = {"describe_copy", "environment_info", "search_modules"}
                playbook_tools = {
                    "validate_playbook",
                    "preview_playbook",
                    "apply_playbook",
                    "test_playbook",
                }
                history = {"list_runs", "get_run", "get_run_events", "cancel_run", "reconcile_run"}
                self.assertEqual(
                    set(listed), no_args | playbook_tools | {"describe_module"} | history
                )
                listed = {name: tool for name, tool in listed.items() if name not in history}
                for name, tool in listed.items():
                    with self.subTest(tool=name):
                        required = (
                            []
                            if name in no_args
                            else ["module" if name == "describe_module" else "playbook"]
                        )
                        self.assertEqual(tool.inputSchema["type"], "object")
                        self.assertEqual(tool.inputSchema["required"], required)
                        self.assertFalse(tool.inputSchema["additionalProperties"])
                        self.assertEqual(tool.outputSchema["type"], "object")
                        self.assertTrue(
                            {"status", "environment_id"} <= set(tool.outputSchema["required"])
                        )

                doc = self.structured(await client.call_tool("describe_copy", {}), "ok")
                self.assertEqual(doc["ansible_core"], "2.20.12")
                self.assertEqual(set(doc["allowed_arguments"]), {"dest", "content", "mode"})
                self.assertEqual(
                    doc["playbook_constraints"]["allowed_modes"], ["0600", "0640", "0644"]
                )
                self.assertIs(doc["options"]["dest"]["required"], True)
                self.assertEqual(doc["options"]["content"]["type"], "str")

                arguments = {"playbook": playbook()}
                validated = self.structured(
                    await client.call_tool("validate_playbook", arguments), "valid"
                )
                self.assertRegex(validated["revision"], r"\A[0-9a-f]{64}\Z")
                run_ids = set()
                for _ in range(2):
                    tested = self.structured(
                        await client.call_tool("test_playbook", arguments), "passed"
                    )
                    self.assertEqual(tested["revision"], validated["revision"])
                    run_ids.add(tested["run_id"])
                    self.assertEqual(
                        [phase["phase"] for phase in tested["phases"]], ["check", "apply", "repeat"]
                    )
                    for phase, changes, condition in zip(
                        tested["phases"], (1, 1, 0), ("absent", "exact", "exact"), strict=True
                    ):
                        with self.subTest(phase=phase["phase"]):
                            self.assertEqual(phase["status"], "passed")
                            self.assertEqual(phase["rc"], 0)
                            self.assertEqual(set(phase["hosts"]), {"lab"})
                            self.assertEqual(phase["hosts"]["lab"]["changed"], changes)
                            (task,) = phase["tasks"]
                            self.assertEqual(task["host"], "lab")
                            self.assertEqual(task["module"], "ansible.builtin.copy")
                            self.assertEqual(task["status"], "ok")
                            self.assertIs(task["changed"], bool(changes))
                            self.assertEqual(
                                phase["postcondition"],
                                {"expected": condition, "status": "passed", "errors": []},
                            )
                self.assertEqual(len(run_ids), 2)
            stderr.seek(0)
            diagnostics = stderr.read()
            self.assertNotIn(MARKER, diagnostics)
            self.assertNotIn(FILENAME, diagnostics)

    async def test_structured_refusals_do_not_echo_input(self):
        typo = playbook(detx=FILENAME)
        del typo[0]["tasks"][0]["ansible.builtin.copy"]["dest"]
        wrong_hosts = playbook()
        wrong_hosts[0]["hosts"] = MARKER
        cases = (
            ({"playbook": typo}, "unknown_argument"),
            ({"playbook": playbook(src=MARKER)}, "unsupported_argument"),
            ({"playbook": playbook(dest=f"../{FILENAME}")}, "invalid_destination"),
            ({"playbook": playbook(mode=MARKER)}, "invalid_mode"),
            ({"playbook": wrong_hosts}, "invalid_hosts"),
            ({"playbook": MARKER}, "invalid_playbook"),
            ({"playbook": playbook(), "extra": MARKER}, "invalid_tool_arguments"),
        )
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
            async with self.session(IMAGE, errlog=stderr) as client:
                for arguments, code in cases:
                    with self.subTest(code=code):
                        result = await client.call_tool("test_playbook", arguments)
                        rejected = self.structured(result, "invalid", errors=True)
                        (error,) = rejected["errors"]
                        self.assertEqual(error["code"], code)
                        self.assertTrue(error["path"].startswith("$"))
                        self.assertNotIn("phases", rejected)
                        self.assertNotIn("run_id", rejected)
                        if code == "unknown_argument":
                            self.assertIn("tasks[0]", error["path"])
                            self.assertEqual(error["suggestion"], "dest")
            stderr.seek(0)
            diagnostics = stderr.read()
            self.assertNotIn(MARKER, diagnostics)
            self.assertNotIn(FILENAME, diagnostics)
