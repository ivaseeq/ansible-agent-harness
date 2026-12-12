"""MCP interface for literal file tasks on a disposable target."""

import asyncio
import json
import logging
import os
import platform
import re
import subprocess
import sys
from collections.abc import Collection
from importlib.metadata import version
from pathlib import Path
from threading import Event, Lock

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import McpError

from .execution import public_report
from .fingerprint import source_fingerprint
from .lab import run_lab
from .project import PROPERTIES, run_project
from .schema import (
    EXECUTABLE_MODULES,
    describe_copy,
    installed_doc,
    installed_module_index,
    validate_playbook,
)

HARNESS_VERSION = version("ansible-agent-harness")
_SOURCE_FINGERPRINT = source_fingerprint()
server = Server("ansible-agent-harness", version=HARNESS_VERSION)
busy = Lock()
WORKER_CONTROL = "managed_run_state"
managed_cancel = Event()
managed_progress = {}

tools = {
    "environment_info": "Show installed Python, Ansible Core, Runner and collection versions.",
    "describe_copy": "Show installed ansible.builtin.copy arguments and the lab restrictions.",
    "describe_module": (
        "Read installed module documentation by fully qualified name. "
        "executable_in_lab indicates whether the module is listed for restricted lab playbooks."
    ),
    "search_modules": "Search installed Ansible modules by name or short description.",
    "validate_playbook": "Validate a restricted lab playbook and return its SHA-256 revision.",
    "preview_playbook": (
        "Preview a restricted lab playbook with --check --diff. include_diff can reveal file contents."
    ),
    "apply_playbook": "Apply a restricted lab playbook once on a clean target and verify its state.",
    "test_playbook": (
        "Check, apply and repeat a restricted lab playbook on one disposable target."
    ),
}


PROJECT_TOOL = "run_project"
PROJECT_DESCRIPTION = (
    "Run ordinary Ansible playbooks, including ansible.builtin.lineinfile, "
    "in a fresh network-isolated local worker. Use hosts: lab."
)


def project_tool():
    return types.Tool(
        name=PROJECT_TOOL,
        description=PROJECT_DESCRIPTION,
        inputSchema={
            "type": "object",
            "properties": dict(PROPERTIES),
            "required": ["files", "entrypoint", "operation"],
            "additionalProperties": False,
        },
        outputSchema={
            "type": "object",
            "required": ["status", "environment_id"],
            "properties": {"status": {"type": "string"}, "environment_id": {"type": "string"}},
        },
    )


@server.list_tools()
async def list_tools():
    definitions = []
    for name, description in tools.items():
        properties = (
            {}
            if name in {"describe_copy", "environment_info"}
            else {
                "playbook": {
                    "oneOf": [{"type": "string"}, {"type": "array", "minItems": 1, "maxItems": 1}],
                    "description": (
                        "Ansible YAML or JSON with one play. Set hosts: lab and gather_facts: false. "
                        "Accepts ansible.builtin.copy, ansible.builtin.command, ansible.builtin.file "
                        "and ansible.builtin.stat with restricted arguments."
                    ),
                }
            }
        )
        if name == "describe_module":
            properties = {
                "module": {
                    "type": "string",
                    "description": "A fully qualified namespace.collection.module name.",
                }
            }
        required = list(properties)
        if name == "search_modules":
            properties = {
                "query": {"type": "string", "maxLength": 120},
                "collection": {
                    "type": "string",
                    "description": "A fully qualified namespace.collection name.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            }
            required = []
        if name == "preview_playbook":
            properties["include_diff"] = {"type": "boolean", "default": False}
        definitions.append(
            types.Tool(
                name=name,
                description=description,
                inputSchema={
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                outputSchema={
                    "type": "object",
                    "required": ["status", "environment_id"],
                    "properties": {
                        "status": {"type": "string"},
                        "environment_id": {"type": "string"},
                    },
                },
            )
        )
    if os.environ.get("HARNESS_PROJECT_WORKER") == "1":
        definitions.append(project_tool())
    if os.environ.get("HARNESS_MANAGED_WORKER") == "1":
        definitions.append(
            types.Tool(
                name=WORKER_CONTROL,
                description="Poll or cancel this disposable worker.",
                inputSchema={"type": "object", "properties": {"cancel": {"type": "boolean"}}},
            )
        )
    return definitions


def environment_info():
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "ansible.cli.galaxy",
            "collection",
            "list",
            "--format",
            "json",
        ],
        capture_output=True,
        check=True,
        timeout=15,
    )
    collections = {}
    for location in json.loads(result.stdout).values():
        for name, metadata in location.items():
            # This private collection ships with ansible-core.
            if name == "ansible._protomatter":
                continue
            if name in collections:
                raise ValueError("A collection is installed more than once.")
            collections[name] = metadata["version"]
    return {
        "status": "ok",
        "python": platform.python_version(),
        "ansible_core": version("ansible-core"),
        "ansible_runner": version("ansible-runner"),
        "collections": collections,
        "executable_modules": sorted(EXECUTABLE_MODULES),
        "source_fingerprint": _SOURCE_FINGERPRINT,
    }


def invalid_arguments():
    return {"status": "invalid", "errors": [{"code": "invalid_tool_arguments", "path": "$"}]}


def describe_module(arguments):
    if set(arguments) != {"module"}:
        return invalid_arguments()
    module = arguments["module"]
    if (
        isinstance(module, str)
        and len(module) <= 128
        and re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+", module)
    ):
        try:
            doc = installed_doc(module)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return {"status": "error", "errors": [{"code": "module_documentation_unavailable"}]}
        return {
            "status": "ok",
            "module": module,
            "ansible_core": version("ansible-core"),
            "executable_in_lab": module in EXECUTABLE_MODULES,
            **{
                key: doc[key]
                for key in ("short_description", "description", "options", "attributes")
                if key in doc
            },
        }
    return {"status": "invalid", "errors": [{"code": "invalid_module_name", "path": "$.module"}]}


def search_modules(arguments):
    query = arguments.get("query", "")
    collection = arguments.get("collection")
    limit = arguments.get("limit", 20)
    if (
        set(arguments) - {"query", "collection", "limit"}
        or not isinstance(query, str)
        or len(query) > 120
        or type(limit) is not int
        or not 1 <= limit <= 50
        or (
            "collection" in arguments
            and (
                not isinstance(collection, str)
                or len(collection) > 128
                or not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", collection)
            )
        )
    ):
        return invalid_arguments()
    query = query.strip().casefold()
    index = installed_module_index()
    names = sorted(index, key=lambda name: (query not in (name, name.rsplit(".", 1)[-1]), name))
    matches = [
        {"module": module, "description": description[:240]}
        for module in names
        if isinstance(description := index[module], str)
        and (collection is None or module.startswith(collection + "."))
        and (query in module.casefold() or query in description.casefold())
    ]
    return {"status": "ok", "modules": matches[:limit], "truncated": len(matches) > limit}


def dispatch(name, arguments, **control):
    if name == "describe_module":
        return describe_module(arguments)
    if name == "search_modules":
        return search_modules(arguments)
    keys = set(arguments)
    if name == "preview_playbook" and type(arguments.get("include_diff", False)) is bool:
        keys.discard("include_diff")
    if name not in tools or keys != (
        set() if name in {"describe_copy", "environment_info"} else {"playbook"}
    ):
        return invalid_arguments()
    if name == "environment_info":
        return environment_info()
    if name == "describe_copy":
        return describe_copy()
    checked = validate_playbook(arguments["playbook"])
    if checked["status"] != "valid":
        return checked
    tasks = checked.pop("tasks")
    if name == "validate_playbook":
        return checked
    native_content = isinstance(arguments["playbook"], str)
    if name == "preview_playbook":
        return {
            **run_lab(
                tasks,
                ("check",),
                include_diff=arguments.get("include_diff", False),
                native_content=native_content,
                **control,
            ),
            "revision": checked["revision"],
        }
    if name == "apply_playbook":
        return {
            **run_lab(tasks, ("apply",), native_content=native_content, **control),
            "revision": checked["revision"],
        }
    if name == "test_playbook":
        return {
            **run_lab(tasks, native_content=native_content, **control),
            "revision": checked["revision"],
        }
    return invalid_arguments()


def dispatch_one(name, arguments, **control):
    # Cancelling the MCP request does not stop Runner in the worker thread.
    if not busy.acquire(blocking=False):
        return {"status": "error", "errors": [{"code": "lab_busy"}]}
    try:
        return dispatch(name, arguments, **control)
    except Exception:
        return {"status": "error", "errors": [{"code": "internal_error"}]}
    finally:
        busy.release()


@server.call_tool(validate_input=False)
async def call_tool(name, arguments):
    def observe(report):
        global managed_progress
        managed_progress = public_report(report)

    managed = os.environ.get("HARNESS_MANAGED_WORKER") == "1"
    if managed and name == WORKER_CONTROL:
        if arguments.get("cancel") is True:
            managed_cancel.set()
        data = {"status": "ok", "progress": managed_progress}
    elif name == PROJECT_TOOL and os.environ.get("HARNESS_PROJECT_WORKER") == "1":
        cancelled = managed_cancel if managed else Event()
        try:
            data = await asyncio.to_thread(
                run_project,
                arguments,
                environment_info,
                cancelled.is_set,
                progress=observe if managed else None,
            )
        finally:
            cancelled.set()
    else:
        control = {"cancelled": managed_cancel.is_set, "progress": observe} if managed else {}
        data = await asyncio.to_thread(dispatch_one, name, arguments, **control)
    data["environment_id"] = os.environ["HARNESS_IMAGE_ID"]
    return types.CallToolResult(
        isError=data["status"] not in {"ok", "valid", "passed"},
        structuredContent=data,
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
    )


def reject_unknown_tools(mcp_server: Server, registered_names: Collection[str]) -> None:
    sdk_handler = mcp_server.request_handlers[types.CallToolRequest]

    async def handle_request(request: types.CallToolRequest) -> types.ServerResult:
        # The SDK tool handler converts exceptions to tool results. Raise at the protocol boundary.
        if request.params.name not in registered_names:
            raise McpError(types.ErrorData(code=types.INVALID_PARAMS, message="Unknown tool"))
        return await sdk_handler(request)

    mcp_server.request_handlers[types.CallToolRequest] = handle_request


reject_unknown_tools(
    server,
    tools.keys()
    | ({PROJECT_TOOL} if os.environ.get("HARNESS_PROJECT_WORKER") == "1" else set())
    | ({WORKER_CONTROL} if os.environ.get("HARNESS_MANAGED_WORKER") == "1" else set()),
)


def require_lab():
    message = "Start the server with ansible-harness-stdio and a local image ID."
    if sys.platform != "linux" or not Path("/.dockerenv").is_file() or os.getuid() != 65532:
        raise SystemExit(message)
    if not re.fullmatch("sha256:[0-9a-f]{64}", os.environ.get("HARNESS_IMAGE_ID", "")):
        raise SystemExit(message)
    process = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    if (
        int(process["CapEff"].strip(), 16)
        or process["NoNewPrivs"].strip() != "1"
        or not os.statvfs("/").f_flag & os.ST_RDONLY
        or {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}
    ):
        raise SystemExit(message)


async def serve():
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main():
    require_lab()
    Path(os.environ["HOME"]).mkdir(mode=0o700, exist_ok=True)
    # The SDK can include raw inputs in protocol error logs.
    protect_stdio_logs()
    asyncio.run(serve())


def protect_stdio_logs():
    sdk_log = logging.getLogger("mcp")
    sdk_log.addHandler(logging.NullHandler())
    sdk_log.propagate = False
