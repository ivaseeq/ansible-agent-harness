"""Native Ansible for a trusted operator workspace."""

import asyncio
import json
import os
import shlex
import sysconfig
from collections import deque
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from uuid import uuid4

import ansible_runner
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .server import (
    HARNESS_VERSION,
    describe_module,
    protect_stdio_logs,
    reject_unknown_tools,
    search_modules,
)

COUNTERS = ("ok", "changed", "failures", "dark", "skipped", "rescued", "ignored")


def run_native(directory, inventory, entrypoint, args, *, cancel, include_output=False):
    if (
        not isinstance(entrypoint, str)
        or not entrypoint
        or "\x00" in entrypoint
        or not isinstance(args, list)
        or not all(isinstance(v, str) and "\x00" not in v for v in args)
        or type(include_output) is not bool
    ):
        raise ValueError("Invalid playbook arguments.")
    hosts = {}
    tasks = []
    task_numbers = {}
    truncated = False
    tail = deque()
    size = 0

    def observe(event):
        nonlocal size, truncated
        kind = event.get("event", "")
        if kind in {
            "runner_on_ok",
            "runner_on_failed",
            "runner_on_unreachable",
            "runner_on_skipped",
        }:
            data = event.get("event_data", {})
            if len(tasks) < 256:
                task = task_numbers.setdefault(data.get("task_uuid"), len(task_numbers) + 1)
                tasks.append(
                    {
                        "task": task,
                        "host": data.get("host"),
                        "outcome": kind.removeprefix("runner_on_"),
                        "changed": data.get("res", {}).get("changed") is True,
                    }
                )
            else:
                truncated = True
        if include_output and isinstance(line := event.get("stdout"), str) and line:
            line = line[-16384:].encode()[-16384:]
            tail.append(line)
            size += len(line) + 1
            while size > 65536:
                size -= len(tail.popleft()) + 1
        if event.get("event") == "playbook_on_stats":
            stats = event["event_data"]
            for name in stats.get("processed", {}):
                hosts[name] = {key: stats.get(key, {}).get(name, 0) for key in COUNTERS}
        return False

    with TemporaryDirectory(prefix="harness-runner-") as temp:
        result = ansible_runner.run(
            private_data_dir=temp,
            project_dir=str(directory),
            playbook=entrypoint,
            inventory=str(inventory) if inventory else None,
            cmdline=shlex.join(args),
            envvars={
                "PATH": sysconfig.get_path("scripts")
                + os.pathsep
                + os.environ.get("PATH", os.defpath)
            },
            quiet=True,
            settings={"suppress_output_file": True, "pexpect_timeout": 1},
            cancel_callback=cancel,
            event_handler=observe,
        )
        report = {
            "status": "passed" if result.rc == 0 and result.status == "successful" else "failed",
            "runner_status": result.status,
            "rc": result.rc,
            "hosts": hosts,
            "tasks": tasks,
            "tasks_truncated": truncated,
        }
        informational = {
            "--list-hosts",
            "--list-tasks",
            "--list-tags",
            "--syntax-check",
            "--help",
            "-h",
            "--version",
        }
        if report["status"] == "passed" and not hosts and informational.isdisjoint(args):
            report.update(status="failed", errors=[{"code": "no_host_outcomes"}])
        if include_output:
            report["output_tail"] = b"\n".join(tail).decode(errors="replace")
        return report


def serve_operator(workspace, inventory=None, check_inventory=None):
    directory = Path(workspace).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("The operator workspace must be a directory.")
    inventory = Path(inventory).resolve(strict=True) if inventory else None
    check_inventory = Path(check_inventory).resolve(strict=True) if check_inventory else inventory
    server = Server("ansible-operator", version=HARNESS_VERSION)
    lock = Lock()
    definitions = {
        "run_playbook": (
            "Run ansible-playbook as the operator in the configured workspace.",
            {
                "entrypoint": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "preview": {"type": "boolean"},
                "include_output": {
                    "type": "boolean",
                    "description": "Return the native output tail, which can contain secrets.",
                },
            },
            ["entrypoint"],
        ),
        "describe_module": (
            "Read ansible-doc for a module in this environment.",
            {"module": {"type": "string"}},
            ["module"],
        ),
        "search_modules": (
            "Search modules installed in this environment.",
            {
                "query": {"type": "string"},
                "collection": {"type": "string"},
                "limit": {"type": "integer"},
            },
            [],
        ),
        "environment_info": (
            "Show the operator workspace, inventories and installed runtime versions.",
            {},
            [],
        ),
    }

    @server.list_tools()
    async def list_tools():
        return [
            types.Tool(
                name=name,
                description=description,
                inputSchema={
                    "type": "object",
                    "properties": fields,
                    "required": required,
                    "additionalProperties": False,
                },
            )
            for name, (description, fields, required) in definitions.items()
        ]

    def dispatch(name, arguments, cancelled):
        if set(arguments) - definitions[name][1].keys():
            raise ValueError
        if name == "describe_module":
            data = describe_module(arguments)
            data.pop("executable_in_lab", None)
            return data
        if name == "search_modules":
            return search_modules(arguments)
        if name == "environment_info":
            return {
                "status": "ok",
                "workspace": str(directory),
                "inventory": str(inventory) if inventory else None,
                "check_inventory": str(check_inventory) if check_inventory else None,
                "ansible_core": version("ansible-core"),
                "ansible_runner": version("ansible-runner"),
            }
        args = arguments.get("args", [])
        preview = arguments.get("preview", False)
        if type(preview) is not bool or not isinstance(args, list):
            raise ValueError
        if not lock.acquire(blocking=False):
            return {"status": "error", "errors": [{"code": "runner_busy"}]}
        try:
            return {
                "run_id": uuid4().hex,
                **run_native(
                    directory,
                    check_inventory if preview else inventory,
                    arguments["entrypoint"],
                    ["--check", "--diff", *args] if preview else args,
                    cancel=cancelled.is_set,
                    include_output=arguments.get("include_output", False),
                ),
            }
        finally:
            lock.release()

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        cancelled = Event()
        try:
            data = await asyncio.to_thread(dispatch, name, arguments, cancelled)
        except (KeyError, TypeError, ValueError):
            data = {"status": "invalid", "errors": [{"code": "invalid_tool_arguments"}]}
        except Exception:
            data = {"status": "error", "errors": [{"code": "runner_error"}]}
        finally:
            cancelled.set()
        return types.CallToolResult(
            isError=data["status"] not in {"ok", "passed"},
            structuredContent=data,
            content=[types.TextContent(type="text", text=json.dumps(data))],
        )

    async def serve():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    protect_stdio_logs()
    reject_unknown_tools(server, definitions)
    # Let Ansible discovery use the same project-scoped configuration as execution.
    os.chdir(directory)
    asyncio.run(serve())
