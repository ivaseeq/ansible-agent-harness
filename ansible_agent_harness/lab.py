"""Rehearse validated tasks in the operator's disposable container."""

import json
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .execution import operation_fields

_HOST = "lab"
_COPY = "ansible.builtin.copy"
_COMMAND = "ansible.builtin.command"
_FILE = "ansible.builtin.file"
_STAT = "ansible.builtin.stat"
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
_MODULE_MAP = {"copy": _COPY, "command": _COMMAND, "file": _FILE, "stat": _STAT}


class _PhaseEvents:
    """Keep only fixed task identifiers and bounded counters from Runner."""

    def __init__(self, tasks, include_diff=False, task_modules=None):
        # Support both new-style (list of {name, module}) and old-style (tuple of names).
        if tasks and isinstance(next(iter(tasks)), str):
            self.tasks = [{"name": t, "module": _COPY} for t in tasks]
        else:
            self.tasks = [
                {"name": t["name"], "module": task_modules[t["name"]]}
                if task_modules
                else {"name": t["name"], "module": t.get("module", _COPY)}
                for t in tasks
            ]
        self.task_names = {t["name"] for t in self.tasks}
        self.task_modules = {t["name"]: t["module"] for t in self.tasks}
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
        if data.get("host") != _HOST or not isinstance(task, str) or task not in self.task_names:
            self.errors.add("unexpected_task_or_host")
            return
        expected_module = self.task_modules.get(task)
        actual_module = data.get("task_action")
        if actual_module is None or (
            expected_module is not None and actual_module != expected_module
        ):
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

        # For idempotency (repeat phase): no tasks should change.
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

        # no_log tasks hide changed in the event body. With one successful
        # event per task, a total of all or zero changes identifies each result.
        changed = bool(expected_changed) if status == "passed" else None
        result = {
            "phase": phase,
            "status": status,
            "rc": rc if type(rc) is int else None,
            "hosts": {_HOST: counters} if counters and counters["processed"] else {},
            "tasks": [
                {
                    "task": task["name"],
                    "host": _HOST,
                    "module": task["module"],
                    "status": self.outcomes.get(task["name"], "unknown"),
                    "changed": changed,
                }
                for task in self.tasks
            ],
            "errors": sorted(errors),
        }
        if self.diffs is not None:
            result["diff"] = self.diffs
        return result


def _build_ansible_tasks(specs, target, native_content, include_diff=False):
    """Convert validated task specs into Ansible task dicts.

    include_diff: if True, set diff=True and no_log=False so Ansible emits
    file diffs for Runner to capture. Used for preview (check) phase.
    """
    tasks = []
    for index, spec in enumerate(specs, start=1):
        task_type = spec["type"]
        name = f"{task_type}-{index}"
        ansible_module = _MODULE_MAP[task_type]
        module_args = {}

        if task_type == "copy":
            if native_content:
                module_args = {
                    "content": spec["content"],
                    "dest": str(target / spec["dest"]),
                    "mode": spec["mode"],
                }
            else:
                # Use a source file to test extraction from Runner inputs.
                source = target.parent / "sources" / name
                source.parent.mkdir(mode=0o700, exist_ok=True)
                source.touch(mode=0o600)
                source.write_bytes(spec["content"].encode("utf-8"))
                module_args = {
                    "src": str(source),
                    "dest": str(target / spec["dest"]),
                    "mode": spec["mode"],
                    "decrypt": False,
                }
        elif task_type == "command":
            module_args = {"argv": spec["argv"], "expand_argument_vars": False}
            if spec.get("chdir"):
                module_args["chdir"] = spec["chdir"]
            for key in ("creates", "removes"):
                if spec.get(key):
                    module_args[key] = str(target / spec[key])
        elif task_type == "file":
            module_args = {"path": str(target / spec["path"]), "state": spec.get("state", "file")}
            if spec.get("mode"):
                module_args["mode"] = spec["mode"]
        elif task_type == "stat":
            module_args = {"path": str(target / spec["path"])}

        tasks.append(
            {
                "name": name,
                "no_log": not include_diff,
                "diff": include_diff,
                ansible_module: module_args,
            }
        )
    return tasks


def _task_modules(specs):
    """Return {task_name: module_fqcn} for PhaseEvents."""
    result = {}
    for index, spec in enumerate(specs, start=1):
        result[f"{spec['type']}-{index}"] = _MODULE_MAP[spec["type"]]
    return result


def _verify_postcondition(target, specs, tasks, expect_absent):
    """Verify the target filesystem after a phase."""
    errors = []
    if expect_absent:
        actual = {entry.name for entry in target.iterdir()}
        if actual:
            errors.append({"code": "target_not_empty"})
        return errors
    for spec, task in zip(specs, tasks, strict=True):
        task_type = spec["type"]
        if task_type in ("copy", "file"):
            path = target / spec.get("dest", spec.get("path"))
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    errors.append({"task": task["name"], "code": "not_regular_file"})
                    continue
                mode = spec.get("mode")
                if mode and stat.S_IMODE(info.st_mode) != int(mode, 8):
                    errors.append({"task": task["name"], "code": "wrong_mode"})
                if task_type == "copy":
                    expected = spec["content"].encode("utf-8")
                    with path.open("rb") as f:
                        same = f.read(len(expected) + 1) == expected
                    if not same:
                        errors.append({"task": task["name"], "code": "wrong_bytes"})
            except FileNotFoundError:
                if spec.get("state") != "absent":
                    errors.append({"task": task["name"], "code": "missing_file"})
            except OSError:
                errors.append({"task": task["name"], "code": "verification_io"})
        elif task_type == "stat":
            # stat is read-only: target should be unchanged
            pass
        # command: no file verification needed
    return errors


def _run_phase(
    work,
    tasks,
    phase,
    include_diff=False,
    task_modules=None,
    *,
    cancelled=lambda: False,
    progress=None,
):
    import ansible_runner

    project = work / "project"
    project.mkdir(mode=0o700, parents=True)
    home = work / "home"
    home.mkdir(mode=0o700)
    config_path = work / "ansible.cfg"
    config_path.write_text("", encoding="utf-8")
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

    events = _PhaseEvents(tasks, include_diff=include_diff, task_modules=task_modules)

    def observe(event):
        events.observe(event)
        if progress and event.get("event") not in {"verbose", "playbook_on_start"}:
            update = events.result(phase, "running", None)
            update.update(status="running", errors=[])
            progress(update)
        return False

    if cancelled():
        return events.result(phase, "canceled", None)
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
                "ANSIBLE_CONFIG": str(config_path),
                "ANSIBLE_LOCAL_TEMP": str(work / "local"),
                "ANSIBLE_REMOTE_TEMP": str(work / "remote"),
                "ANSIBLE_DISPLAY_ARGS_TO_STDOUT": "False",
            },
            event_handler=observe,
            cancel_callback=cancelled,
        )
    except Exception:
        return events.result(phase, "failed", None)
    return events.result(phase, runner.status, runner.rc)


def run_lab(
    specs: list[dict],
    phases=_PHASES,
    *,
    include_diff=False,
    native_content=False,
    cancelled=lambda: False,
    progress=None,
) -> dict:
    """Run validated tasks after the caller bounds every input."""
    # Auto-add type for old-style copy specs without explicit type.
    specs = [{"type": "copy", **s} if "type" not in s else s for s in specs]
    operation = "test" if len(phases) > 1 else "preview" if phases[0] == "check" else "apply"
    modes = ["check" if phase == "check" else "apply" for phase in phases]
    result = {
        "run_id": uuid4().hex,
        "status": "failed",
        "phases": [],
        **operation_fields(operation, modes),
    }
    try:
        with TemporaryDirectory(prefix="ansible-harness-") as directory:
            work = Path(directory)
            target = work / "target"
            target.mkdir(mode=0o700)

            tasks = _build_ansible_tasks(specs, target, native_content, include_diff)
            task_modules = _task_modules(specs)

            for phase in phases:

                def observe(update):
                    phase_update = {
                        **update,
                        **operation_fields(
                            operation,
                            [
                                "check" if phase == "check" else "apply",
                            ],
                        ),
                    }
                    progress(
                        {**result, "status": "running", "phases": [*result["phases"], phase_update]}
                    )

                phase_result = _run_phase(
                    work / phase,
                    tasks,
                    phase,
                    include_diff,
                    task_modules,
                    cancelled=cancelled,
                    progress=observe if progress else None,
                )
                phase_result.update(
                    operation_fields(operation, ["check" if phase == "check" else "apply"])
                )
                result["phases"].append(phase_result)
                expect_absent = phase == "check"
                verification_errors = _verify_postcondition(target, specs, tasks, expect_absent)
                postcondition = {
                    "expected": "absent" if phase == "check" else "exact",
                    "status": "failed" if verification_errors else "passed",
                    "errors": verification_errors,
                }
                phase_result["postcondition"] = postcondition
                if postcondition["status"] != "passed" and phase_result["status"] == "passed":
                    phase_result["status"] = "failed"
                if phase_result["status"] != "passed":
                    result["status"] = {
                        "timeout": "timed_out",
                        "canceled": "canceled",
                    }.get(phase_result["status"], "failed")
                    return result
    except OSError:
        result["errors"] = ["lab_io"]
        return result
    result["status"] = "passed"
    return result
