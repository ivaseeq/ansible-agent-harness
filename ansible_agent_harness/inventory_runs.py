"""Run a prepared catalog image against a named operator inventory."""

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from mcp import types

from .approval import (
    ApprovalError,
    Policy,
    canonical,
    digest,
    execute_registered,
    operator_file,
    save_request,
    ssh_host_alias,
    strict_json,
)
from .approved_project import (
    SSHLoginError,
    host_variables,
    read_identity,
    review_targets,
    run_snapshot,
)
from .client import docker_command
from .history import failure
from .playbook import MAX_PLAYBOOK_BYTES
from .project import PROPERTIES, project_args, project_revision, requirements_match

ALIAS = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")
NAMES = {"list_inventory_targets", "preview_inventory_project", "apply_inventory_project"}


def read_tree(root, *, operator=False):
    files = {}
    size = 0
    for path in root.rglob("*"):
        if ".git" in path.relative_to(root).parts:
            continue
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Only regular project files are supported.")
        if path.is_dir():
            continue
        size += path.stat().st_size
        if size > MAX_PLAYBOOK_BYTES or len(files) >= 256:
            raise ValueError("Project exceeds snapshot limits.")
        files[path.relative_to(root).as_posix()] = (
            operator_file(path) if operator else path.read_bytes()
        ).decode()
    return files


def inventory_worker():
    # Expand native INI/YAML and adjacent group_vars/host_vars before supplying SSH identities.
    data = json.load(sys.stdin)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, value in data["files"].items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
        inventory = json.loads(
            subprocess.check_output(
                ["ansible-inventory", "-i", str(root / data["name"]), "--list", "--export"],
                timeout=30,
            )
        )
        if data["group"] not in inventory:
            raise ValueError("Unknown inventory group")

        def members(group):
            entry = inventory.get(group, {})
            return set(entry.get("hosts", [])) | {
                h for c in entry.get("children", []) for h in members(c)
            }

        selected = members(data["group"])
        included = {g for g in inventory if g != "_meta" and members(g) & selected}
        groups = {
            g: {
                "hosts": [h for h in inventory[g].get("hosts", []) if h in selected],
                "children": [c for c in inventory[g].get("children", []) if c in included],
                "vars": inventory[g].get("vars", {}),
            }
            for g in inventory
            if g in included
        }
        hosts = {h: inventory["_meta"]["hostvars"].get(h, {}) for h in sorted(selected)}
        print(json.dumps({"hosts": hosts, "groups": groups}))


@dataclass
class Runtime:
    image: str
    inventories: dict


def trusted_runtime(config, image):
    if set(config) != {"inventory", "group", "network", "known_hosts", "preview", "apply"}:
        raise ValueError("Invalid target configuration.")
    if not ALIAS.fullmatch(config["group"]) or not re.fullmatch("[0-9a-f]{64}", config["network"]):
        raise ValueError("Invalid target group or network ID.")
    inventory = Path(config["inventory"])
    if not inventory.is_absolute():
        raise ValueError("Use an absolute inventory path.")
    files = {inventory.name: operator_file(inventory).decode()}
    for subdir in ["group_vars", "host_vars"]:
        directory = inventory.parent / subdir
        if directory.is_symlink():
            raise ValueError("Use a regular inventory variables directory.")
        if directory.is_dir():
            files.update(
                {subdir + "/" + n: v for n, v in read_tree(directory, operator=True).items()}
            )
    cmd = docker_command(image)
    cmd[-1:-1] = ["--entrypoint", "python"]
    probe = subprocess.run(
        [*cmd, "-I", "-m", "ansible_agent_harness.inventory_runs"],
        input=canonical({"name": inventory.name, "files": files, "group": config["group"]}),
        check=True,
        capture_output=True,
        timeout=60,
    )
    parsed = strict_json(probe.stdout)
    hosts = parsed["hosts"]
    if not hosts or not all(ssh_host_alias(h) for h in hosts):
        raise ValueError("Invalid SSH host alias.")
    if any(
        k in variables
        for variables in [*hosts.values(), *(g["vars"] for g in parsed["groups"].values())]
        for k in (
            "ansible_password",
            "ansible_ssh_pass",
            "ansible_ssh_password",
            "ansible_become_password",
            "ansible_become_pass",
            "ansible_private_key",
            "ansible_ssh_private_key",
            "ansible_ssh_user",
        )
    ):
        raise ValueError(
            "Keep transport credentials and account overrides outside the project inventory."
        )
    inputs = {
        "network": config["network"].encode(),
        "groups": canonical(parsed["groups"]),
        "known_hosts": operator_file(Path(config["known_hosts"])),
        "inventory_source": canonical(files),
    }
    identities = {}
    for mode, field in (("preview", "check_inventory"), ("apply", "inventory")):
        access = config[mode]
        if set(access) != {"user", "key"}:
            raise ValueError("Provide a target SSH login and key.")
        keys = access["key"]
        keys = keys if isinstance(keys, dict) else dict.fromkeys(hosts, keys)
        scoped = {}
        identities[mode] = set()
        for h, variables in hosts.items():
            key = Path(keys[h])
            private, public = read_identity(key)
            inputs[field + "/" + h] = private
            identities[mode].add(public)
            scoped[h] = {**variables, "ansible_connection": "ssh", "ansible_user": access["user"]}
        inputs[field] = canonical({config["group"]: {"hosts": scoped}})
    if identities["preview"] & identities["apply"]:
        raise ValueError("Use separate SSH identities for preview and apply.")
    return Runtime(image, inputs)


class InventoryRuns:
    names = NAMES

    def __init__(self, path, root=None):
        self.path = Path(path).resolve(strict=True)
        self.root = Path(root).resolve(strict=True) if root else None
        self.runs = {}

    def targets(self):
        targets = strict_json(operator_file(self.path))
        if not isinstance(targets, dict) or not all(ALIAS.fullmatch(k) for k in targets):
            raise ValueError("Invalid operator target configuration.")
        return targets

    def tools(self):
        def tool(name, description, fields, required):
            return types.Tool(
                name=name,
                description=description,
                inputSchema={
                    "type": "object",
                    "properties": fields,
                    "required": required,
                    "additionalProperties": False,
                },
            )

        string = {"type": "string"}
        return [
            tool(
                "list_inventory_targets",
                "List operator-configured SSH groups and approval modes.",
                {},
                [],
            ),
            tool(
                "preview_inventory_project",
                "Preview a project on an SSH group using the environment_id from prepare_environment. Omit files to use the configured project root.",
                {
                    "environment_id": string,
                    "target": string,
                    "entrypoint": string,
                    "files": PROPERTIES["files"],
                    "args": PROPERTIES["args"],
                    "hosts": {"type": "array", "items": string},
                },
                ["environment_id", "target", "entrypoint"],
            ),
            tool(
                "apply_inventory_project",
                "Apply the exact SSH preview by execution_id, with the staged environment and project.",
                {"execution_id": string},
                ["execution_id"],
            ),
        ]

    def runtime(self, target, image):
        config = self.targets().get(target)
        if config is None:
            raise ApprovalError("unknown_inventory_target")
        if set(config) == {"approval_config"}:
            path = Path(config["approval_config"])
            if not path.is_absolute():
                raise ValueError("Use an absolute approval configuration path.")
            policy = Policy.load(path, environment_id=image)
            if policy.inventories is None:
                raise ValueError("Expected an SSH approval policy.")
            return policy, path
        return trusted_runtime(config, image), None

    def dispatch(
        self,
        name,
        arguments,
        prepared,
        *,
        run_id=None,
        cancel=lambda: False,
        progress=None,
        signed_preview=None,
    ):
        if name == "list_inventory_targets":
            if arguments:
                raise ValueError
            return {
                "status": "ok",
                "targets": [
                    {"target": k, "requires_approval": "approval_config" in v}
                    for k, v in self.targets().items()
                ],
            }
        if name == "apply_inventory_project":
            execution_id = arguments.get("execution_id")
            if set(arguments) != {"execution_id"} or not isinstance(execution_id, str):
                raise ApprovalError("unknown_execution")
            run = self.runs.get(execution_id)
            if run is None:
                saved = signed_preview(execution_id) if signed_preview else None
                if saved is None:
                    raise ApprovalError("unknown_execution")
                _, path = self.runtime(saved["target"], saved["environment_id"])
                if path is None:
                    raise ApprovalError("inventory_or_policy_changed")
                receipt = {
                    k: saved[k]
                    for k in (
                        "environment_id",
                        "python",
                        "ansible_core",
                        "ansible_runner",
                        "collections",
                        "target",
                        "group",
                        "revision",
                        "execution_id",
                        "requires_approval",
                        "expires_at",
                    )
                }
                return {
                    **receipt,
                    **execute_registered(
                        path,
                        saved["request_id"],
                        run_id=run_id,
                        cancel=cancel,
                        progress=progress,
                    ),
                }
            runtime, path = self.runtime(run["target"], run["environment"]["environment_id"])
            if path != run["approval_path"] or self.binding(runtime) != run["binding"]:
                raise ApprovalError("inventory_or_policy_changed")
            if path:
                report = execute_registered(
                    path, run["request_id"], run_id=run_id, cancel=cancel, progress=progress
                )
            else:
                report = run_snapshot(
                    runtime,
                    run["project"],
                    preview=False,
                    native_limit=True,
                    execution_hosts=run["execution_hosts"],
                    cancel=cancel,
                    progress=progress,
                )
            return {**run["receipt"], **report}
        if set(arguments) - {"target", "entrypoint", "files", "args", "hosts", "environment_id"}:
            raise ValueError
        image = arguments["environment_id"]
        env = next((v for v in prepared.values() if v["environment_id"] == image), None)
        if env is None:
            raise ApprovalError("environment_not_prepared")
        target = arguments["target"]
        runtime, approval = self.runtime(target, image)
        group, inventory = host_variables(runtime.inventories["inventory"])
        hosts = arguments.get("hosts", sorted(inventory))
        if (
            not isinstance(hosts, list)
            or not hosts
            or not all(isinstance(h, str) for h in hosts)
            or len(set(hosts)) != len(hosts)
            or not set(hosts) <= inventory.keys()
        ):
            raise ApprovalError("hosts_outside_target")
        if approval and not set(hosts) <= set(runtime.targets["hosts"]):
            raise ApprovalError("hosts_outside_policy")
        review_targets(runtime, hosts)
        files = arguments.get("files")
        if files is None and self.root:
            files = read_tree(self.root)
        if isinstance(files, dict) and any(
            isinstance(v, str) and re.search(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----", v)
            for v in files.values()
        ):
            raise ApprovalError("project_contains_private_identity")
        entry = arguments["entrypoint"]
        revision = project_revision(files, entry)
        if "requirements.yml" in files and not requirements_match(
            files["requirements.yml"], env["collections"]
        ):
            raise ApprovalError("project_collection_mismatch")
        project = {
            "entrypoint": entry,
            "files": files,
            "hosts": hosts,
            "args": project_args(arguments.get("args", [])),
        }
        preview = run_snapshot(
            runtime,
            project,
            preview=True,
            native_limit=True,
            require_all=False,
            cancel=cancel,
            progress=progress,
        )
        environment = {
            k: env[k]
            for k in ("environment_id", "python", "ansible_core", "ansible_runner", "collections")
        }
        receipt = {**environment, "target": target, "group": group, "revision": revision}
        if preview["status"] != "passed" or preview["effective_mode"] == "informational":
            return {**receipt, **preview}
        # A native --limit can narrow the group. Only those hosts receive keys on apply.
        execution_hosts = sorted(preview["hosts"])
        execution = str(uuid4())
        rid = None
        if approval:
            staged = save_request(
                runtime,
                canonical(project),
                {
                    "project": project,
                    "revision": revision,
                    "native_limit": True,
                    "selected_endpoints": review_targets(runtime, execution_hosts),
                    "execution_hosts": execution_hosts,
                    "preview": preview,
                },
            )
            rid = staged["request_id"]
            receipt.update(staged)
        receipt.update(execution_id=execution, requires_approval=bool(approval))
        if len(self.runs) >= 64:
            del self.runs[next(iter(self.runs))]
        self.runs[execution] = dict(
            target=target,
            environment=environment,
            project=project,
            receipt=receipt,
            request_id=rid,
            approval_path=approval,
            binding=self.binding(runtime),
            execution_hosts=execution_hosts,
        )
        return {**receipt, **preview}

    @staticmethod
    def binding(runtime):
        if isinstance(runtime, Policy):
            return runtime.binding()
        return {k: digest(v) for k, v in runtime.inventories.items()}

    def execute(
        self,
        name,
        arguments,
        prepared,
        run_id=None,
        cancel=lambda: False,
        progress=None,
        signed_preview=None,
    ):
        try:
            return self.dispatch(
                name,
                arguments,
                prepared,
                run_id=run_id,
                cancel=cancel,
                progress=progress,
                signed_preview=signed_preview,
            )
        except SSHLoginError:
            return failure("invalid_inventory_request_or_configuration")
        except ApprovalError as exc:
            return failure(str(exc))
        except subprocess.SubprocessError:
            return failure("environment_or_inventory_unavailable")
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            return failure("invalid_inventory_request_or_configuration")


if __name__ == "__main__":
    inventory_worker()
