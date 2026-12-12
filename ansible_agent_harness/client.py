"""Local stdio launcher and CI retest client."""

import argparse
import asyncio
import os
import re
import shutil
import subprocess
from contextlib import asynccontextmanager
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .fingerprint import source_fingerprint, verify_source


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
async def session(image: str, *, project_worker=False, **stdio_options):
    executable, *args = docker_command(image)
    if project_worker:
        args[-1:-1] = ["--env", "HARNESS_PROJECT_WORKER=1"]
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

        serve_operator(args.workspace, args.inventory, args.check_inventory, history_path=args.history)
        return
    if args.inventory or args.check_inventory:
        parser.error("--inventory and --check-inventory require --workspace")
    if args.catalog:
        from .inventory_runs import InventoryRuns
        from .profiles import run_catalog

        run_catalog(
            args.catalog, InventoryRuns(args.targets, args.project_root) if args.targets else None,
            history_path=args.history,
        )
        return
    try:
        asyncio.run(check_image(args.image))
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    command = docker_command(args.image)
    os.execv(command[0], command)
