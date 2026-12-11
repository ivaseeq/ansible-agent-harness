"""Run ordinary Ansible project files inside a single-use lab worker."""

import hashlib
import json
import re
import shlex
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import ansible_runner

from .playbook import MAX_PLAYBOOK_BYTES, load_playbook

OPERATIONS = {"preview": ("check",), "apply": ("apply",), "test": ("check", "apply", "repeat")}
ARGUMENTS = {"--tags", "--skip-tags", "--limit"}
PROPERTIES = {
    "files": {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 256,
        "additionalProperties": {"type": "string"},
    },
    "entrypoint": {"type": "string"},
    "operation": {"enum": list(OPERATIONS)},
    "args": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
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
    if not isinstance(args, list) or len(args) % 2 or len(args) > 6:
        raise ValueError
    seen = set()
    for flag, value in zip(args[::2], args[1::2], strict=True):
        if not isinstance(flag, str) or flag not in ARGUMENTS or flag in seen:
            raise ValueError
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 512
            or value.startswith(("-", "@"))
            or "\x00" in value
        ):
            raise ValueError
        seen.add(flag)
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


def run_project(arguments, environment, cancelled):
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
            if cancelled():
                break
            counts = {}

            def observe(event):
                if event.get("event") == "playbook_on_stats":
                    stats = event["event_data"]
                    if set(stats.get("processed", {})) == {"lab"}:
                        for counter in ("ok", "changed", "failures", "dark", "skipped"):
                            count = stats.get(counter, {}).get("lab", 0)
                            if type(count) is int and 0 <= count <= 2**31 - 1:
                                counts[counter] = count
                return False

            options = ["--check", "--diff", *args] if phase == "check" else args
            result = ansible_runner.run(
                private_data_dir=str(root / phase),
                project_dir=str(project),
                playbook=entrypoint,
                inventory=inventory,
                cmdline=shlex.join(options),
                quiet=True,
                timeout=45,
                settings={"suppress_output_file": True, "pexpect_timeout": 1},
                event_handler=observe,
                cancel_callback=cancelled,
            )
            passed = (
                result.status == "successful"
                and result.rc == 0
                and len(counts) == 5
                and not counts["failures"]
                and not counts["dark"]
                and (phase != "repeat" or counts["changed"] == 0)
            )
            report["phases"].append(
                {"phase": phase, "status": "passed" if passed else "failed", "counts": counts}
            )
            if not passed:
                break
        else:
            report["status"] = "passed"
    return report
