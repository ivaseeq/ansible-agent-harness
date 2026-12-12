"""Immutable worker inputs for operator-approved SSH projects."""

import asyncio
import json
import os
import re
import select
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from .approval import IMAGE, ApprovalError, operator_file, ssh_host_alias, strict_json
from .client import docker_command, docker_local
from .execution import COUNTERS, operation_fields, run_native
from .fingerprint import source_fingerprint
from .project import project_revision


class SSHLoginError(ApprovalError):
    pass


def literal_ssh_login(user):
    return (
        isinstance(user, str)
        and bool(user)
        and not any(token in user for token in ("{{", "{%", "{#"))
        and not any(ord(char) < 32 or ord(char) == 127 for char in user)
    )


def open_ssh_preserves_login(user):
    # Match the single User option produced by Ansible's native SSH plugin.
    probe = subprocess.run(
        ["ssh", "-G", "-F", "/dev/null", "-o", f'User="{user}"', "--", "harness.invalid"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=5,
    )
    return probe.returncode == 0 and b"user " + user.encode() in probe.stdout.split(b"\n")


def host_variables(raw):
    inventory = strict_json(raw)
    if not isinstance(inventory, dict) or len(inventory) != 1:
        raise ApprovalError("Use a static JSON inventory with one host group.")
    group, entry = next(iter(inventory.items()))
    hosts = {h: {**entry.get("vars", {}), **v} for h, v in entry["hosts"].items()}
    if not hosts or not all(ssh_host_alias(name) for name in hosts):
        raise ApprovalError("Invalid protected inventory alias.")
    return group, hosts


def read_identity(key):
    if not key.is_absolute() or key.lstat().st_mode & 0o077:
        raise ApprovalError("Use an absolute path to a private SSH identity.")
    private = operator_file(key)
    with NamedTemporaryFile() as snapshot:
        snapshot.write(private)
        snapshot.flush()
        public = subprocess.run(
            ["/usr/bin/ssh-keygen", "-y", "-P", "", "-f", snapshot.name],
            check=True,
            capture_output=True,
            timeout=5,
        ).stdout.split()[:2]
    identity = tuple(public)
    return private, identity


def load_runtime(config):
    if not isinstance(config, dict) or set(config) != {
        "image",
        "network",
        "inventory",
        "check_inventory",
        "known_hosts",
    }:
        raise ApprovalError(
            "Provide a pinned SSH image, Docker network ID, inventories and known_hosts."
        )
    if not IMAGE.fullmatch(config["image"]) or not re.fullmatch(r"[0-9a-f]{64}", config["network"]):
        raise ApprovalError("Pin the image and Docker network by full ID.")
    inputs = {"network": config["network"].encode()}
    identities = set()
    for field in ("inventory", "check_inventory", "known_hosts"):
        path = Path(config[field])
        if not path.is_absolute():
            raise ApprovalError("Use absolute operator paths.")
        inputs[field] = operator_file(path)
        if field == "known_hosts":
            continue
        _, hosts = host_variables(inputs[field])
        for host, variables in hosts.items():
            key = Path(variables["ansible_ssh_private_key_file"])
            private, identity = read_identity(key)
            if identity in identities:
                raise ApprovalError(
                    "Use distinct SSH identities for each protected host and access level."
                )
            identities.add(identity)
            inputs[field + "/" + host] = private
    return config["image"], inputs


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


def review_targets(policy, names):
    result = {}
    for field in ("inventory", "check_inventory"):
        _, hosts = host_variables(policy.inventories[field])
        for name in names:
            if name not in hosts:
                raise ApprovalError("The selected hosts must exist in both inventories.")
            entry = hosts[name]
            endpoint = {
                "address": entry.get("ansible_host", name),
                "port": entry.get("ansible_port", 22),
            }
            account = entry.get("ansible_user")
            if not literal_ssh_login(account) or "ansible_ssh_user" in entry:
                raise SSHLoginError("Provide a literal ansible_user for each SSH host.")
            if (
                not isinstance(endpoint["address"], str)
                or type(endpoint["port"]) is not int
                or not 1 <= endpoint["port"] <= 65535
            ):
                raise ApprovalError(
                    "Provide a static SSH endpoint and user for each protected host."
                )
            if field == "inventory":
                result[name] = {**endpoint, "apply_user": account}
            elif any(result[name][k] != v for k, v in endpoint.items()):
                raise ApprovalError("Preview the same endpoint through a separate account.")
            elif result[name]["apply_user"] == account:
                raise SSHLoginError("Use separate SSH accounts for preview and apply.")
            else:
                result[name]["preview_user"] = account
    return result


def run_snapshot(
    policy,
    project,
    *,
    preview,
    native_limit=False,
    require_all=True,
    execution_hosts=None,
    cancel=lambda: False,
    progress=None,
):
    inputs = policy.inventories
    field = "check_inventory" if preview else "inventory"
    group, hosts = host_variables(inputs[field])
    if not set(project["hosts"]) <= hosts.keys():
        raise ApprovalError("The selected hosts must exist in both inventories.")
    selected = {h: dict(hosts[h]) for h in project["hosts"]}
    permitted = set(selected) if execution_hosts is None else set(execution_hosts)
    if not permitted or not permitted <= selected.keys():
        raise ApprovalError("Invalid preview host set.")
    endpoints = review_targets(policy, sorted(permitted))
    keys = {}
    for host, variables in selected.items():
        name = "unavailable"
        if host in permitted:
            name = f"key-{len(keys)}"
            keys[name] = inputs[field + "/" + host].decode()
        variables.update(
            ansible_ssh_private_key_file="/tmp/credentials/" + name,
            ansible_host_key_checking=True,
            ansible_ssh_host_key_checking=True,
            ansible_ssh_common_args=f"-o HostKeyAlias={host} -o UserKnownHostsFile=/tmp/credentials/known_hosts "
            "-o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes",
        )
    inventory = {group: {"hosts": selected}}
    if "groups" in inputs:
        inventory = {
            name: {
                "hosts": {h: {} for h in details["hosts"] if h in selected},
                "children": {g: {} for g in details["children"]},
                "vars": details["vars"],
            }
            for name, details in strict_json(inputs["groups"]).items()
        }
        inventory.setdefault("all", {})["hosts"] = selected
    payload = {
        "project": project,
        "keys": keys,
        "logins": sorted(
            {
                target[phase]
                for target in endpoints.values()
                for phase in ("preview_user", "apply_user")
            }
        ),
        "known_hosts": inputs["known_hosts"].decode(),
        "inventory": inventory,
        "native_limit": native_limit,
        "preview": preview,
        "source": source_fingerprint(),
    }
    name = "ah-approved-" + uuid4().hex
    probe = subprocess.run(
        [*docker_local(), "image", "inspect", policy.image],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
    )
    if probe.returncode:
        return {
            **operation_fields("preview" if preview else "apply", []),
            "status": "error",
            "hosts": {},
            "tasks": [],
            "errors": [{"code": "environment_or_inventory_unavailable"}],
        }
    command = docker_command(policy.image)
    command[command.index("--network=none")] = "--network=" + inputs["network"].decode()
    command[-1:-1] = ["--name", name, "--log-driver=none", "--entrypoint", "python"]
    command += ["-I", "-m", "ansible_agent_harness.approved_project"]

    operation = "preview" if preview else "apply"
    partial = {**operation_fields(operation, []), "hosts": {}, "tasks": []}

    def validate(report):
        if report.get("invalid_ssh_login"):
            raise SSHLoginError("OpenSSH could not preserve a literal SSH login.")
        raw = report["hosts"]
        if not isinstance(raw, dict) or set(raw) - permitted:
            raise ApprovalError("Unexpected SSH host in the worker recap.")
        for counters in raw.values():
            if set(counters) != set(COUNTERS) or not all(
                type(n) is int and 0 <= n < 2**31 for n in counters.values()
            ):
                raise ApprovalError("Invalid SSH recap.")
        if any(task["host"] not in permitted for task in report.get("tasks", [])):
            raise ApprovalError("Unexpected SSH host in the worker tasks.")
        return report

    async def collect():
        nonlocal partial
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            limit=512 * 1024,
        )

        async def signal_cancel():
            while not cancel():
                await asyncio.sleep(0.2)
            # The worker treats closed stdin as a cancellation request.
            process.stdin.close()

        signal = asyncio.create_task(signal_cancel())
        try:
            async with asyncio.timeout(240):
                process.stdin.write(json.dumps(payload).encode() + b"\n")
                await process.stdin.drain()
                final = None
                while line := await process.stdout.readline():
                    frame = strict_json(line)
                    if "progress" in frame:
                        partial = validate(frame["progress"])
                        if progress:
                            progress(partial)
                    else:
                        final = validate(frame["result"])
                if await process.wait() == 0 and final is not None:
                    return final
                raise OSError("The pinned SSH worker did not complete.")
        finally:
            signal.cancel()
            process.stdin.close()
            if process.returncode is None:
                await asyncio.to_thread(
                    subprocess.run,
                    [*docker_local(), "rm", "-f", name],
                    capture_output=True,
                    timeout=15,
                )
                async with asyncio.timeout(10):
                    await process.wait()

    if cancel():
        return {**partial, "status": "canceled", "errors": [{"code": "canceled_before_start"}]}
    try:
        report = asyncio.run(collect())
    except SSHLoginError:
        raise
    except (ApprovalError, OSError, TimeoutError, ValueError, subprocess.SubprocessError):
        return {**partial, "status": "unknown", "errors": [{"code": "worker_result_unknown"}]}
    if report["status"] == "passed" and report["effective_mode"] != "informational":
        raw = report["hosts"]
        if not report["hosts_complete"]:
            report.update(status="failed", errors=[{"code": "incomplete_ssh_recap"}])
        elif (require_all and raw.keys() != permitted) or any(
            c["failures"] or c["dark"] for c in raw.values()
        ):
            report.update(status="failed", errors=[{"code": "unsuccessful_ssh_hosts"}])
    return report


def worker():
    data = json.loads(sys.stdin.buffer.readline())
    if data["source"] != source_fingerprint():
        raise ValueError("Stale SSH worker")
    if not all(open_ssh_preserves_login(user) for user in data["logins"]):
        print(json.dumps({"result": {"invalid_ssh_login": True}}), flush=True)
        return
    # Runner otherwise injects False before the native SSH plugin builds its argv.
    os.environ["ANSIBLE_HOST_KEY_CHECKING"] = "True"
    os.umask(0o077)
    Path("/tmp/home").mkdir(exist_ok=True)
    credentials = Path("/tmp/credentials")
    credentials.mkdir()
    for name, value in data["keys"].items():
        (credentials / name).write_text(value)
    (credentials / "known_hosts").write_text(data["known_hosts"])
    project = data["project"]
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "project"
        for name, value in project["files"].items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value.encode())
        inventory = Path(tmp) / "inventory.json"
        inventory.write_text(json.dumps(data["inventory"]))
        args = ["--check", "--diff"] if data["preview"] else []
        args += project["args"]
        if not data.get("native_limit"):
            args += ["--limit", ",".join(project["hosts"])]

        def progress(report):
            print(json.dumps({"progress": report}), flush=True)

        result = run_native(
            root,
            str(inventory),
            project["entrypoint"],
            args,
            cancel=lambda: bool(select.select([sys.stdin], [], [], 0)[0]),
            requested_operation="preview" if data["preview"] else "apply",
            timeout=210,
            progress=progress,
        )
        print(json.dumps({"result": result}), flush=True)


if __name__ == "__main__":
    worker()
