"""Local decision registration for an operator-controlled CI process."""

import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .playbook import MAX_PLAYBOOK_BYTES, load_playbook

NAMESPACE = "ansible-harness-approval-v1"
LEDGER = "approvals.sqlite3"
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}\Z")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}\Z")
REVISION = re.compile(r"[0-9a-f]{64}\Z")
MAX_INPUT = 1024 * 1024


class ApprovalError(Exception):
    """A refusal message safe to display."""


def canonical(value):
    return (
        json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, limit=MAX_INPUT):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ApprovalError("Provide a regular input file.")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ApprovalError("The input file exceeds the size limit.")
    return data


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ApprovalError("Duplicate JSON key.")
        result[key] = value
    return result


def strict_json(data):
    def invalid_number(_):
        raise ApprovalError("Invalid JSON number.")

    return json.loads(
        data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=invalid_number
    )


def operator_file(path):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid not in (0, os.getuid())
        or info.st_mode & 0o022
    ):
        raise ApprovalError("Check the owner and permissions of the operator file.")
    return read_file(path)


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def ssh_host_alias(value):
    # Used literally in Ansible host patterns and OpenSSH HostKeyAlias.
    return (
        isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", value) is not None
    )


@dataclass(frozen=True)
class Policy:
    state: Path
    image: str
    targets: dict
    targets_sha256: str
    principal: str
    key: str
    ttl: int
    inventories: dict | None = None

    @classmethod
    def load(cls, config_path, *, environment_id=None, request_id=None):
        cfg = strict_json(operator_file(config_path))
        fields = {"state_dir", "target_snapshot", "public_key", "image", "principal", "ttl_seconds"}
        if not isinstance(cfg, dict) or set(cfg) not in (fields, fields - {"image"} | {"operator"}):
            raise ApprovalError("Invalid CI configuration schema.")
        inventories = None
        if "operator" in cfg:
            image = cfg["operator"]["image"]
        else:
            image = cfg["image"]
        if "operator" not in cfg and (not isinstance(image, str) or not IMAGE.fullmatch(image)):
            raise ApprovalError("Provide a local sha256 image ID.")
        if (
            not identifier(cfg["principal"])
            or type(cfg["ttl_seconds"]) is not int
            or cfg["ttl_seconds"] <= 0
        ):
            raise ApprovalError("Invalid approver identity or validity period.")
        state, snapshot, public_key = (
            Path(cfg[k]) for k in ("state_dir", "target_snapshot", "public_key")
        )
        if not all(p.is_absolute() for p in (state, snapshot, public_key)):
            raise ApprovalError("Operator resources require absolute paths.")
        info = state.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ApprovalError(
                "The CI process must own the state directory and restrict it to mode 0700."
            )
        if "operator" in cfg:
            from .approved_project import load_runtime

            if image == "prepared":
                if environment_id is None and request_id:
                    if (state / LEDGER).is_symlink():
                        raise ApprovalError("Invalid ledger path.")
                    with closing(sqlite3.connect(state / LEDGER)) as db:
                        db.row_factory = sqlite3.Row
                        environment_id = strict_json(lookup(db, request_id)["manifest"])[
                            "environment_id"
                        ]
                image = environment_id
            if (
                not isinstance(image, str)
                or not IMAGE.fullmatch(image)
                or (environment_id and environment_id != image)
            ):
                raise ApprovalError("The prepared environment differs from the approval policy.")
            image, inventories = load_runtime({**cfg["operator"], "image": image})
        raw_snapshot = operator_file(snapshot)
        targets = strict_json(raw_snapshot)
        if (
            not isinstance(targets, dict)
            or set(targets) != {"group", "hosts"}
            or not identifier(targets["group"])
        ):
            raise ApprovalError("Invalid group in the target snapshot.")
        hosts = targets["hosts"]
        if (
            not isinstance(hosts, list)
            or not hosts
            or not all((ssh_host_alias if inventories else identifier)(h) for h in hosts)
            or len(set(hosts)) != len(hosts)
        ):
            raise ApprovalError("Provide a nonempty list of unique target IDs.")
        fields = operator_file(public_key).decode("ascii").strip().split()
        if len(fields) < 2 or fields[0] != "ssh-ed25519":
            raise ApprovalError("An Ed25519 public key is required.")
        raw_key = base64.b64decode(fields[1], validate=True)
        if len(raw_key) != 51 or not raw_key.startswith(b"\0\0\0\x0bssh-ed25519\0\0\0 "):
            raise ApprovalError("Invalid Ed25519 public key.")
        return cls(
            state,
            image,
            targets,
            digest(raw_snapshot),
            cfg["principal"],
            "ssh-ed25519 " + fields[1],
            cfg["ttl_seconds"],
            inventories,
        )

    def binding(self):
        return {
            "environment_id": self.image,
            **(
                {"operator_input_sha256": {k: digest(v) for k, v in self.inventories.items()}}
                if self.inventories is not None
                else {}
            ),
            "target_snapshot": self.targets,
            "target_snapshot_sha256": self.targets_sha256,
            "approver": self.principal,
            "approver_key_sha256": digest(self.key.encode("ascii")),
            "ttl_seconds": self.ttl,
        }


def connect(policy):
    path = policy.state / LEDGER
    if path.is_symlink():
        raise ApprovalError("Invalid decision ledger path.")
    db = sqlite3.connect(path, isolation_level=None, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, manifest BLOB NOT NULL,
            decision BLOB, signature BLOB, registered_at INTEGER
        )""")
    except BaseException:
        db.close()
        raise
    return db


def trusted_retest(playbook, image):
    from .client import retest

    return retest(playbook, image)


def stage(policy, playbook_path):
    raw = read_file(playbook_path, MAX_PLAYBOOK_BYTES)
    if policy.inventories is not None:
        from .approved_project import read_request, review_targets, run_snapshot

        project, revision = read_request(raw, policy)
        endpoints = review_targets(policy, project["hosts"])
        preview = run_snapshot(policy, project, preview=True)
        if preview["status"] != "passed":
            raise ApprovalError("Preview failed for the selected project and hosts.")
        return save_request(
            policy,
            raw,
            {
                "project": project,
                "revision": revision,
                "selected_endpoints": endpoints,
                "preview": preview,
            },
        )
    try:
        playbook = strict_json(raw)
        input_playbook = playbook
    except json.JSONDecodeError:
        input_playbook = raw.decode("utf-8")
        playbook = load_playbook(input_playbook)
    try:
        report = trusted_retest(input_playbook, policy.image)
    except Exception:
        raise ApprovalError("The trusted MCP client could not repeat the lab test.") from None
    if (
        not isinstance(report, dict)
        or report.get("ok") is not True
        or report.get("environment_id") != policy.image
        or not identifier(report.get("run_id"))
        or not isinstance(report.get("revision"), str)
        or not REVISION.fullmatch(report["revision"])
    ):
        raise ApprovalError("The trusted retest did not pass in the selected image.")

    return save_request(
        policy,
        raw,
        {
            "playbook": playbook,
            "revision": report["revision"],
            "retest_run_id": report["run_id"],
        },
    )


def save_request(policy, raw, payload):
    now = int(time.time())
    request_id = str(uuid.uuid4())
    manifest = {
        "protocol": NAMESPACE,
        "request_id": request_id,
        **policy.binding(),
        **payload,
        "package_sha256": digest(raw),
        "issued_at": now,
        "expires_at": now + policy.ttl,
    }
    with closing(connect(policy)) as db:
        db.execute(
            "INSERT INTO requests(id, manifest) VALUES (?, ?)", (request_id, canonical(manifest))
        )
    return {"request_id": request_id, "expires_at": manifest["expires_at"]}


def lookup(db, request_id):
    row = db.execute(
        "SELECT manifest, decision, signature, registered_at FROM requests WHERE id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        raise ApprovalError("The CI ledger does not contain this request.")
    return row


def validate_binding(manifest, policy):
    if any(manifest.get(k) != v for k, v in policy.binding().items()):
        raise ApprovalError("The CI configuration or target snapshot changed.")


def validate_time(manifest, now):
    if not manifest["issued_at"] <= now < manifest["expires_at"]:
        raise ApprovalError("The request is outside its validity period.")


def review(policy, request_id, decision):
    if decision not in ("approve", "reject"):
        raise ApprovalError("Invalid decision.")
    with closing(connect(policy)) as db:
        row = lookup(db, request_id)
    if row["decision"] is not None:
        raise ApprovalError("A decision for this request is already registered.")
    manifest = strict_json(row["manifest"])
    validate_binding(manifest, policy)
    validate_time(manifest, int(time.time()))
    return canonical({"decision": decision, "request": manifest})


def verify(policy, statement, signature):
    with tempfile.TemporaryDirectory(dir=policy.state) as tmp:
        allowed = Path(tmp) / "allowed_signers"
        allowed.write_text(f"{policy.principal} {policy.key}\n", encoding="ascii")
        sigfile = Path(tmp) / "decision.sig"
        sigfile.write_bytes(signature)
        args = [
            "/usr/bin/ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(allowed),
            "-I",
            policy.principal,
            "-n",
            NAMESPACE,
            "-s",
            str(sigfile),
        ]
        check = subprocess.run(
            args, input=statement, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10
        )
        if check.returncode:
            raise ApprovalError("The approver signature is invalid.")


def register(config_path, request_id, playbook_path, statement_path, signature_path):
    policy = Policy.load(config_path, request_id=request_id)
    # Read the signed material once so verification and registration use the same bytes.
    statement = read_file(statement_path, 16 * MAX_INPUT)
    signature = read_file(signature_path, 8192)
    with closing(connect(policy)) as db:
        manifest = strict_json(lookup(db, request_id)["manifest"])
        validate_binding(manifest, policy)
        choices = ("approve", "reject")
        choice = next(
            (
                value
                for value in choices
                if statement == canonical({"decision": value, "request": manifest})
            ),
            None,
        )
        if choice is None:
            raise ApprovalError("The signed decision differs from the staged request.")
        verify(policy, statement, signature)
        db.execute("BEGIN IMMEDIATE")
        row = lookup(db, request_id)
        current = Policy.load(config_path, request_id=request_id)
        if current.state != policy.state or manifest["package_sha256"] != digest(
            read_file(playbook_path, MAX_PLAYBOOK_BYTES)
            if playbook_path
            else canonical(manifest["project"])
        ):
            raise ApprovalError("The decision ledger or request bytes changed.")
        validate_binding(manifest, current)
        existing = row["decision"] is not None
        if existing:
            if row["decision"] != statement or row["signature"] != signature:
                raise ApprovalError("Different decision or signature bytes are already registered.")
            registered_at = row["registered_at"]
        else:
            registered_at = int(time.time())
            validate_time(manifest, registered_at)
            db.execute(
                "UPDATE requests SET decision=?, signature=?, registered_at=? WHERE id=?",
                (statement, signature, registered_at, request_id),
            )
        db.commit()
    return {
        "request_id": request_id,
        "registered_decision": choice,
        "registered_at": registered_at,
        "delivery": "existing" if existing else "new",
    }


def execute_registered(
    config_path, request_id, *, run_id=None, cancel=lambda: False, progress=None
):
    from .approved_project import run_snapshot
    from .execution import operation_fields, public_report

    policy = Policy.load(config_path, request_id=request_id)
    if policy.inventories is None:
        raise ApprovalError("Execution requires an operator SSH inventory.")
    with closing(connect(policy)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS executions (id TEXT PRIMARY KEY, receipt BLOB)")
        db.execute("BEGIN IMMEDIATE")
        row = lookup(db, request_id)
        manifest = strict_json(row["manifest"])
        if "project" not in manifest or row["decision"] != canonical(
            {"decision": "approve", "request": manifest}
        ):
            raise ApprovalError("An exact signed project approval is required.")
        verify(policy, row["decision"], row["signature"])
        validate_binding(manifest, policy)
        existing = db.execute("SELECT receipt FROM executions WHERE id=?", (request_id,)).fetchone()
        if existing is not None:
            if existing["receipt"] is None:
                raise ApprovalError(
                    "Execution claimed. Reconcile target state before authorizing another write."
                )
            receipt = strict_json(existing["receipt"])
            return {
                **operation_fields("apply", []),
                "run_id": request_id.replace("-", ""),
                "execution_state": receipt["status"],
                **receipt,
                "delivery": "existing",
            }
        validate_time(manifest, int(time.time()))
        if cancel():
            return {
                **operation_fields("apply", []),
                "status": "canceled",
                "errors": [{"code": "canceled_before_start"}],
            }
        db.execute("INSERT INTO executions(id) VALUES (?)", (request_id,))
        db.commit()
        # A crash anywhere after this durable claim can never automatically replay a write.
        report = run_snapshot(
            policy,
            manifest["project"],
            preview=False,
            native_limit=manifest.get("native_limit", False),
            execution_hosts=manifest.get("execution_hosts"),
            cancel=cancel,
            progress=progress,
        )
        receipt = {
            "run_id": run_id or uuid.uuid4().hex,
            "request_id": request_id,
            "revision": manifest["revision"],
            "execution_state": report["status"],
            **public_report(report),
        }
        db.execute("UPDATE executions SET receipt=? WHERE id=?", (canonical(receipt), request_id))
    return {**receipt, "delivery": "new"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    stage_cmd = commands.add_parser("stage")
    stage_cmd.add_argument("playbook", type=Path)
    commands.add_parser("execute").add_argument("request_id")
    review_cmd = commands.add_parser("review")
    review_cmd.add_argument("request_id")
    review_cmd.add_argument("decision", choices=("approve", "reject"))
    register_cmd = commands.add_parser("register")
    register_cmd.add_argument("request_id")
    register_cmd.add_argument("playbook", type=Path, nargs="?")
    register_cmd.add_argument("statement", type=Path)
    register_cmd.add_argument("signature", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "execute":
            result = execute_registered(args.config, args.request_id)
        elif args.action == "register":
            result = register(
                args.config, args.request_id, args.playbook, args.statement, args.signature
            )
        else:
            policy = Policy.load(args.config, request_id=getattr(args, "request_id", None))
            if args.action == "review":
                sys.stdout.buffer.write(review(policy, args.request_id, args.decision))
                return 0
            result = stage(policy, args.playbook)
    except ApprovalError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (
        OSError,
        ValueError,
        TypeError,
        RecursionError,
        subprocess.SubprocessError,
        sqlite3.Error,
    ):
        print(
            "Check the input files, configuration and availability of local CI tools.",
            file=sys.stderr,
        )
        return 1
    sys.stdout.buffer.write(canonical(result))
    return int(result.get("status") == "failed")


if __name__ == "__main__":
    sys.exit(main())
