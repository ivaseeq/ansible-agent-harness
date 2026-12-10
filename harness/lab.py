"""Rehearse validated file copies in the operator's disposable container."""

import json
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

_HOST = "lab"
_MODULE = "ansible.builtin.copy"
_PHASES = ("check", "apply", "repeat")
_OUTCOMES = {
    "runner_on_ok": "ok",
    "runner_on_failed": "failed",
    "runner_on_skipped": "skipped",
    "runner_on_unreachable": "unreachable",
}
_COUNTERS = {
    "processed": "processed",
    "ok": "ok",
    "changed": "changed",
    "dark": "unreachable",
    "failures": "failed",
    "skipped": "skipped",
    "ignored": "ignored",
    "rescued": "rescued",
}


class _PhaseEvents:
    """Keep only fixed task identifiers and bounded counters from Runner."""

    def __init__(self, tasks, include_diff=False):
        self.tasks = tasks
        self.outcomes = {}
        self.errors = set()
        self.counters = None
        self.saw_stats = False
        self.diffs = {} if include_diff else None

    def observe(self, event):
        kind = event.get("event")
        data = event.get("event_data")
        if kind == "playbook_on_stats":
            self._record_stats(data)
        elif kind in _OUTCOMES:
            self._record_outcome(kind, data)
        elif kind == "playbook_on_no_hosts_matched":
            self.errors.add("missing_host")
        return False

    def _record_outcome(self, kind, data):
        if not isinstance(data, dict):
            self.errors.add("invalid_task_event")
            return
        task = data.get("task")
        if data.get("host") != _HOST or not isinstance(task, str) or task not in self.tasks:
            self.errors.add("unexpected_task_or_host")
            return
        if data.get("task_action") != _MODULE:
            self.errors.add("unexpected_task_action")
            return
        if task in self.outcomes:
            self.errors.add("duplicate_task_event")
            return
        self.outcomes[task] = _OUTCOMES[kind]
        if self.diffs is not None and kind == "runner_on_ok":
            changes = data.get("res", {}).get("diff", [])
            if isinstance(changes, list):
                self.diffs[task] = [
                    {
                        key: change[key][:4096]
                        for key in ("before", "after")
                        if isinstance(change.get(key), str)
                    }
                    for change in changes[:4]
                    if isinstance(change, dict)
                    and any(isinstance(change.get(key), str) for key in ("before", "after"))
                ]

    def _record_stats(self, data):
        if self.saw_stats:
            self.errors.add("duplicate_stats")
            return
        self.saw_stats = True
        if not isinstance(data, dict):
            self.errors.add("invalid_stats")
            return
        counters = {}
        for field, name in _COUNTERS.items():
            hosts = data.get(field)
            if not isinstance(hosts, dict) or set(hosts) - {_HOST}:
                self.errors.add("invalid_stats")
                return
            count = hosts.get(_HOST, 0)
            if type(count) is not int or not 0 <= count <= len(self.tasks):
                self.errors.add("invalid_stats")
                return
            counters[name] = count
        self.counters = counters

    def result(self, phase, runner_status, rc):
        errors = self.errors.copy()
        if not self.saw_stats:
            errors.add("missing_stats")
        if len(self.outcomes) != len(self.tasks):
            errors.add("missing_task_outcome")
        if any(outcome != "ok" for outcome in self.outcomes.values()):
            errors.add("unsuccessful_task")
        expected = len(self.tasks)
        expected_changed = 0 if phase == "repeat" else expected
        counters = self.counters
        if counters is not None:
            if counters["processed"] != 1:
                errors.add("missing_host")
            if counters["ok"] != expected:
                errors.add("unexpected_ok_count")
            if counters["changed"] != expected_changed:
                errors.add("unexpected_change_count")
            if any(
                counters[name]
                for name in ("failed", "unreachable", "skipped", "ignored", "rescued")
            ):
                errors.add("unsuccessful_host")
        if runner_status in ("timeout", "canceled"):
            status = runner_status
            errors.add(f"runner_{status}")
        elif runner_status != "successful" or type(rc) is not int or rc != 0:
            status = "failed"
            errors.add("runner_failed")
        else:
            status = "failed" if errors else "passed"

        # Runner censors the event body for no_log tasks. With one successful
        # event per task, a total of all or zero changes identifies each result.
        changed = bool(expected_changed) if status == "passed" else None
        result = {
            "phase": phase,
            "status": status,
            "rc": rc if type(rc) is int else None,
            "hosts": {_HOST: counters} if counters and counters["processed"] else {},
            "tasks": [
                {
                    "task": task,
                    "host": _HOST,
                    "module": _MODULE,
                    "status": self.outcomes.get(task, "unknown"),
                    "changed": changed,
                }
                for task in self.tasks
            ],
            "errors": sorted(errors),
        }
        if self.diffs is not None:
            result["diff"] = self.diffs
        return result


def _run_phase(work, tasks, phase):
    import ansible_runner

    project = work / "project"
    project.mkdir(mode=0o700, parents=True)
    home = work / "home"
    home.mkdir(mode=0o700)
    config = work / "ansible.cfg"
    config.write_text("", encoding="utf-8")
    inventory = work / "hosts.json"
    inventory.write_text(
        json.dumps(
            {
                "all": {
                    "hosts": {
                        _HOST: {
                            "ansible_connection": "local",
                            "ansible_python_interpreter": sys.executable,
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (project / "lab.json").write_text(
        json.dumps(
            [
                {
                    "name": "File lab",
                    "hosts": _HOST,
                    "gather_facts": False,
                    "tasks": tasks,
                }
            ]
        ),
        encoding="utf-8",
    )

    events = _PhaseEvents(tuple(task["name"] for task in tasks), include_diff=tasks[0]["diff"])
    try:
        runner = ansible_runner.run(
            private_data_dir=str(work),
            playbook="lab.json",
            inventory=str(inventory),
            cmdline="--check --diff" if phase == "check" else "",
            timeout=30,
            quiet=True,
            settings={"suppress_output_file": True, "pexpect_timeout": 1},
            envvars={
                "HOME": str(home),
                "ANSIBLE_CONFIG": str(config),
                "ANSIBLE_LOCAL_TEMP": str(work / "local"),
                "ANSIBLE_REMOTE_TEMP": str(work / "remote"),
                "ANSIBLE_DISPLAY_ARGS_TO_STDOUT": "False",
            },
            event_handler=events.observe,
            cancel_callback=lambda: False,
        )
    except Exception:
        # Runner exceptions can embed Ansible output and controller paths.
        return events.result(phase, "failed", None)
    return events.result(phase, runner.status, runner.rc)


def _verify_target(target, files, tasks, expect_absent):
    errors = []
    actual = {entry.name for entry in target.iterdir()}
    if expect_absent:
        if actual:
            errors.append({"code": "target_not_empty"})
    else:
        if actual - {entry["dest"] for entry in files}:
            errors.append({"code": "unexpected_target_entries"})
        for entry, task in zip(files, tasks, strict=True):
            path = target / entry["dest"]
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    errors.append({"task": task["name"], "code": "not_regular_file"})
                    continue
                expected = entry["content"].encode("utf-8")
                with path.open("rb") as installed:
                    same_bytes = installed.read(len(expected) + 1) == expected
                if not same_bytes:
                    errors.append({"task": task["name"], "code": "wrong_bytes"})
                if stat.S_IMODE(info.st_mode) != int(entry["mode"], 8):
                    errors.append({"task": task["name"], "code": "wrong_mode"})
            except FileNotFoundError:
                errors.append({"task": task["name"], "code": "missing_file"})
            except OSError:
                errors.append({"task": task["name"], "code": "verification_io"})
    return {
        "expected": "absent" if expect_absent else "exact",
        "status": "failed" if errors else "passed",
        "errors": errors,
    }


def run_lab(
    files: list[dict[str, str]], phases=_PHASES, *, include_diff=False, native_content=False
) -> dict:
    """Run file copies after the caller validates and bounds every input."""
    result = {"run_id": uuid4().hex, "status": "failed", "phases": []}
    try:
        with TemporaryDirectory(prefix="ansible-harness-") as directory:
            work = Path(directory)
            target = work / "target"
            target.mkdir(mode=0o700)
            sources = work / "sources"
            if not native_content:
                sources.mkdir(mode=0o700)
            tasks = []
            for index, entry in enumerate(files, start=1):
                name = f"copy-{index}"
                if native_content:
                    content = {"content": entry["content"]}
                else:
                    source = sources / name
                    source.touch(mode=0o600)
                    source.write_bytes(entry["content"].encode("utf-8"))
                    content = {"src": str(source), "decrypt": False}
                tasks.append(
                    {
                        "name": name,
                        "no_log": not include_diff,
                        "diff": include_diff,
                        _MODULE: {
                            **content,
                            "dest": str(target / entry["dest"]),
                            "mode": entry["mode"],
                        },
                    }
                )

            for phase in phases:
                phase_result = _run_phase(work / phase, tasks, phase)
                result["phases"].append(phase_result)
                verification = _verify_target(target, files, tasks, expect_absent=phase == "check")
                phase_result["postcondition"] = verification
                if verification["status"] != "passed" and phase_result["status"] == "passed":
                    phase_result["status"] = "failed"
                if phase_result["status"] != "passed":
                    return result
    except OSError:
        result["errors"] = ["lab_io"]
        return result
    result["status"] = "passed"
    return result
