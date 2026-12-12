"""Native Ansible for a trusted operator workspace."""

import asyncio
import os
from importlib.metadata import version
from pathlib import Path

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .execution import run_native
from .history import TOOLS as HISTORY_TOOLS
from .history import RunHistory, history_tools, tool_result
from .server import (
    HARNESS_VERSION,
    describe_module,
    protect_stdio_logs,
    reject_unknown_tools,
    search_modules,
)


def serve_operator(workspace, inventory=None, check_inventory=None, *, history_path=None):
    directory = Path(workspace).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("The operator workspace must be a directory.")
    inventory = Path(inventory).resolve(strict=True) if inventory else None
    check_inventory = Path(check_inventory).resolve(strict=True) if check_inventory else inventory
    server = Server("ansible-operator", version=HARNESS_VERSION)
    history = RunHistory(f"operator:{directory}", history_path)
    definitions = {
        "run_playbook": (
            "Run ansible-playbook as the operator in the configured workspace.",
            {
                "entrypoint": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "preview": {"type": "boolean"},
                "timeout": {"type": "integer", "minimum": 1},
                "include_output": {
                    "type": "boolean",
                    "description": "Return bounded stdout, stderr and messages from non-censored task results.",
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
        ] + history_tools()

    def dispatch(name, arguments):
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

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            if name in HISTORY_TOOLS:
                data = await asyncio.to_thread(history.query, name, arguments)
            elif name == "run_playbook":
                if set(arguments) - definitions[name][1].keys():
                    raise ValueError
                args = arguments.get("args", [])
                entry = arguments["entrypoint"]
                preview = arguments.get("preview", False)
                output = arguments.get("include_output", False)
                timeout = arguments.get("timeout")
                if (
                    type(preview) is not bool
                    or type(output) is not bool
                    or timeout is not None
                    and (type(timeout) is not int or timeout < 1)
                    or not isinstance(entry, str)
                    or not entry
                    or "\x00" in entry
                    or not isinstance(args, list)
                    or not all(isinstance(v, str) and "\x00" not in v for v in args)
                ):
                    raise ValueError
                selected = check_inventory if preview else inventory
                operation = "preview" if preview else "apply"
                data = await history.run(
                    operation,
                    lambda _id, cancel, progress: run_native(
                        directory,
                        str(selected) if selected else None,
                        entry,
                        ["--check", "--diff", *args] if preview else args,
                        cancel=cancel,
                        progress=progress,
                        requested_operation=operation,
                        include_output=output,
                        timeout=timeout,
                    ),
                )
            else:
                data = await asyncio.to_thread(dispatch, name, arguments)
        except (KeyError, TypeError, ValueError):
            data = {"status": "invalid", "errors": [{"code": "invalid_tool_arguments"}]}
        except Exception:
            data = {"status": "error", "errors": [{"code": "runner_error"}]}
        return tool_result(data)

    async def serve():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    protect_stdio_logs()
    reject_unknown_tools(server, definitions.keys() | HISTORY_TOOLS.keys())
    # Let Ansible discovery use the same project-scoped configuration as execution.
    os.chdir(directory)
    asyncio.run(serve())
