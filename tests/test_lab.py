import json
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ansible_agent_harness.lab import _PhaseEvents, run_lab


def task_event(kind="runner_on_ok", name="copy-1", host="lab", *, module="ansible.builtin.copy"):
    return {
        "event": kind,
        "event_data": {
            "task": name,
            "host": host,
            "task_action": module,
            "res": {"censored": "secret from Runner"},
        },
        "stdout": "secret from Runner",
    }


def stats_event(processed=1, ok=1, changed=1, **overrides):
    counts = dict(
        processed=processed,
        ok=ok,
        changed=changed,
        dark=0,
        failures=0,
        skipped=0,
        ignored=0,
        rescued=0,
    )
    counts.update(overrides)
    return {
        "event": "playbook_on_stats",
        "event_data": {field: {"lab": count} if count else {} for field, count in counts.items()},
    }


class EventTests(unittest.TestCase):
    def result(self, events, phase="check", status="successful", rc=0, *, tasks=("copy-1",)):
        collector = _PhaseEvents(tasks)
        for event in events:
            self.assertFalse(collector.observe(event))
        result = collector.result(phase, status, rc)
        self.assertNotIn("secret from Runner", json.dumps(result))
        return result

    def test_exact_task_and_recap_pass_with_no_log(self):
        for phase in ("check", "apply", "repeat"):
            with self.subTest(phase=phase):
                changed = phase != "repeat"
                result = self.result([task_event(), stats_event(changed=int(changed))], phase=phase)
                self.assertEqual(result["status"], "passed")
                self.assertIs(result["tasks"][0]["changed"], changed)
                self.assertEqual(result["hosts"]["lab"]["changed"], int(changed))

    def test_empty_and_partial_runs_fail_with_zero_exit(self):
        empty = self.result([stats_event(processed=0, ok=0, changed=0)])
        self.assertEqual(empty["status"], "failed")
        self.assertEqual(empty["hosts"], {})
        self.assertIn("missing_host", empty["errors"])
        self.assertEqual(empty["tasks"][0]["status"], "unknown")

        partial = self.result([stats_event()])
        self.assertEqual(partial["status"], "failed")
        self.assertIn("missing_task_outcome", partial["errors"])

    def test_failed_skipped_and_unreachable_are_distinct(self):
        for kind, field in (
            ("failed", "failures"),
            ("skipped", "skipped"),
            ("unreachable", "dark"),
        ):
            with self.subTest(kind=kind):
                result = self.result(
                    [
                        task_event(kind=f"runner_on_{kind}"),
                        stats_event(ok=0, changed=0, **{field: 1}),
                    ]
                )
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["tasks"][0]["status"], kind)
                self.assertEqual(result["hosts"]["lab"][kind], 1)

    def test_unexpected_and_duplicate_events_block_success(self):
        cases = [
            ([task_event(name="secret task")], "unexpected_task_or_host"),
            ([task_event(host="secret host")], "unexpected_task_or_host"),
            ([task_event(), task_event()], "duplicate_task_event"),
            ([task_event()], "missing_stats"),
            ([task_event(), stats_event(), stats_event()], "duplicate_stats"),
        ]
        for events, error in cases:
            with self.subTest(error=error):
                if error not in {"missing_stats", "duplicate_stats"}:
                    events.append(stats_event())
                result = self.result(events)
                self.assertEqual(result["status"], "failed")
                self.assertIn(error, result["errors"])
                self.assertNotIn("secret", json.dumps(result))

    def test_incomplete_or_foreign_stats_block_success(self):
        for processed in ({"lab": True}, {"other": 1}, {"lab": 1, "other": 0}):
            with self.subTest(processed=processed):
                recap = stats_event()
                recap["event_data"]["processed"] = processed
                result = self.result([task_event(), recap])
                self.assertEqual(result["status"], "failed")
                self.assertIn("invalid_stats", result["errors"])

    def test_change_drift_and_nonzero_rc_block_success(self):
        for phase, changed in (("check", 0), ("apply", 0), ("repeat", 1)):
            with self.subTest(phase=phase):
                result = self.result([task_event(), stats_event(changed=changed)], phase=phase)
                self.assertEqual(result["status"], "failed")
                self.assertIn("unexpected_change_count", result["errors"])
        result = self.result([task_event(), stats_event()], rc=2)
        self.assertEqual(result["status"], "failed")
        self.assertIn("runner_failed", result["errors"])

    def test_censored_tasks_require_all_changes_before_repeat_and_zero_on_repeat(self):
        for modules, partial_count in ((("copy",), 0), (("stat",), 0), (("copy", "stat"), 1)):
            tasks = [
                {"name": f"{module}-{index}", "module": f"ansible.builtin.{module}"}
                for index, module in enumerate(modules, 1)
            ]
            events = [task_event(name=task["name"], module=task["module"]) for task in tasks]
            for phase, changed, passed in (
                ("check", partial_count, False),
                ("apply", partial_count, False),
                ("repeat", 0, True),
                ("repeat", 1, False),
            ):
                with self.subTest(modules=modules, phase=phase, changed=changed):
                    result = self.result(
                        [*events, stats_event(ok=len(tasks), changed=changed)],
                        phase=phase,
                        tasks=tasks,
                    )
                    self.assertEqual(result["status"], "passed" if passed else "failed")
                    errors = [] if passed else ["unexpected_change_count"]
                    self.assertEqual(result["errors"], errors)
                    self.assertEqual(result["rc"], 0)
                    self.assertEqual(result["hosts"]["lab"]["changed"], changed)
                    self.assertEqual(len(result["tasks"]), len(tasks))
                    for task in result["tasks"]:
                        self.assertEqual(task["status"], "ok")
                        self.assertIs(task["changed"], False if passed else None)

    def test_timeout_and_cancellation_preserve_partial_outcomes(self):
        for status in ("timeout", "canceled"):
            with self.subTest(status=status):
                result = self.result([task_event()], status=status, rc=254)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["rc"], 254)
                self.assertEqual(result["tasks"][0]["status"], "ok")
                self.assertIsNone(result["tasks"][0]["changed"])


class LabTests(unittest.TestCase):
    files = [
        {
            "dest": "literal",
            "content": 'abc\x00 {{ lookup("env", "HOME") }}\r\n$7\\ Á',
            "mode": "0640",
        },
        {"dest": "vault", "content": "$ANSIBLE_VAULT;1.1;AES256\ninvalid-as-vault", "mode": "0600"},
    ]

    def checked_run(self, corrupt_in=None):
        calls = []

        def fake_runner(**kwargs):
            work = Path(kwargs["private_data_dir"])
            calls.append(work)
            playbook = work / "project" / kwargs["playbook"]
            (play,) = json.loads(playbook.read_text())
            self.assertEqual(play["hosts"], "lab")
            self.assertFalse(play["gather_facts"])
            self.assertEqual(kwargs["cmdline"], "--check --diff" if work.name == "check" else "")
            self.assertTrue(kwargs["quiet"])
            self.assertGreater(kwargs["timeout"], 0)
            inventory = json.loads(Path(kwargs["inventory"]).read_text())
            self.assertEqual(inventory["all"]["hosts"]["lab"]["ansible_connection"], "local")
            self.assertEqual(len(inventory["all"]["hosts"]), 1)
            for entry, task in zip(self.files, play["tasks"], strict=True):
                self.assertNotIn(entry["content"], json.dumps(task))
                self.assertTrue(task["no_log"])
                self.assertFalse(task["diff"])
                args = task["ansible.builtin.copy"]
                self.assertIs(args["decrypt"], False)
                source, dest = Path(args["src"]), Path(args["dest"])
                self.assertNotEqual(source.parent, dest.parent)
                self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o600)
                self.assertEqual(source.read_bytes(), entry["content"].encode("utf-8"))
                if work.name == corrupt_in:
                    dest.write_bytes(b"corrupted")
                    dest.chmod(0o644)
                elif work.name == "apply":
                    dest.write_bytes(source.read_bytes())
                    dest.chmod(int(args["mode"], 8))
                kwargs["event_handler"](task_event(name=task["name"]))
            count = len(play["tasks"])
            changed = 0 if work.name == "repeat" else count
            kwargs["event_handler"](stats_event(ok=count, changed=changed))
            return SimpleNamespace(status="successful", rc=0)

        fake_ansible_runner = SimpleNamespace(run=fake_runner)
        with patch.dict(sys.modules, {"ansible_runner": fake_ansible_runner}):
            result = run_lab(self.files)
        self.assertEqual(len(set(calls)), len(calls))
        self.assertTrue(all(not path.parent.exists() for path in calls))
        self.assertNotIn("secret from Runner", json.dumps(result))
        for entry in self.files:
            self.assertNotIn(entry["dest"], json.dumps(result))
        return result, [path.name for path in calls]

    def test_run_uses_separate_phases_and_verifies_bytes_modes(self):
        result, calls = self.checked_run()
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["run_id"])
        self.assertEqual(calls, ["check", "apply", "repeat"])
        self.assertEqual(
            [phase["hosts"]["lab"]["changed"] for phase in result["phases"]], [2, 2, 0]
        )
        self.assertEqual(
            [phase["postcondition"]["expected"] for phase in result["phases"]],
            ["absent", "exact", "exact"],
        )
        self.assertTrue(
            all(phase["postcondition"]["status"] == "passed" for phase in result["phases"])
        )

    def test_check_side_effect_stops_apply(self):
        result, calls = self.checked_run(corrupt_in="check")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(calls, ["check"])
        self.assertEqual(
            result["phases"][0]["postcondition"]["errors"], [{"code": "target_not_empty"}]
        )

    def test_byte_and_mode_mismatches_fail_each_writing_phase(self):
        for corrupt_in, expected_calls in (
            ("apply", ["check", "apply"]),
            ("repeat", ["check", "apply", "repeat"]),
        ):
            with self.subTest(phase=corrupt_in):
                result, calls = self.checked_run(corrupt_in=corrupt_in)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(calls, expected_calls)
                verification = result["phases"][-1]["postcondition"]
                self.assertEqual(verification["status"], "failed")
                self.assertEqual(
                    {error["code"] for error in verification["errors"]},
                    {"wrong_bytes", "wrong_mode"},
                )

    def test_runner_exception_is_redacted_and_stops_following_phases(self):
        def fail(**_kwargs):
            raise RuntimeError("secret from Runner")

        with patch.dict(sys.modules, {"ansible_runner": SimpleNamespace(run=fail)}):
            result = run_lab(self.files)
        self.assertEqual(result["status"], "failed")
        (check,) = result["phases"]
        self.assertEqual(check["phase"], "check")
        self.assertIn("runner_failed", check["errors"])
        self.assertNotIn("secret from Runner", json.dumps(result))
