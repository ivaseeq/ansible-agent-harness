"""Select and prepare local images from the operator catalog."""

import asyncio
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from .client import LAB_OPERATIONS, call_disposable, docker_command, docker_local, session
from .fingerprint import source_fingerprint, verify_source
from .history import TOOLS as HISTORY_TOOLS
from .history import RunHistory, history_tools, tool_result
from .server import (
    HARNESS_VERSION,
    PROJECT_TOOL,
    project_tool,
    protect_stdio_logs,
    reject_unknown_tools,
)
from .server import list_tools as lab_tools
from .server import tools as worker_tools

VERSION_FIELDS = ("python", "ansible_core", "ansible_runner", "collections")
PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")


def load_catalog(path):
    path = Path(path).resolve()
    profiles = json.loads(path.read_bytes())
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("The environment catalog must contain at least one profile.")
    for name, profile in profiles.items():
        if (
            not PROFILE_ID.fullmatch(name)
            or not isinstance(profile, dict)
            or set(profile)
            not in ({"context", "target", *VERSION_FIELDS}, {"image", *VERSION_FIELDS})
        ):
            raise ValueError("Invalid environment catalog entry.")
        if not all(isinstance(profile[key], str) for key in VERSION_FIELDS[:-1]):
            raise ValueError("Specify exact runtime versions.")
        if "image" in profile:
            if not isinstance(profile["image"], str) or not IMAGE_ID.fullmatch(profile["image"]):
                raise ValueError("Pin the local catalog image by its full sha256 ID.")
        else:
            if (
                not isinstance(profile["context"], str)
                or not isinstance(profile["target"], str)
                or not PROFILE_ID.fullmatch(profile["target"])
            ):
                raise ValueError("Specify a valid build context and Dockerfile stage.")
            profile["context"] = (path.parent / profile["context"]).resolve()
        collections = profile["collections"]
        if not isinstance(collections, dict) or not all(
            isinstance(v, str) for v in collections.values()
        ):
            raise ValueError("Provide a mapping from collection names to exact versions.")
    return profiles


def build_image(context, target):
    with TemporaryDirectory() as tmp:
        receipt = Path(tmp) / "image-id"
        subprocess.run(
            [
                *docker_local(),
                "build",
                "--builder",
                "default",
                "--progress=plain",
                "--iidfile",
                str(receipt),
                "--target",
                target,
                str(context),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=600,
        )
        image = receipt.read_text().strip()
    if not IMAGE_ID.fullmatch(image):
        raise ValueError("The build did not return a local image ID.")
    return image


EXACT_VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")
COLLECTION_NAME = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


def select_environment(profiles, arguments):
    if set(arguments) != {"python", "ansible_core", "collections"}:
        raise ValueError
    if not all(
        isinstance(arguments[k], str) and EXACT_VERSION.fullmatch(arguments[k])
        for k in ("python", "ansible_core")
    ):
        raise ValueError
    requested = arguments["collections"]
    if (
        not isinstance(requested, dict)
        or len(requested) > 32
        or not all(
            COLLECTION_NAME.fullmatch(k) and isinstance(v, str) and EXACT_VERSION.fullmatch(v)
            for k, v in requested.items()
        )
    ):
        raise ValueError
    compatible = [
        (name, entry)
        for name, entry in profiles.items()
        if all(entry[k] == arguments[k] for k in ("python", "ansible_core"))
    ]
    for name, entry in compatible:
        if entry["collections"] == requested:
            return name, name, {}
    for name, entry in compatible:
        if entry["collections"].items() <= requested.items():
            key = hashlib.sha256(json.dumps([name, requested], sort_keys=True).encode()).hexdigest()
            return "resolved-" + key, name, requested
    key = hashlib.sha256(json.dumps(arguments, sort_keys=True).encode()).hexdigest()
    return "resolved-" + key, None, requested


def build_runtime(context, python, core):
    # Build the public runtime from the operator-owned project inputs. Keep the
    # hashed dependencies of the stdio service and let pip resolve Core with the wheel.
    with TemporaryDirectory() as work:
        root = Path(work)

        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copyfile(context / name, root / name)
        shutil.copytree(
            context / "ansible_agent_harness",
            root / "ansible_agent_harness",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        fixed = []
        omit = False
        for line in (context / "requirements.lock").read_text().splitlines():
            if line and not line[0].isspace() and not line.startswith("#"):
                omit = line.startswith("ansible-core==")
            if not omit:
                fixed.append(line)
        (root / "constraints.lock").write_text("\n".join(fixed) + "\n")
        (root / "Dockerfile").write_text(
            f"FROM python:{python}-slim AS runtime\n"
            f"RUN pip download --only-binary=:all: --no-deps --dest /tmp/core ansible-core=={core}\n"
            "WORKDIR /opt/harness\nCOPY constraints.lock .\n"
            "RUN pip install --no-deps --only-binary=:all: --require-hashes -r constraints.lock\n"
            "COPY pyproject.toml README.md LICENSE ./\nCOPY ansible_agent_harness ansible_agent_harness\n"
            "RUN pip install --only-binary=:all: --no-build-isolation . /tmp/core/*.whl && pip check && rm -rf /tmp/core\n"
            "RUN mkdir -p /usr/share/ansible/roles && ln -s /usr/local/lib/python*/site-packages/ansible_agent_harness/roles/harness_remote_venv /usr/share/ansible/roles/ && test -f /usr/share/ansible/roles/harness_remote_venv/tasks/main.yml\n"
            "RUN mkdir -p /etc/ansible /opt/collections && touch /etc/ansible/ansible.cfg\n"
            "ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1 ANSIBLE_CONFIG=/etc/ansible/ansible.cfg "
            "ANSIBLE_NOCOLOR=1 ANSIBLE_COLLECTIONS_PATH=/opt/collections\n"
            'USER 65532:65532\nENTRYPOINT ["ansible-harness"]\n'
        )
        return build_image(root, "runtime")


def install_collections(base_image, collections):
    docker = docker_local()
    base = "ansible-harness-base:" + base_image.removeprefix("sha256:")
    subprocess.run([*docker, "tag", base_image, base], check=True, capture_output=True, timeout=15)
    with TemporaryDirectory() as work:
        root = Path(work)
        (root / "requirements.yml").write_text(
            json.dumps(
                {"collections": [{"name": k, "version": v} for k, v in sorted(collections.items())]}
            )
        )
        (root / "Dockerfile").write_text(
            f"FROM {base} AS resolver\n"
            "COPY --chmod=0444 requirements.yml /tmp/request.yml\n"
            "RUN ansible-galaxy collection install -r /tmp/request.yml -p /tmp/resolved\n"
            f"FROM {base} AS resolved\n"
            "COPY --from=resolver /tmp/resolved/ /opt/collections/\n"
        )
        return build_image(root, "resolved")


def error(code):
    return types.CallToolResult(
        isError=True,
        structuredContent={"status": "error", "errors": [{"code": code}]},
        content=[types.TextContent(type="text", text=code)],
    )


def with_openssh(image):
    base = "ansible-harness-base:" + image.removeprefix("sha256:")
    subprocess.run(
        [*docker_local(), "tag", image, base], check=True, capture_output=True, timeout=15
    )
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "Dockerfile").write_text(
            f"FROM {base} AS transport\nUSER root\n"
            "RUN (command -v ssh || (apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*)) "
            "&& (getent passwd 65532 || echo 'harness:x:65532:65532:Harness:/tmp/home:/bin/sh' >> /etc/passwd)\n"
            "USER 65532:65532\n"
        )
        return build_image(root, "transport")


def serve_catalog(profiles, targets=None, *, history=None):
    server = Server("ansible-agent-harness-catalog", version=HARNESS_VERSION)
    prepared = {}
    builds = {}
    worker = asyncio.Lock()
    profile_field = {"type": "string"}
    catalog_tools = {
        "list_environments": (
            "Return profiles with profile names and versions. "
            "Each prepared flag indicates readiness in this session."
        ),
        "prepare_environment": "Build a profile and verify the installed versions.",
    }

    @server.list_tools()
    async def tools():
        definitions = [
            types.Tool(
                name="list_environments",
                description=catalog_tools["list_environments"],
                inputSchema={"type": "object", "additionalProperties": False},
            ),
            types.Tool(
                name="prepare_environment",
                description=catalog_tools["prepare_environment"],
                inputSchema={
                    "type": "object",
                    "properties": {
                        "profile": profile_field,
                        "python": {"type": "string"},
                        "ansible_core": {"type": "string"},
                        "collections": {
                            "type": "object",
                            "additionalProperties": {"type": "string"},
                        },
                    },
                    "oneOf": [
                        {"required": ["profile"]},
                        {"required": ["python", "ansible_core", "collections"]},
                    ],
                    "additionalProperties": False,
                },
            ),
        ]
        for tool in [*await lab_tools(), project_tool()]:
            if tool.name == "describe_module":
                tool.description += " In catalog mode, use run_project for ordinary playbooks."
            tool.inputSchema["properties"]["profile"] = profile_field
            tool.inputSchema["required"].append("profile")
            tool.outputSchema = {
                "type": "object",
                "anyOf": [
                    tool.outputSchema,
                    {
                        "type": "object",
                        "required": ["status", "errors"],
                        "properties": {"status": {"const": "error"}, "errors": {"type": "array"}},
                    },
                ],
            }
            definitions.append(tool)
        if targets:
            definitions.extend(targets.tools())
        if history:
            definitions.extend(history_tools())
        return definitions

    async def prepare(profile, base, additions, request):
        entry = (
            profiles[base] if base else next((p for p in profiles.values() if "context" in p), None)
        )
        if entry is None:
            return error("environment_build_context_required")
        expected = {key: entry[key] for key in VERSION_FIELDS}
        if base is None:
            expected.update(request)
        if additions:
            expected["collections"] = additions
        try:
            if base is None:
                image = await asyncio.to_thread(
                    build_runtime, entry["context"], request["python"], request["ansible_core"]
                )
            elif "image" in entry:
                image = entry["image"]
            else:
                image = await asyncio.to_thread(build_image, entry["context"], entry["target"])
            if additions:
                image = await asyncio.to_thread(install_collections, image, additions)
            if targets and "image" not in entry:
                image = await asyncio.to_thread(with_openssh, image)
            elif targets:
                cmd = docker_command(image)
                cmd[-1:-1] = ["--entrypoint", "ssh"]
                probe = await asyncio.to_thread(
                    subprocess.run, [*cmd, "-V"], capture_output=True, timeout=30
                )
                if probe.returncode:
                    return error("pinned_ssh_environment_unavailable")
        except subprocess.TimeoutExpired:
            return error("environment_build_timeout")
        except subprocess.CalledProcessError as exc:
            details = str(exc.stderr)
            if (base is None or additions) and any(
                marker in details
                for marker in (
                    "ResolutionImpossible",
                    "No matching distribution",
                    "requires a different Python",
                    "conflicting dependencies",
                    "Failed to resolve the requested dependencies",
                )
            ):
                return error("environment_version_conflict")
            return error("environment_build_failed")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            return error("environment_build_failed")
        try:
            async with session(image) as client:
                result = await client.call_tool("environment_info")
            if result.isError:
                return error("environment_probe_failed")
            data = result.structuredContent or {}
            try:
                verify_source(data, source_fingerprint())
            except ValueError:
                return error("environment_source_fingerprint_mismatch")
            if additions and additions.items() <= data.get("collections", {}).items():
                # Galaxy resolves transitive dependencies; keep the full installed set in the receipt.
                expected["collections"] = data["collections"]
            if data.get("environment_id") != image or any(
                data.get(key) != value for key, value in expected.items()
            ):
                return error("environment_version_mismatch")
        except Exception:
            return error("environment_probe_failed")
        prepared[profile] = data
        return {**data, "profile": profile}

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        if history and name in HISTORY_TOOLS:
            return tool_result(await asyncio.to_thread(history.query, name, arguments))
        if targets and name in targets.names:
            if name == "list_inventory_targets":
                return tool_result(
                    await asyncio.to_thread(targets.execute, name, arguments, prepared.copy())
                )
            if history is None:
                raise RuntimeError("Inventory execution requires local run history.")
            return tool_result(
                await history.run(
                    "preview" if name == "preview_inventory_project" else "apply",
                    lambda run_id, cancel, progress: targets.execute(
                        name,
                        arguments,
                        prepared.copy(),
                        run_id,
                        cancel,
                        progress,
                        history.signed_preview,
                    ),
                )
            )
        if name == "list_environments":
            if arguments:
                return error("invalid_tool_arguments")
            return {
                "status": "ok",
                "profiles": [
                    {
                        "profile": key,
                        **{field: entry[field] for field in VERSION_FIELDS},
                        "prepared": key in prepared,
                    }
                    for key, entry in profiles.items()
                ],
            }
        profile = arguments.get("profile")
        if name == "prepare_environment":
            base, additions = profile, {}
            if "profile" in arguments:
                if set(arguments) != {"profile"}:
                    return error("invalid_tool_arguments")
                if not isinstance(profile, str) or profile not in profiles:
                    return error("unknown_environment_profile")
            else:
                try:
                    profile, base, additions = select_environment(profiles, arguments)
                except ValueError:
                    return error("invalid_tool_arguments")
            if profile in prepared:
                return {**prepared[profile], "profile": profile}
            if profile not in builds or builds[profile].done():
                builds[profile] = asyncio.create_task(prepare(profile, base, additions, arguments))
            return await asyncio.shield(builds[profile])
        if not isinstance(profile, str) or profile not in profiles and profile not in prepared:
            return error("unknown_environment_profile")
        if profile not in prepared:
            return error("environment_not_prepared")
        if worker.locked():
            return error("lab_busy")

        async def call_worker():
            async with session(
                prepared[profile]["environment_id"],
                project_worker=name == PROJECT_TOOL,
                errlog=subprocess.DEVNULL,
            ) as client:
                return await client.call_tool(
                    name, {k: v for k, v in arguments.items() if k != "profile"}
                )

        operation = arguments.get("operation") if name == PROJECT_TOOL else LAB_OPERATIONS.get(name)
        if history and operation in ("preview", "apply", "test"):
            return tool_result(
                await call_disposable(
                    history,
                    operation,
                    prepared[profile]["environment_id"],
                    name,
                    {k: v for k, v in arguments.items() if k != "profile"},
                    project_worker=name == PROJECT_TOOL,
                )
            )
        try:
            async with worker:
                return await call_worker()
        except Exception:
            return error("environment_unavailable")

    reject_unknown_tools(
        server,
        worker_tools.keys()
        | catalog_tools.keys()
        | {PROJECT_TOOL}
        | (targets.names if targets else set())
        | (HISTORY_TOOLS.keys() if history else set()),
    )

    async def run():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    return run()


def run_catalog(filename, targets=None, *, history_path=None):
    protect_stdio_logs()
    history = RunHistory(f"catalog:{Path(filename).resolve()}", history_path)
    asyncio.run(serve_catalog(load_catalog(filename), targets, history=history))
