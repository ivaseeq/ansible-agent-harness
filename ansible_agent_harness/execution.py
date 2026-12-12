"""Observed Ansible outcomes shared by the native and project workers."""

import os
import shlex
import sysconfig
from tempfile import TemporaryDirectory

import ansible_runner

COUNTERS = ("ok", "changed", "failures", "dark", "skipped", "rescued", "ignored")
OUTCOMES = {
    "runner_on_ok": ("ok", "ok"),
    "runner_on_failed": ("failed", "failures"),
    "runner_on_unreachable": ("unreachable", "dark"),
    "runner_on_skipped": ("skipped", "skipped"),
}
TASK_LIMIT = 256
HOST_LIMIT = 256
OUTPUT_LIMIT = 16_384


def effective_mode(entrypoint, args, inventory):
    # Parse the invocation Runner constructs. Leave validation and execution to Ansible.
    from ansible.cli.playbook import PlaybookCLI

    cli = PlaybookCLI(["ansible-playbook"])
    cli.init_parser()
    parser = cli.parser
    parser.add_argument("-h", "--help", "--version", dest="harness_info", action="store_true")
    parser.error = lambda _: parser.exit(2)
    try:
        options = parser.parse_args(
            [*args, *(["-i", "inventory"] if inventory else []), entrypoint]
        )
    except (SystemExit, ValueError):
        return "unknown"
    if any(
        getattr(options, key, False)
        for key in ("harness_info", "syntax", "listhosts", "listtasks", "listtags")
    ):
        return "informational"
    return "check" if options.check else "apply"


def operation_fields(requested_operation, modes):
    modes = set(modes)
    return {
        "requested_operation": requested_operation,
        "effective_mode": modes.pop() if len(modes) == 1 else "unknown",
    }


def public_report(report):
    """Remove opt-in output everywhere a report is persisted."""
    safe = {k: v for k, v in report.items() if k not in {"output_tail", "diff"}}
    if "phases" in safe:
        safe["phases"] = [public_report(phase) for phase in safe["phases"]]
    return safe


class Outcomes:
    def __init__(self, mode, include_output=False):
        self.mode = mode
        self.include_output = include_output
        self.tasks = []
        self.hosts = {}
        self.observed_hosts = {}
        self.task_ids = {}
        self.tasks_truncated = False
        self.hosts_truncated = False
        self.output_tail = b""
        self.output_truncated = False
        self.no_hosts = False
        self.has_recap = False

    def observe(self, event):
        kind = event.get("event")
        data = event.get("event_data", {})
        if kind in OUTCOMES:
            self.record_task(kind, data)
        elif kind == "playbook_on_stats":
            self.has_recap = True
            for host in data.get("processed", {}):
                if len(self.hosts) >= HOST_LIMIT:
                    self.hosts_truncated = True
                    break
                self.hosts[host] = {key: data.get(key, {}).get(host, 0) for key in COUNTERS}
        elif kind == "playbook_on_no_hosts_matched":
            self.no_hosts = True
        elif kind == "verbose":
            # Ansible exits before emitting a recap when --limit matches no hosts.
            line = event.get("stdout", "")
            if "no hosts to target" in line or "no hosts matched" in line:
                self.no_hosts = True

    def record_task(self, kind, data):
        host = data.get("host")
        if not isinstance(host, str) or len(host.encode()) > 255:
            self.tasks_truncated = True
            return
        outcome, counter = OUTCOMES[kind]
        result = data.get("res", {})
        hidden = result.get("_ansible_no_log") or "censored" in result
        changed = result.get("changed") is True if not hidden else None
        if host in self.observed_hosts or len(self.observed_hosts) < HOST_LIMIT:
            counts = self.observed_hosts.setdefault(host, dict.fromkeys(COUNTERS, 0))
            counts[counter] += 1
            counts["changed"] += changed is True
        else:
            self.hosts_truncated = True
        if len(self.tasks) < TASK_LIMIT:
            task = self.task_ids.setdefault(data.get("task_uuid"), len(self.task_ids) + 1)
            item = {
                "task": task,
                "host": host,
                "outcome": outcome,
                "changed": changed,
            }
            if outcome in {"failed", "unreachable"}:
                item["category"] = "unreachable" if outcome == "unreachable" else "task_failed"
            self.tasks.append(item)
        else:
            self.tasks_truncated = True
        if self.include_output and not hidden:
            # Extract only specific result fields. Callback stdout can contain titles,
            # invocation data, or children from a no_log loop.
            for key in ("stdout", "stderr", "msg"):
                if isinstance(value := result.get(key), str) and value:
                    encoded = value[-OUTPUT_LIMIT:].encode("utf-8", errors="replace")
                    combined = self.output_tail + b"\n" + encoded if self.output_tail else encoded
                    self.output_truncated |= (
                        len(value) > OUTPUT_LIMIT or len(combined) > OUTPUT_LIMIT
                    )
                    self.output_tail = combined[-OUTPUT_LIMIT:]

    def report(self, status, rc=None):
        hosts = self.hosts if self.has_recap else self.observed_hosts
        errors = []
        if status == "successful":
            status = "passed"
        elif status == "canceled":
            errors.append({"code": "runner_canceled"})
        elif status == "timeout":
            status = "timed_out"
            errors.append({"code": "runner_timeout"})
        elif status == "unknown":
            errors.append({"code": "worker_result_unknown"})
        elif status != "running":
            status = "failed"
            errors.append({"code": "runner_failed"})
        if self.mode in {"apply", "check"} and not hosts and (self.no_hosts or status == "passed"):
            status = "failed"
            errors = [{"code": "no_host_outcomes"}]
        if status == "passed" and rc != 0:
            status = "failed"
            errors.append({"code": "runner_failed"})
        report = {
            "status": status,
            "rc": rc,
            "hosts": {name: dict(counts) for name, counts in hosts.items()},
            "hosts_truncated": self.hosts_truncated,
            "hosts_complete": self.has_recap and not self.hosts_truncated,
            "tasks": list(self.tasks),
            "tasks_truncated": self.tasks_truncated,
        }
        if errors:
            report["errors"] = errors
        return report


def run_native(
    directory,
    inventory,
    entrypoint,
    args,
    *,
    cancel,
    requested_operation="apply",
    include_output=False,
    timeout=None,
    progress=None,
):
    if (
        not isinstance(entrypoint, str)
        or not entrypoint
        or "\x00" in entrypoint
        or not isinstance(args, list)
        or not all(isinstance(v, str) and "\x00" not in v for v in args)
        or type(include_output) is not bool
    ):
        raise ValueError("Invalid playbook arguments.")
    mode = effective_mode(entrypoint, args, inventory)
    fields = operation_fields(requested_operation, [mode])
    outcomes = Outcomes(mode, include_output=include_output)

    def observe(event):
        outcomes.observe(event)
        if progress and event.get("event") in {*OUTCOMES, "playbook_on_stats"}:
            progress({**fields, **outcomes.report("running")})
        return False

    if cancel():
        return {**fields, **outcomes.report("canceled"), "runner_status": "unstarted"}
    with TemporaryDirectory(prefix="harness-runner-") as temp:
        try:
            result = ansible_runner.run(
                private_data_dir=temp,
                project_dir=str(directory),
                playbook=entrypoint,
                inventory=inventory,
                cmdline=shlex.join(args),
                envvars={
                    "PATH": sysconfig.get_path("scripts")
                    + os.pathsep
                    + os.environ.get("PATH", os.defpath),
                    "ANSIBLE_DISPLAY_ARGS_TO_STDOUT": "False",
                    "ANSIBLE_DEBUG": "False",
                },
                quiet=True,
                timeout=timeout,
                settings={"suppress_output_file": True, "pexpect_timeout": 1},
                cancel_callback=cancel,
                event_handler=observe,
            )
            status, rc = result.status, result.rc
        except Exception:
            status, rc = "unknown", None
    report = {**fields, **outcomes.report(status, rc), "runner_status": status}
    if include_output:
        report.update(
            output_tail=outcomes.output_tail.decode(errors="replace"),
            output_truncated=outcomes.output_truncated,
        )
    return report
