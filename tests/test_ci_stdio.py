import hashlib
import json
import os
import subprocess
import sysconfig
import tempfile
import unittest
from pathlib import Path

IMAGE = os.environ.get("HARNESS_TEST_IMAGE")
NAMESPACE = "ansible-harness-approval-v1"
MARKER = "PRIVATE_CI_CONTENT_MARKER"


@unittest.skipUnless(IMAGE, "Set HARNESS_TEST_IMAGE to a pinned local image ID")
class ApprovalStdioTests(unittest.TestCase):
    def setUp(self):
        self.assertRegex(IMAGE, r"\Asha256:[0-9a-f]{64}\Z")
        self.cli = Path(sysconfig.get_path("scripts")) / "ansible-harness-approval"
        self.assertTrue(
            self.cli.is_file(), "Install ansible-harness-approval in the test environment"
        )
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state = self.root / "state"
        state.mkdir(mode=0o700)
        self.key = self.root / "reviewer"
        self.keygen(self.key)

        self.targets = self.root / "targets.json"
        self.target_snapshot = {"group": "fixture", "hosts": ["fixture-1", "fixture-2"]}
        self.targets.write_text(json.dumps(self.target_snapshot), encoding="utf-8")
        self.config = self.root / "ci.json"
        self.config.write_text(
            json.dumps(
                {
                    "state_dir": str(state),
                    "target_snapshot": str(self.targets),
                    "public_key": str(self.key.with_suffix(".pub")),
                    "image": IMAGE,
                    "principal": "fixture-reviewer",
                    "ttl_seconds": 1800,
                }
            ),
            encoding="utf-8",
        )
        self.playbook = self.root / "playbook.json"
        self.package = [
            {
                "hosts": "lab",
                "tasks": [
                    {
                        "ansible.builtin.copy": {
                            "dest": "fixture.txt",
                            "content": MARKER + "\n",
                            "mode": "0640",
                        }
                    }
                ],
            }
        ]
        self.playbook.write_text(json.dumps(self.package), encoding="utf-8")

    def keygen(self, path):
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
            check=True,
            capture_output=True,
            timeout=10,
        )

    def command(self, *args, expected=0, review=False):
        run = subprocess.run(
            [self.cli, "--config", self.config, *args], capture_output=True, timeout=250
        )
        self.assertNotIn(MARKER.encode(), run.stderr)
        if not review:
            self.assertNotIn(MARKER.encode(), run.stdout)
        self.assertEqual(run.returncode, expected, run.stderr.decode(errors="replace"))
        if expected != 0:
            self.assertFalse(run.stdout)
            self.assertTrue(run.stderr)
        return run.stdout

    def sign(self, key, statement):
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-Y", "sign", "-f", str(key), "-n", NAMESPACE, str(statement)],
            check=True,
            capture_output=True,
            timeout=10,
        )
        return statement.with_suffix(".json.sig")

    def test_retest_review_signed_registration_and_replay(self):
        staged = json.loads(self.command("stage", self.playbook))
        request_id = staged["request_id"]
        decision = self.command("review", request_id, "approve", review=True)
        review = json.loads(decision)
        self.assertEqual(review["decision"], "approve")
        request = review["request"]
        self.assertEqual(request["request_id"], request_id)
        self.assertEqual(request["environment_id"], IMAGE)
        self.assertEqual(request["playbook"], self.package)
        self.assertEqual(request["target_snapshot"], self.target_snapshot)
        self.assertEqual(
            request["target_snapshot_sha256"], hashlib.sha256(self.targets.read_bytes()).hexdigest()
        )
        package_bytes = self.playbook.read_bytes()
        self.assertEqual(request["package_sha256"], hashlib.sha256(package_bytes).hexdigest())
        self.assertRegex(request["revision"], r"\A[0-9a-f]{64}\Z")
        self.assertRegex(request["retest_run_id"], r"\A[0-9a-f]{32}\Z")
        self.assertEqual(request["expires_at"], staged["expires_at"])

        statement = self.root / "decision.json"
        statement.write_bytes(decision)
        stranger = self.root / "stranger"
        self.keygen(stranger)
        signature = self.sign(stranger, statement)
        register = ("register", request_id, self.playbook, statement, signature)
        self.command(*register, expected=1)

        signature.unlink()
        self.sign(self.key, statement)
        self.playbook.write_bytes(package_bytes + b"\n")
        self.command(*register, expected=1)
        self.playbook.write_bytes(package_bytes)

        registered = json.loads(self.command(*register))
        self.assertEqual(registered["request_id"], request_id)
        self.assertEqual(registered["registered_decision"], "approve")
        self.assertEqual(registered["delivery"], "new")
        self.assertGreaterEqual(registered["registered_at"], request["issued_at"])
        self.assertLess(registered["registered_at"], request["expires_at"])
        self.assertEqual(
            json.loads(self.command(*register)), {**registered, "delivery": "existing"}
        )
        self.command("review", request_id, "approve", expected=1)

    def test_stage_refuses_invalid_playbook_from_real_retest(self):
        self.package[0]["hosts"] = "invalid-fixture"
        self.playbook.write_text(json.dumps(self.package), encoding="utf-8")
        self.command("stage", self.playbook, expected=1)

    def test_stage_preserves_raw_yaml_for_the_native_retest(self):
        source = (
            "- hosts: lab\n"
            "  gather_facts: false\n"
            "  tasks:\n"
            "    - ansible.builtin.copy:\n"
            "        dest: demo.txt\n"
            "        content: example\n"
            '        mode: "0640"\n'
        )
        self.playbook.write_text(source, encoding="utf-8")
        started = json.loads(self.command("stage", self.playbook))
        review = json.loads(self.command("review", started["request_id"], "approve", review=True))
        self.assertEqual(
            review["request"]["package_sha256"], hashlib.sha256(source.encode()).hexdigest()
        )
        self.playbook.write_text(source.replace("  gather_facts: false\n", ""), encoding="utf-8")
        self.command("stage", self.playbook, expected=1)
