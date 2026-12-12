"""Local stdio launcher and CI retest client."""

import argparse
import asyncio
import os
import re
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .fingerprint import source_fingerprint, verify_source

LAB_OPERATIONS = {"preview_playbook": "preview", "apply_playbook": "apply", "test_playbook": "test"}


async def check_image(image):
    async with session(image) as client:
        info = await client.call_tool("environment_info", {})
    verify_source(info.structuredContent or {}, source_fingerprint())


def docker_local() -> list[str]:
    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("The Docker CLI is required.")
    endpoint = os.environ.get("DOCKER_HOST")
    if not endpoint:
        endpoint = subprocess.check_output(
            [docker, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            text=True,
            timeout=10,
        ).strip()
    if not endpoint.startswith("unix:///"):
        raise ValueError("The lab requires a local Docker Unix socket.")
    return [docker, "--host", endpoint]


def docker_command(image: str) -> list[str]:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Provide the full local sha256 image ID.")
    return [
        *docker_local(),
        "run",
        "--pull=never",
        "--rm",
        "-i",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65532:65532",
        "--memory=512m",
        "--cpus=1",
        "--pids-limit=96",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=128m,mode=1777",
        "--env",
        f"HARNESS_IMAGE_ID={image}",
        image,
    ]


@asynccontextmanager
async def session(image: str, *, project_worker=False, managed=False, **stdio_options):
    executable, *args = docker_command(image)
    if project_worker:
        args[-1:-1] = ["--env", "HARNESS_PROJECT_WORKER=1"]
    if managed:
        args[-1:-1] = ["--env", "HARNESS_MANAGED_WORKER=1"]
    params = StdioServerParameters(command=executable, args=args)
    async with stdio_client(params, **stdio_options) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(minutes=4)) as client:
            await client.initialize()
            yield client


def retest(playbook: object, image: str) -> dict:
    async def verify():
        async with session(image) as client:
            info = await client.call_tool("environment_info", {})
            verify_source(info.structuredContent or {}, source_fingerprint())
            result = await client.call_tool("test_playbook", {"playbook": playbook})
            data = result.structuredContent or {}
            if (
                result.isError
                or data.get("status") != "passed"
                or data.get("environment_id") != image
            ):
                return {"ok": False}
            return {
                "ok": True,
                **{key: data[key] for key in ("run_id", "environment_id", "revision")},
            }

    return asyncio.run(verify())


async def call_disposable(history, operation, image, name, arguments, *, project_worker=False):
    from .history import failure
    from .server import WORKER_CONTROL

    async def run(cancel, progress):
        async with session(
            image,
            project_worker=project_worker,
            managed=True,
            errlog=subprocess.DEVNULL,
        ) as worker:
            if cancel():
                return failure("canceled_before_start", status="canceled")
            task = asyncio.create_task(worker.call_tool(name, arguments))
            previous = None
            try:
                while not (await asyncio.wait({task}, timeout=0.25))[0]:
                    result = await worker.call_tool(WORKER_CONTROL, {"cancel": cancel()})
                    if result.isError or not result.structuredContent:
                        raise RuntimeError("Worker control is unavailable.")
                    snapshot = result.structuredContent.get("progress")
                    if snapshot and snapshot != previous:
                        previous = snapshot
                        progress(snapshot)
                result = task.result()
                if result.structuredContent:
                    return result.structuredContent
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        return failure("environment_unavailable", status="unknown")

    def execute(_id, cancel, progress):
        if cancel():
            return failure("canceled_before_start", status="canceled")
        return asyncio.run(run(cancel, progress))

    return await history.run(operation, execute, busy_code="lab_busy")


async def serve_image(image, history_path):
    from mcp.server import Server
    from mcp.server.stdio import stdio_server

    from .history import TOOLS as HISTORY_TOOLS
    from .history import RunHistory, history_tools, tool_result
    from .server import HARNESS_VERSION, list_tools, protect_stdio_logs, reject_unknown_tools, tools

    await check_image(image)
    history = RunHistory(f"image:{Path.cwd()}:{image}", history_path)
    server = Server("ansible-agent-harness", version=HARNESS_VERSION)

    @server.list_tools()
    async def definitions():
        return [*await list_tools(), *history_tools()]

    @server.call_tool(validate_input=False)
    async def call(name, arguments):
        if name in HISTORY_TOOLS:
            return tool_result(await asyncio.to_thread(history.query, name, arguments))

        async def call_worker():
            async with session(image, errlog=subprocess.DEVNULL) as worker:
                return await worker.call_tool(name, arguments)

        if name in LAB_OPERATIONS:
            return tool_result(
                await call_disposable(history, LAB_OPERATIONS[name], image, name, arguments)
            )
        return await call_worker()

    protect_stdio_logs()
    reject_unknown_tools(server, tools.keys() | HISTORY_TOOLS.keys())
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(description="Start the disposable stdio MCP lab.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", help="Full local sha256 ID of the trusted image")
    source.add_argument("--catalog", help="Path to the operator's trusted environment catalog")
    source.add_argument(
        "--workspace", help="Run native Ansible as the current operator in this directory"
    )
    parser.add_argument("--inventory", help="Operator inventory for native runs")
    parser.add_argument(
        "--check-inventory", help="Optional separately configured inventory for previews"
    )
    parser.add_argument(
        "--targets", help="Operator-owned inventory group configuration for a catalog"
    )
    parser.add_argument(
        "--project-root", help="Optional Ansible project directory to snapshot for inventory runs"
    )
    parser.add_argument("--history", help="Path to the local execution history SQLite file")
    args = parser.parse_args()
    if args.targets and not args.catalog or args.project_root and not args.targets:
        parser.error("--targets requires --catalog and --project-root requires --targets")
    if args.workspace:
        from .operator import serve_operator

        serve_operator(
            args.workspace, args.inventory, args.check_inventory, history_path=args.history
        )
        return
    if args.inventory or args.check_inventory:
        parser.error("--inventory and --check-inventory require --workspace")
    if args.catalog:
        from .inventory_runs import InventoryRuns
        from .profiles import run_catalog

        run_catalog(
            args.catalog,
            InventoryRuns(args.targets, args.project_root) if args.targets else None,
            history_path=args.history,
        )
        return
    try:
        asyncio.run(serve_image(args.image, args.history))
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
