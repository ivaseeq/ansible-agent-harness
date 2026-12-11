"""Snapshot project inputs for operators who require signed runs."""

import hashlib
import platform
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from .approval import ApprovalError, canonical, operator_file, strict_json
from .fingerprint import source_fingerprint
from .operator import run_native
from .project import project_revision


def load_runtime(config):
    if not isinstance(config, dict) or set(config) != {"inventory", "check_inventory"}:
        raise ApprovalError("Provide the apply and preview inventory files.")
    snapshots = {}
    for name, value in config.items():
        path = Path(value)
        if not path.is_absolute():
            raise ApprovalError("Provide absolute inventory paths.")
        snapshots[name] = operator_file(path)
    environment = {
        "python": platform.python_version(),
        "executable": sys.executable,
        "core": version("ansible-core"),
        "runner": version("ansible-runner"),
        "harness_source": source_fingerprint(),
    }
    return "operator:" + hashlib.sha256(canonical(environment)).hexdigest(), snapshots


def read_request(raw, policy):
    project = strict_json(raw)
    if not isinstance(project, dict) or set(project) != {"files", "entrypoint", "args", "hosts"}:
        raise ApprovalError(
            "Provide project files, entrypoint, argument tokens and target host aliases."
        )
    revision = project_revision(project["files"], project["entrypoint"])
    args, hosts = project["args"], project["hosts"]
    if not isinstance(args, list) or not all(
        isinstance(arg, str) and "\x00" not in arg for arg in args
    ):
        raise ApprovalError("Provide native Ansible argument tokens.")
    if (
        not isinstance(hosts, list)
        or not hosts
        or not all(isinstance(h, str) and h in policy.targets["hosts"] for h in hosts)
        or len(set(hosts)) != len(hosts)
    ):
        raise ApprovalError("Select unique host aliases from the operator target snapshot.")
    return project, revision


def run_snapshot(policy, project, *, preview):
    with TemporaryDirectory(prefix="approved-project-") as tmp:
        root = Path(tmp) / "project"
        for name, value in project["files"].items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(value.encode())
        inventory = Path(tmp) / "inventory.yml"
        inventory.write_bytes(policy.inventories["check_inventory" if preview else "inventory"])
        args = ["--check", "--diff"] if preview else []
        args += [*project["args"], "--limit", ",".join(project["hosts"])]
        report = run_native(root, inventory, project["entrypoint"], args, cancel=lambda: False)
        if set(report["hosts"]) != set(project["hosts"]):
            report["status"] = "failed"
        # Preserve only operator-declared aliases and recap counters in the audit ledger.
        report["hosts"] = {h: report["hosts"][h] for h in project["hosts"] if h in report["hosts"]}
        return report
