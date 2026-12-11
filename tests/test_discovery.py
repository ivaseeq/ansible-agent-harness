import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager

from mcp.shared.exceptions import McpError

IMAGE = os.environ.get("HARNESS_TEST_IMAGE")
MARKER = "private_discovery_marker"
COPY = "ansible.builtin.copy"
COMMAND = "ansible.builtin.command"


@unittest.skipUnless(IMAGE, "Set HARNESS_TEST_IMAGE to a pinned local image ID")
class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def client(self):
        from ansible_agent_harness.client import session

        self.assertRegex(IMAGE, r"\Asha256:[0-9a-f]{64}\Z")
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
            async with session(IMAGE, errlog=stderr) as client:
                yield client
            stderr.seek(0)
            self.assertNotIn(MARKER, stderr.read())

    def structured(self, result, status):
        self.assertEqual(result.isError, status != "ok")
        data = result.structuredContent
        self.assertIsInstance(data, dict)
        self.assertEqual(data["status"], status, data)
        self.assertEqual(data["environment_id"], IMAGE)
        (chunk,) = result.content
        self.assertEqual(chunk.type, "text")
        self.assertEqual(json.loads(chunk.text), data)
        self.assertNotIn(MARKER, chunk.text)
        return data

    async def test_search_navigates_to_installed_module_documentation(self):
        async with self.client() as client:
            environment = self.structured(await client.call_tool("environment_info", {}), "ok")
            result = await client.call_tool(
                "search_modules", {"query": COPY, "collection": "ansible.builtin"}
            )
            search = self.structured(result, "ok")
            self.assertIs(search["truncated"], False)
            (row,) = search["modules"]
            self.assertEqual(set(row), {"module", "description"})
            self.assertEqual(row["module"], COPY)
            self.assertIsInstance(row["description"], str)
            self.assertTrue(row["description"].strip())
            self.assertLessEqual(len(row["description"]), 240)

            short = await client.call_tool(
                "search_modules", {"query": "file", "collection": "ansible.builtin", "limit": 1}
            )
            ranked = self.structured(short, "ok")
            self.assertIs(ranked["truncated"], True)
            (short_row,) = ranked["modules"]
            self.assertEqual(short_row["module"], "ansible.builtin.file")

            result = await client.call_tool("describe_module", {"module": row["module"]})
            doc = self.structured(result, "ok")
            self.assertEqual(doc["module"], row["module"])
            self.assertEqual(doc["ansible_core"], environment["ansible_core"])
            self.assertIs(doc["options"]["dest"]["required"], True)
            self.assertEqual(doc["options"]["content"]["type"], "str")

    async def test_search_is_bounded_and_filter_can_return_no_matches(self):
        async with self.client() as client:
            limits = (
                ({}, 20),
                ({"collection": "ansible.builtin", "limit": 1}, 1),
                ({"collection": "ansible.builtin", "limit": 50}, 50),
            )
            for arguments, limit in limits:
                with self.subTest(arguments=arguments):
                    result = await client.call_tool("search_modules", arguments)
                    search = self.structured(result, "ok")
                    self.assertIs(search["truncated"], True)
                    self.assertEqual(len(search["modules"]), limit)
                    if "collection" in arguments:
                        self.assertTrue(
                            search["modules"][0]["module"].startswith("ansible.builtin.")
                        )

            for arguments in (
                {"query": MARKER},
                {"query": COPY, "collection": "harness_test.missing"},
            ):
                with self.subTest(arguments=arguments):
                    result = await client.call_tool("search_modules", arguments)
                    search = self.structured(result, "ok")
                    self.assertEqual(search["modules"], [])
                    self.assertIs(search["truncated"], False)

    async def test_invalid_discovery_arguments_and_unknown_module_are_redacted(self):
        bad_searches = (
            {"query": [MARKER]},
            {"query": MARKER * 6},
            {"collection": f"../{MARKER}"},
            {"limit": 0},
            {"limit": 51},
            {"limit": True},
            {"limit": "1"},
            {"extra": MARKER},
        )
        async with self.client() as client:
            for arguments in bad_searches:
                with self.subTest(arguments=arguments):
                    result = await client.call_tool("search_modules", arguments)
                    invalid = self.structured(result, "invalid")
                    (error,) = invalid["errors"]
                    self.assertEqual(error["code"], "invalid_tool_arguments")
                    self.assertNotIn("modules", invalid)

            result = await client.call_tool("describe_module", {"module": f"--{MARKER}"})
            invalid = self.structured(result, "invalid")
            self.assertEqual(invalid["errors"][0]["code"], "invalid_module_name")
            result = await client.call_tool(
                "describe_module", {"module": f"ansible.builtin.{MARKER}"}
            )
            missing = self.structured(result, "error")
            self.assertEqual(missing["errors"][0]["code"], "module_documentation_unavailable")

            listing = await client.call_tool(
                "describe_module",
                {
                    "playbook": [
                        {
                            "hosts": "lab",
                            "tasks": [
                                {COPY: {"dest": "fixture.txt", "content": MARKER, "mode": "0640"}}
                            ],
                        }
                    ]
                },
            )
            refused = self.structured(listing, "invalid")
            self.assertEqual(refused["errors"][0]["code"], "invalid_tool_arguments")
            self.assertNotIn("run_id", refused)

    async def test_documented_command_cannot_run_as_a_tool_or_playbook(self):
        playbook = f"""\
---
- hosts: lab
  gather_facts: false
  tasks:
    - ansible.builtin.command:
        argv: [/bin/false, {MARKER}]
"""
        async with self.client() as client:
            listed = {tool.name for tool in (await client.list_tools()).tools}
            self.assertTrue({"search_modules", "describe_module"} <= listed)
            self.assertNotIn(COMMAND, listed)

            result = await client.call_tool("describe_module", {"module": COMMAND})
            doc = self.structured(result, "ok")
            self.assertIn("argv", doc["options"])

            for name in (COMMAND, MARKER):
                with self.subTest(name=name):
                    with self.assertRaises(McpError) as caught:
                        await client.call_tool(name, {"argv": ["/bin/false", MARKER]})
                    self.assertEqual(caught.exception.error.code, -32602)
                    self.assertEqual(caught.exception.error.message, "Unknown tool")
                    self.assertIsNone(caught.exception.error.data)

            result = await client.call_tool("apply_playbook", {"playbook": playbook})
            refused = self.structured(result, "invalid")
            (error,) = refused["errors"]
            self.assertEqual(error["code"], "invalid_task")
            self.assertEqual(error["path"], "$[0].tasks[0]")
            self.assertNotIn("phases", refused)
            self.assertNotIn("run_id", refused)
            self.structured(await client.call_tool("environment_info"), "ok")
