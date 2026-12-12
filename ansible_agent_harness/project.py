"""Run ordinary Ansible project files inside a single-use lab worker."""

import hashlib
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .execution import operation_fields, run_native
from .playbook import MAX_PLAYBOOK_BYTES, load_playbook

OPERATIONS = {"preview": ("check",), "apply": ("apply",), "test": ("check", "apply", "repeat")}
PROPERTIES = {
    "files": {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 256,
        "additionalProperties": {"type": "string"},
    },
    "entrypoint": {"type": "string"},
    "operation": {"enum": list(OPERATIONS)},
    "args": {"type": "array", "items": {"type": "string"}, "maxItems": 256},
}


def project_revision(files, entrypoint):
    if not isinstance(files, dict) or not 1 <= len(files) <= 256:
        raise ValueError
    if not isinstance(entrypoint, str) or entrypoint not in files or entrypoint.startswith("-"):
        raise ValueError
    total = 0
    for name, value in files.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise ValueError
        parts = name.split("/")
        if (
            len(name.encode()) > 512
            or len(parts) > 16
            or "\\" in name
            or any(part in {"", ".", ".."} or len(part.encode()) > 255 for part in parts)
            or any(ord(char) < 32 for char in name)
            or any("/".join(parts[:i]) in files for i in range(1, len(parts)))
        ):
            raise ValueError
        total += len(value.encode()) + len(name.encode())
        if total > MAX_PLAYBOOK_BYTES:
            raise ValueError
    content = json.dumps(
        [entrypoint, files], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(content.encode()).hexdigest()


def project_args(args):
    if not isinstance(args, list) or len(args) > 256:
        raise ValueError
    if not all(
        isinstance(arg, str) and len(arg.encode()) <= 8192 and "\x00" not in arg for arg in args
    ):
        raise ValueError
    return args


def requirements_match(source, installed):
    document = load_playbook(source)
    entries = (
        document.get("collections")
        if isinstance(document, dict) and set(document) == {"collections"}
        else None
    )
    if not isinstance(entries, list):
        raise ValueError
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"name", "version"}:
            raise ValueError
        name, version = item["name"], item["version"]
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", name)
            or not isinstance(version, str)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
        ):
            raise ValueError
        if installed.get(name) != version:
            return False
    return True


def run_project(arguments, environment, cancelled, *, progress=None):
    try:
        if set(arguments) - set(PROPERTIES):
            raise ValueError
        files, entrypoint = arguments["files"], arguments["entrypoint"]
        revision = project_revision(files, entrypoint)
        args = project_args(arguments.get("args", []))
        phases = OPERATIONS[arguments["operation"]]
        if "requirements.yml" in files and not requirements_match(
            files["requirements.yml"], environment()["collections"]
        ):
            return {"status": "invalid", "errors": [{"code": "collection_version_mismatch"}]}
    except (KeyError, TypeError, ValueError):
        return {"status": "invalid", "errors": [{"code": "invalid_project"}]}

    report = {"run_id": uuid4().hex, "revision": revision, "status": "failed", "phases": []}
    with TemporaryDirectory(prefix="ansible-project-") as directory:
        root = Path(directory)
        project = root / "project"
        for name, value in files.items():
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value.encode())
        inventory = {
            "all": {
                "hosts": {
                    "lab": {
                        "ansible_connection": "local",
                        "ansible_python_interpreter": sys.executable,
                    }
                }
            }
        }
        for phase in phases:

            def observe(update):
                states = [*report["phases"], {**update, "phase": phase}]
                progress(
                    {
                        **report,
                        "status": "running",
                        "phases": states,
                        **operation_fields(
                            arguments["operation"], [p["effective_mode"] for p in states]
                        ),
                    }
                )

            options = ["--check", "--diff", *args] if phase == "check" else args
            result = run_native(
                project,
                inventory,
                entrypoint,
                options,
                cancel=cancelled,
                requested_operation=arguments["operation"],
                timeout=45,
                progress=observe if progress else None,
            )
            counts = {
                k: v
                for k, v in result["hosts"].get("lab", {}).items()
                if k in ("ok", "changed", "failures", "dark", "skipped")
            }
            if result["status"] == "passed" and result["effective_mode"] != "informational":
                if set(result["hosts"]) != {"lab"} or counts["failures"] or counts["dark"]:
                    result.update(status="failed", errors=[{"code": "unexpected_host_outcomes"}])
                elif (
                    phase == "repeat" and result["effective_mode"] == "apply" and counts["changed"]
                ):
                    result.update(status="failed", errors=[{"code": "not_idempotent"}])
            report["phases"].append({**result, "phase": phase, "counts": counts})
            if result["status"] != "passed":
                report["status"] = result["status"]
                break
            if result["effective_mode"] == "informational":
                report["status"] = "passed"
                break
        else:
            report["status"] = "passed"
    return {
        **report,
        **operation_fields(arguments["operation"], [p["effective_mode"] for p in report["phases"]]),
    }
