import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager

from mcp.shared.exceptions import McpError

from ansible_agent_harness.fingerprint import verify_source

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

    async def test_command_executable_in_lab_shell_blocked(self):
        """Command is executable (2.1), shell/raw/script are blocked."""
        # Command playbook passes validation and executes.
        playbook = """\
---
- hosts: lab
  gather_facts: false
  tasks:
    - ansible.builtin.command:
        argv: [/bin/echo, ok]
"""
        async with self.client() as client:
            listed = {tool.name for tool in (await client.list_tools()).tools}
            self.assertTrue({"search_modules", "describe_module"} <= listed)
            # Command is not a standalone MCP tool — it's a module in playbooks.
            self.assertNotIn(COMMAND, listed)

            result = await client.call_tool("describe_module", {"module": COMMAND})
            doc = self.structured(result, "ok")
            self.assertIn("argv", doc["options"])
            self.assertTrue(doc["executable_in_lab"], "command must be executable_in_lab")

            # Command playbook validates.
            result = await client.call_tool("validate_playbook", {"playbook": playbook})
            self.assertFalse(result.isError)
            validated = result.structuredContent
            self.assertEqual(validated["status"], "valid")
            self.assertIn("revision", validated)

            # Shell playbook is blocked.
            shell_playbook = playbook.replace("ansible.builtin.command", "ansible.builtin.shell")
            shell_result = await client.call_tool("validate_playbook", {"playbook": shell_playbook})
            invalid = self.structured(shell_result, "invalid")
            self.assertEqual(invalid["errors"][0]["code"], "module_not_executable_in_lab")

            # Unknown module name raises McpError.
            with self.assertRaises(McpError) as caught:
                await client.call_tool(MARKER, {"argv": ["/bin/false", MARKER]})
            self.assertEqual(caught.exception.error.code, -32602)
            self.assertEqual(caught.exception.error.message, "Unknown tool")
            self.assertIsNone(caught.exception.error.data)

            info = self.structured(await client.call_tool("environment_info"), "ok")
            self.assertIn("source_fingerprint", info)
            self.assertEqual(
                len(info["source_fingerprint"]), 64, "source_fingerprint must be SHA-256"
            )
            self.assertIn("executable_modules", info)
            self.assertIn("ansible.builtin.command", info["executable_modules"])

    async def test_source_fingerprint_matches_working_tree(self):
        """Fail if the image's code differs from the working tree."""
        from pathlib import Path

        from ansible_agent_harness.server import source_fingerprint

        worktree = Path(__file__).resolve().parents[1] / "ansible_agent_harness"
        expected = source_fingerprint(worktree)
        self.assertEqual(source_fingerprint(), expected, "Reinstall the wheel from this checkout.")
        async with self.client() as client:
            info = self.structured(await client.call_tool("environment_info"), "ok")
            verify_source(info, expected)


class StaleImageTests(unittest.TestCase):
    def test_missing_or_mismatched_source_refuses_image(self):
        for field, reason in (({}, "missing"), ({"source_fingerprint": "0" * 64}, "mismatched")):
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(ValueError, reason + ".*Rebuild"),
            ):
                verify_source(field, "1" * 64)
