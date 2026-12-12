"""Installed MCP acceptance for run modes, redaction and lifecycle."""

import asyncio
import json
import os
import signal
import sys
import sysconfig
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from ansible_agent_harness.execution import effective_mode
from ansible_agent_harness.history import RunHistory


class InstalledRunTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.history = self.root / "runs.sqlite3"
        self.target = self.root / "target"
        self.stderr = self.root / "stderr"
        inventory = self.root / "inventory.json"
        inventory.write_text(
            json.dumps(
                {
                    "local": {
                        "hosts": {
                            "fixture": {
                                "ansible_connection": "local",
                                "ansible_python_interpreter": sys.executable,
                            }
                        }
                    }
                }
            )
        )
        self.params = StdioServerParameters(
            command=str(Path(sysconfig.get_path("scripts")) / "ansible-harness-stdio"),
            args=[
                "--workspace",
                str(self.root),
                "--inventory",
                str(inventory),
                "--history",
                str(self.history),
            ],
        )

    def play(self, *tasks, hosts="fixture"):
        (self.root / "site.json").write_text(
            json.dumps(
                [
                    {
                        "hosts": hosts,
                        "gather_facts": False,
                        "tasks": tasks,
                    }
                ]
            )
        )

    @asynccontextmanager
    async def session(self, params=None):
        with self.stderr.open("a+") as errlog:
            async with stdio_client(params or self.params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    yield client

    async def call(self, client, name, args):
        reply = await client.call_tool(name, args)
        data = reply.structuredContent
        self.assertEqual(json.loads(reply.content[0].text), data)
        return data

    async def run_play(self, client, **args):
        return await self.call(client, "run_playbook", {"entrypoint": "site.json", **args})

    def copy(self, content, **task):
        return {"ansible.builtin.copy": {"dest": str(self.target), "content": content}, **task}

    async def test_m01_to_m08_native_modes(self):
        payload = "fixture bytes\n"
        self.play(self.copy(payload))
        async with self.session() as client:
            for options, requested in [
                ({"preview": True}, "preview"),
                ({"args": ["--check"]}, "apply"),
                ({"args": ["-C"]}, "apply"),
            ]:
                with self.subTest(options=options):
                    report = await self.run_play(client, **options)
                    self.assertEqual(report["status"], "passed", report)
                    self.assertEqual(report["requested_operation"], requested)
                    self.assertEqual(report["effective_mode"], "check")
                    self.assertFalse(self.target.exists())
            for args in (["--syntax-check"], ["--list-hosts"]):
                report = await self.run_play(client, args=args)
                self.assertEqual(report["status"], "passed", report)
                self.assertEqual(report["effective_mode"], "informational")
                self.assertEqual(report["hosts"], {})
                self.assertFalse(self.target.exists())
            report = await self.run_play(client, args=["--extra-vars", '{"value":"--check"}'])
            self.assertEqual(report["effective_mode"], "apply")
            self.assertEqual(self.target.read_bytes(), payload.encode())
            report = await self.run_play(client)
            self.assertEqual(report["effective_mode"], "apply")
            self.assertEqual(report["hosts"]["fixture"]["changed"], 0)
            self.play(self.copy("forced\n", check_mode=False))
            report = await self.run_play(client, preview=True)
            self.assertEqual(report["effective_mode"], "check")
            self.assertTrue(report["tasks"][0]["changed"])
            self.assertEqual(self.target.read_bytes(), b"forced\n")
            for hosts, options in [("absent", {}), ("fixture", {"args": ["--limit", "absent"]})]:
                self.play(self.copy("unscheduled"), hosts=hosts)
                report = await self.run_play(client, **options)
                self.assertEqual(report["errors"], [{"code": "no_host_outcomes"}], report)

    async def test_d01_to_d07_redacted_diagnostics_and_output_bound(self):
        markers = {
            label: f"{label}-{uuid4().hex}"
            for label in (
                "hidden-success",
                "hidden-failure",
                "stdout",
                "stderr",
                "diff",
                "normal-error",
            )
        }

        def cmd(script, **task):
            return {"ansible.builtin.shell": script, **task}

        cases = [
            (cmd(f"echo {markers['hidden-success']}", no_log=True), True, "passed"),
            (cmd(f"echo {markers['hidden-failure']} >&2; exit 2", no_log=True), True, "failed"),
            (cmd(f"echo {markers['stdout']}; echo {markers['stderr']} >&2"), False, "passed"),
            (self.copy(markers["diff"]), False, "passed"),
            (cmd(f"echo {markers['normal-error']}; exit 4"), False, "failed"),
        ]
        async with self.session() as client:
            for index, (task, opt_in, expected) in enumerate(cases):
                self.play(task)
                report = await self.run_play(
                    client, include_output=opt_in, args=["--diff"] if index == 3 else []
                )
                self.assertEqual(report["status"], expected, report)
                saved = await self.call(client, "get_run", {"run_id": report["run_id"]})
                for marker in markers.values():
                    self.assertNotIn(marker, json.dumps([report, saved]))
                if expected == "failed":
                    outcome = report["tasks"][0]
                    self.assertEqual(outcome["category"], "task_failed")
                    self.assertEqual(outcome["host"], "fixture")
                    self.assertEqual(outcome["task"], 1)
            self.play(cmd(f'{sys.executable} -c \'print("x" * 20000 + "visible")\''))
            report = await self.run_play(client, include_output=True)
            self.assertTrue(report["output_truncated"], report)
            self.assertLessEqual(len(report["output_tail"].encode()), 16384)
            self.assertTrue(report["output_tail"].endswith("visible"))
            saved = await self.call(client, "get_run", {"run_id": report["run_id"]})
            self.assertNotIn("visible", json.dumps(saved))
        for marker in markers.values():
            self.assertNotIn(marker, self.stderr.read_text())
            self.assertNotIn(marker.encode(), self.history.read_bytes())

    async def wait_for(self, client, predicate):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            report = await self.call(client, "list_runs", {})
            if report["runs"] and predicate(report["runs"][0]):
                return report["runs"][0]
            await asyncio.sleep(0.05)
        self.fail("Expected state did not appear")

    def counter_play(self):
        self.play(
            {"ansible.builtin.shell": f"printf x >> {self.target}"},
            {"ansible.builtin.command": {"argv": ["sleep", "30"]}},
        )

    async def test_c02_c03_c06_cancel_and_partial_outcomes(self):
        self.counter_play()
        async with self.session() as client:
            request_id = client._request_id
            call = asyncio.create_task(self.run_play(client))
            while client._request_id == request_id:
                await asyncio.sleep(0)
            row = await self.wait_for(client, lambda run: run["execution_state"] == "running")
            run_id = row["run_id"]
            deadline = time.monotonic() + 10
            while True:
                state = await self.call(client, "get_run", {"run_id": run_id})
                if state["report"].get("tasks"):
                    break
                if time.monotonic() >= deadline:
                    self.fail("No partial outcomes recorded")
                await asyncio.sleep(0.05)
            busy = await self.run_play(client)
            self.assertEqual(busy["errors"], [{"code": "runner_busy"}])
            await client.send_notification(
                types.ClientNotification(
                    types.CancelledNotification(
                        params=types.CancelledNotificationParams(requestId=request_id),
                    )
                )
            )
            with self.assertRaises(McpError):
                await call
            row = await self.wait_for(
                client, lambda run: run["execution_state"] in ("cancel_requested", "canceled")
            )
            self.assertEqual(row["wait_state"], "canceled")
            row = await self.wait_for(client, lambda run: run["execution_state"] == "canceled")
            result = await self.call(client, "get_run_events", {"run_id": run_id})
            self.assertTrue(result["tasks"][0]["changed"])
            self.assertEqual(self.target.read_bytes(), b"x")

    async def test_c05_timeout_keeps_partial_results(self):
        self.counter_play()
        async with self.session() as client:
            result = await self.run_play(client, timeout=5)
            self.assertEqual(result["status"], "timed_out", result)
            self.assertTrue(result["tasks"][0]["changed"])
            self.assertFalse(result["hosts_complete"])
            self.assertEqual(self.target.read_bytes(), b"x")
        async with self.session() as client:
            saved = await self.call(client, "get_run", {"run_id": result["run_id"]})
            self.assertEqual(saved["execution_state"], "timed_out")
            self.assertTrue(saved["report"]["tasks"][0]["changed"])

    async def test_c07_installed_launcher_restart_requires_reconciliation(self):
        self.play(
            {"ansible.builtin.shell": f"printf x >> {self.target}"},
            {"ansible.builtin.command": {"argv": ["sleep", "8"]}},
        )
        pid_file = self.root / "launcher.pid"
        wrapper = (
            "import os, sys; from pathlib import Path; "
            "Path(sys.argv[1]).write_text(str(os.getpid())); "
            "os.execv(sys.argv[2], sys.argv[2:])"
        )
        launch = StdioServerParameters(
            command=sys.executable,
            args=["-c", wrapper, str(pid_file), self.params.command, *self.params.args],
        )
        async with self.session(launch) as client:
            pending = asyncio.create_task(self.run_play(client))
            try:
                row = await self.wait_for(client, lambda run: run["execution_state"] == "running")
                run_id = row["run_id"]
                deadline = time.monotonic() + 10
                while True:
                    record = await self.call(client, "get_run", {"run_id": run_id})
                    if record["report"].get("tasks"):
                        break
                    if time.monotonic() > deadline:
                        self.fail("Counter result was not saved")
                    await asyncio.sleep(0.05)
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
            finally:
                await asyncio.gather(pending, return_exceptions=True)
        async with self.session() as client:
            saved = await self.call(client, "get_run", {"run_id": run_id})
            self.assertEqual(saved["execution_state"], "unknown")
            self.assertEqual(saved["wait_state"], "disconnected")
            self.assertTrue(saved["requires_reconciliation"])
            self.assertTrue(saved["report"]["tasks"][0]["changed"])
            blocked = await self.run_play(client)
            self.assertEqual(blocked["errors"], [{"code": "reconciliation_required"}])
            self.assertEqual(self.target.read_bytes(), b"x")


class HistoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "history.sqlite3"
        self.history = RunHistory("fixture", self.path)

    async def test_c01_c02_cancel_before_launch_and_pending_confirmation(self):
        # Hold the thread executor so the durable queued row can be canceled first.
        from unittest.mock import patch

        ready = Event()
        proceed = Event()
        original = asyncio.to_thread

        async def delayed(function):
            ready.set()
            await original(proceed.wait, 5)
            return await original(function)

        def should_not_run(*_):
            self.fail("Canceled work was dispatched")

        with patch("ansible_agent_harness.history.asyncio.to_thread", delayed):
            task = asyncio.create_task(self.history.run("apply", should_not_run))
            await original(ready.wait, 5)
            row = self.history.query("list_runs", {})["runs"][0]
            self.assertEqual(row["execution_state"], "queued")
            self.history.query("cancel_run", {"run_id": row["run_id"]})
            proceed.set()
            canceled = await task
        self.assertEqual(canceled["errors"], [{"code": "canceled_before_start"}])

        running, finish = Event(), Event()

        def executor(*_):
            running.set()
            finish.wait(5)
            return {"status": "canceled"}

        task = asyncio.create_task(self.history.run("apply", executor))
        self.assertTrue(await original(running.wait, 5))
        row = self.history.query("list_runs", {})["runs"][0]
        args = {"run_id": row["run_id"]}
        self.assertEqual(
            self.history.query("cancel_run", args)["execution_state"], "cancel_requested"
        )
        self.assertEqual(
            (await self.history.run("apply", should_not_run))["errors"], [{"code": "runner_busy"}]
        )
        finish.set()
        self.assertEqual((await task)["execution_state"], "canceled")

    async def test_c04_c07_unknown_no_retry_and_restart(self):
        counter = self.path.parent / "writes"

        def disconnect(_id, _cancel, progress):
            with counter.open("a") as stream:
                stream.write("x")
            progress({"tasks": [{"task": 1, "host": "fixture", "changed": True}]})
            raise OSError("worker disconnected")

        run = await self.history.run("apply", disconnect)
        self.assertEqual(run["execution_state"], "unknown")
        reopened = RunHistory("fixture", self.path)
        blocked = await reopened.run("apply", disconnect)
        self.assertEqual(blocked["errors"], [{"code": "reconciliation_required"}])
        self.assertEqual(counter.read_bytes(), b"x")

        with reopened.db() as db:
            db.execute(
                "UPDATE runs SET state='running', wait_state='waiting' WHERE id=?", (run["run_id"],)
            )
        recovered = RunHistory("fixture", self.path)
        row = recovered.query("get_run", {"run_id": run["run_id"]})
        self.assertEqual(row["wait_state"], "disconnected")
        self.assertEqual(row["execution_state"], "unknown")
        self.assertTrue(row["requires_reconciliation"])
        self.assertTrue(row["report"]["tasks"][0]["changed"])
        self.assertEqual(counter.read_bytes(), b"x")

    def test_idle_history_read_does_not_take_execution_lease(self):
        from unittest.mock import patch

        with patch.object(
            self.history, "lease", side_effect=AssertionError("History reader took the lease")
        ):
            self.assertEqual(self.history.query("list_runs", {})["runs"], [])

    async def test_c08_replay_restores_interrupted_history_from_signed_receipt(self):
        run_id = uuid4().hex

        def replay(*_):
            return {
                "run_id": run_id,
                "delivery": "existing",
                "status": "passed",
                "effective_mode": "apply",
            }

        self.assertEqual((await self.history.run("apply", replay))["run_id"], run_id)
        with self.history.db() as db:
            db.execute(
                "UPDATE runs SET state='running', wait_state='waiting' WHERE id=?", (run_id,)
            )
        args = {"run_id": run_id}
        self.assertEqual(self.history.query("get_run", args)["execution_state"], "unknown")
        self.history.query("reconcile_run", args)
        self.assertEqual((await self.history.run("apply", replay))["run_id"], run_id)
        saved = self.history.query("get_run", args)
        self.assertEqual(saved["execution_state"], "passed")
        self.assertEqual(saved["wait_state"], "disconnected")
        self.assertEqual(len(self.history.query("list_runs", {})["runs"]), 1)

    def test_native_flag_parser_preserves_unusual_tokens(self):
        self.assertEqual(effective_mode("site.yml", ["-Cv"], None), "check")
        self.assertEqual(effective_mode("site.yml", ["--tags=--check"], None), "apply")
        self.assertEqual(effective_mode("site.yml", ["--invalid"], None), "unknown")
