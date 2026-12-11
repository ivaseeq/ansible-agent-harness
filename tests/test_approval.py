import concurrent.futures
import json
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from ansible_agent_harness import approval


class ApprovalTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.key = self.root / "approver"
        self.keygen(self.key)
        self.targets = self.root / "targets.json"
        self.targets.write_text('{"group":"lab","hosts":["target-1"]}')
        self.image = "sha256:" + "a" * 64
        self.config = self.root / "policy.json"
        self.settings = dict(
            state_dir=str(self.state),
            target_snapshot=str(self.targets),
            public_key=str(self.key) + ".pub",
            principal="operator",
            image=self.image,
            ttl_seconds=120,
        )
        self.save_settings()
        self.playbook = self.root / "playbook.json"
        self.playbook.write_text('[{"hosts":"lab","tasks":[]}]')
        self.decision = self.root / "decision.json"
        self.signature = self.root / "decision.json.sig"
        self.report = {
            "ok": True,
            "environment_id": self.image,
            "run_id": "trusted-run",
            "revision": "b" * 64,
        }

    def save_settings(self):
        self.config.write_text(json.dumps(self.settings))

    @staticmethod
    def keygen(path):
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stage(self):
        with patch.object(approval, "trusted_retest", return_value=self.report) as runner:
            request = approval.stage(approval.Policy.load(self.config), self.playbook)
            runner.assert_called_once_with(json.loads(self.playbook.read_bytes()), self.image)
        return request["request_id"]

    def sign(self, key=None, namespace=approval.NAMESPACE):
        self.signature.unlink(missing_ok=True)
        subprocess.run(
            [
                "/usr/bin/ssh-keygen",
                "-Y",
                "sign",
                "-f",
                str(key or self.key),
                "-n",
                namespace,
                str(self.decision),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )

    def prepare(self, choice="approve"):
        request_id = self.stage()
        self.decision.write_bytes(
            approval.review(approval.Policy.load(self.config), request_id, choice)
        )
        self.sign()
        return request_id

    def register(self, request_id):
        return approval.register(
            self.config, request_id, self.playbook, self.decision, self.signature
        )

    def test_exact_record_and_replay(self):
        for choice in ("approve", "reject"):
            with self.subTest(choice=choice):
                request_id = self.prepare(choice)
                first = self.register(request_id)
                self.assertEqual(choice, first["registered_decision"])
                self.assertEqual(first["delivery"], "new")
                replay = self.register(request_id)
                self.assertEqual(replay, dict(first, delivery="existing"))
                with closing(sqlite3.connect(self.state / approval.LEDGER)) as db:
                    row = db.execute(
                        "SELECT decision, signature FROM requests WHERE id=?", (request_id,)
                    ).fetchone()
                self.assertEqual(row, (self.decision.read_bytes(), self.signature.read_bytes()))

    def test_concurrent_replay(self):
        request_id = self.prepare()
        with closing(sqlite3.connect(self.state / approval.LEDGER)) as db:
            db.execute("CREATE TABLE writes (request_id TEXT)")
            db.execute("""CREATE TRIGGER count_writes AFTER UPDATE OF decision ON requests
                          BEGIN INSERT INTO writes VALUES (NEW.id); END""")
        both_ready = threading.Barrier(2)

        def consume():
            both_ready.wait(timeout=10)
            return self.register(request_id)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(consume) for _ in range(2)]
            first, replay = sorted(
                (job.result() for job in jobs), key=lambda r: r["delivery"] != "new"
            )
        self.assertEqual(first["delivery"], "new")
        self.assertEqual(replay, dict(first, delivery="existing"))
        with closing(sqlite3.connect(self.state / approval.LEDGER)) as db:
            self.assertEqual(
                db.execute("SELECT request_id FROM writes").fetchall(), [(request_id,)]
            )

    def test_escaped_content_at_lab_limit_can_be_signed_and_registered(self):
        tasks = [
            {
                "ansible.builtin.copy": {
                    "dest": f"file-{index}",
                    "mode": "0600",
                    "content": "\0" * 65536,
                }
            }
            for index in range(4)
        ]
        raw = json.dumps([{"hosts": "lab", "tasks": tasks}]).encode()
        self.assertGreater(len(raw), 1024 * 1024)
        self.playbook.write_bytes(raw)
        self.assertEqual(self.register(self.prepare())["delivery"], "new")

    def test_replay_after_expiry_returns_original_time(self):
        with patch.object(approval.time, "time", return_value=100):
            request_id = self.prepare()
            first = self.register(request_id)
        with patch.object(approval.time, "time", return_value=500):
            replay = self.register(request_id)
        self.assertEqual(100, replay["registered_at"])
        self.assertEqual(replay, dict(first, delivery="existing"))

    def test_replay_with_different_material_is_rejected(self):
        request_id = self.prepare()
        self.register(request_id)
        old_package = self.playbook.read_bytes()
        self.playbook.write_bytes(old_package + b" ")
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)
        self.playbook.write_bytes(old_package)
        self.signature.write_bytes(self.signature.read_bytes() + b"\n")
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)
        self.decision.write_bytes(self.decision.read_bytes().replace(b'"approve"', b'"reject"'))
        self.sign()
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)

    def test_tampering_does_not_consume_request(self):
        request_id = self.prepare()
        original = self.decision.read_bytes()
        self.decision.write_bytes(original.replace(b"trusted-run", b"untrusted-run"))
        self.sign()
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)
        self.decision.write_bytes(original)
        self.sign()
        self.targets.write_text('{"group":"lab","hosts":["target-2"]}')
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)
        self.targets.write_text('{"group":"lab","hosts":["target-1"]}')
        self.settings["image"] = "sha256:" + "b" * 64
        self.save_settings()
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)
        self.settings["image"] = self.image
        self.save_settings()
        raw = self.playbook.read_bytes()
        self.playbook.write_bytes(raw + b"\n")
        with self.assertRaises(approval.ApprovalError):
            self.register(request_id)
        self.playbook.write_bytes(raw)
        self.assertEqual(self.register(request_id)["registered_decision"], "approve")

    def test_wrong_signer_namespace_and_missing_signature(self):
        request_id = self.prepare()
        stranger = self.root / "another"
        self.keygen(stranger)
        self.sign(stranger)
        with self.assertRaisesRegex(approval.ApprovalError, "signature"):
            self.register(request_id)
        self.sign(namespace="another-protocol")
        with self.assertRaisesRegex(approval.ApprovalError, "signature"):
            self.register(request_id)
        self.signature.unlink()
        with self.assertRaises(FileNotFoundError):
            self.register(request_id)

    def test_expiry_and_backdated_clock(self):
        with patch.object(approval.time, "time", return_value=100):
            request_id = self.prepare()
        for now in (99, 220):
            with self.subTest(now=now), patch.object(approval.time, "time", return_value=now):
                with self.assertRaisesRegex(approval.ApprovalError, "validity period"):
                    self.register(request_id)

    def test_must_retest_same_pinned_environment(self):
        for result in ({"ok": False}, dict(self.report, environment_id="wrong"), {}):
            with (
                self.subTest(report=result),
                patch.object(approval, "trusted_retest", return_value=result),
            ):
                with self.assertRaises(approval.ApprovalError):
                    approval.stage(approval.Policy.load(self.config), self.playbook)
        self.assertFalse((self.state / approval.LEDGER).exists())

    def test_rejects_link_and_duplicate_json_keys_before_retest(self):
        link = self.root / "linked-package"
        link.symlink_to(self.playbook)
        with patch.object(approval, "trusted_retest") as runner:
            with self.assertRaises(OSError):
                approval.stage(approval.Policy.load(self.config), link)
            self.playbook.write_text('[{"hosts":"lab","hosts":"other"}]')
            with self.assertRaises(approval.ApprovalError):
                approval.stage(approval.Policy.load(self.config), self.playbook)
            runner.assert_not_called()

    def test_substituted_request(self):
        first = self.prepare()
        second = self.stage()
        with self.assertRaises(approval.ApprovalError):
            self.register(second)
        self.assertEqual(self.register(first)["request_id"], first)


if __name__ == "__main__":
    unittest.main()
