import asyncio
import json
import os
import shlex
import subprocess
import sysconfig
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

ROOT = Path(__file__).resolve().parents[1]


def command(*args, timeout=30):
    return subprocess.run(
        args, capture_output=True, check=True, text=True, timeout=timeout
    ).stdout.strip()


@unittest.skipUnless(
    os.environ.get("HARNESS_TEST_PROFILES"), "Requires a local Linux Docker engine"
)
class OperatorSSHTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.name = "ah-ssh-" + uuid4().hex[:12]
        image = command("docker", "build", "-q", str(ROOT / "tests/ssh"), timeout=300)
        self.network = command("docker", "network", "create", "--internal", self.name)
        self.addCleanup(command, "docker", "network", "rm", self.name)
        known = self.root / "known"
        hosts = {}
        self.containers = {}
        for name in ("one", "two"):
            path = self.root / name
            path.mkdir()
            command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path / "host"))
            for role in ("writer", "reader"):
                key = self.root / f"{name}-{role}"
                command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
                (path / (role + ".pub")).write_bytes(key.with_suffix(".pub").read_bytes())
            target = command(
                "docker",
                "run",
                "--detach",
                "--network",
                self.name,
                "--mount",
                f"type=bind,source={path},destination=/fixture,readonly",
                image,
            )
            self.addCleanup(command, "docker", "rm", "-f", target)
            self.containers[name] = target
            addr = command(
                "docker",
                "inspect",
                "-f",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                target,
            )
            with known.open("a") as stream:
                stream.write(f"{name} {(path / 'host.pub').read_text()}")
            hosts[name] = {
                "ansible_host": addr,
                "ansible_python_interpreter": "/usr/local/bin/python",
                "ansible_ssh_common_args": shlex.join(
                    [
                        "-o",
                        f"HostKeyAlias={name}",
                        "-o",
                        f"UserKnownHostsFile={known}",
                        "-o",
                        "StrictHostKeyChecking=yes",
                        "-o",
                        "IdentitiesOnly=yes",
                        "-o",
                        "ConnectTimeout=3",
                    ]
                ),
            }
        self.inventories = {}
        for role in ("writer", "reader"):
            inventory = self.root / f"{role}.json"
            inventory.write_text(
                json.dumps(
                    {
                        "managed": {
                            "hosts": {
                                name: {
                                    **data,
                                    "ansible_ssh_private_key_file": str(
                                        self.root / f"{name}-{role}"
                                    ),
                                }
                                for name, data in hosts.items()
                            },
                            "vars": {
                                "ansible_user": role,
                                "ansible_pipelining": True,
                            },
                        }
                    }
                )
            )
            self.inventories[role] = inventory
        self.content = "private-operator-marker $5 'literal' \\path\n"
        tasks = [
            {
                "ansible.builtin.copy": {
                    "dest": "/managed/value",
                    "content": self.content,
                    "mode": "0644",
                }
            }
        ]
        self.play = self.root / "site.yml"
        self.play.write_text(
            json.dumps([{"hosts": "managed", "gather_facts": False, "tasks": tasks}])
        )
        self.params = StdioServerParameters(
            command=str(Path(sysconfig.get_path("scripts")) / "ansible-harness-stdio"),
            args=[
                "--workspace",
                str(self.root),
                "--inventory",
                str(self.inventories["writer"]),
                "--check-inventory",
                str(self.inventories["reader"]),
            ],
        )

    async def test_native_ssh_preview_apply_partial_cancel_and_retry(self):
        async with stdio_client(self.params) as (r, w), ClientSession(r, w) as client:
            await client.initialize()

            async def run(**args):
                reply = await client.call_tool("run_playbook", {"entrypoint": "site.yml", **args})
                self.assertNotIn(self.content.strip(), reply.model_dump_json())
                return reply.structuredContent

            preview = await run(preview=True)
            self.assertEqual(preview["status"], "passed", preview)
            self.assertEqual(set(preview["hosts"]), {"one", "two"})
            self.assertEqual({item["host"] for item in preview["tasks"]}, {"one", "two"})
            none = await run(args=["--limit", "absent"])
            self.assertEqual(none["status"], "failed")
            listed = await run(args=["--list-hosts"])
            self.assertEqual(listed["status"], "passed")
            applied = await run()
            self.assertEqual(
                {h: v["changed"] for h, v in applied["hosts"].items()}, {"one": 1, "two": 1}
            )
            again = await run()
            self.assertEqual([h["changed"] for h in again["hosts"].values()], [0, 0])
            saved = self.play.read_bytes()
            self.play.write_text(
                json.dumps(
                    [
                        {
                            "hosts": "managed",
                            "gather_facts": False,
                            "tasks": [
                                {
                                    "ansible.builtin.shell": "echo replace > /managed/value",
                                    "check_mode": False,
                                }
                            ],
                        }
                    ]
                )
            )
            forced = await run(preview=True)
            self.assertEqual(forced["status"], "failed")
            for c in self.containers.values():
                self.assertEqual(
                    command("docker", "exec", c, "cat", "/managed/value"), self.content.strip()
                )
            self.play.write_text(
                json.dumps(
                    [
                        {
                            "hosts": "managed",
                            "gather_facts": False,
                            "tasks": [{"ansible.builtin.command": {"argv": ["sleep", "30"]}}],
                        }
                    ]
                )
            )
            rid = client._request_id
            running = asyncio.create_task(
                client.call_tool("run_playbook", {"entrypoint": "site.yml"})
            )
            await asyncio.sleep(1)
            await client.send_notification(
                types.ClientNotification(
                    types.CancelledNotification(
                        params=types.CancelledNotificationParams(requestId=rid)
                    )
                )
            )
            with self.assertRaises(McpError):
                await running
            self.play.write_bytes(saved)
            deadline = time.monotonic() + 15
            while True:
                result = await run(args=["--limit", "one"])
                if result["status"] != "error" or time.monotonic() > deadline:
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(set(result["hosts"]), {"one"})
            command("docker", "stop", "-t", "1", self.containers["two"])
            partial = await run()
            self.assertEqual(partial["status"], "failed")
            self.assertEqual(partial["hosts"]["two"]["dark"], 1)
            self.assertEqual(partial["hosts"]["one"]["ok"], 1)

    def test_signed_project_claim_and_replay(self):
        approval = str(Path(sysconfig.get_path("scripts")) / "ansible-harness-approval")
        signer = self.root / "reviewer"
        command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signer))
        state = self.root / "state"
        state.mkdir(mode=0o700)
        snapshot = self.root / "targets.json"
        snapshot.write_text(json.dumps({"group": "managed", "hosts": ["one", "two"]}))
        image = command("docker", "build", "--target", "current-ssh", "-q", str(ROOT), timeout=360)
        cfg = self.root / "approval.json"
        cfg.write_text(
            json.dumps(
                {
                    "state_dir": str(state),
                    "target_snapshot": str(snapshot),
                    "public_key": str(signer.with_suffix(".pub")),
                    "principal": "reviewer",
                    "ttl_seconds": 300,
                    "operator": {
                        "image": image,
                        "network": self.network,
                        "known_hosts": str(self.root / "known"),
                        "inventory": str(self.inventories["writer"]),
                        "check_inventory": str(self.inventories["reader"]),
                    },
                }
            )
        )
        prefix = [approval, "--config", str(cfg)]
        request = self.root / "request.json"
        plays = json.loads(self.play.read_text())
        protected_paths = [
            str(signer),
            str(state),
            str(self.root / "one-writer"),
            "/var/run/docker.sock",
        ]
        plays[0]["pre_tasks"] = [
            {
                "name": "Check supervisor isolation",
                "ansible.builtin.assert": {
                    "that": [
                        "lookup('ansible.builtin.env', 'SSH_AUTH_SOCK') == ''",
                        *[
                            f"query('ansible.builtin.fileglob', {p!r}) | length == 0"
                            for p in protected_paths
                        ],
                    ]
                },
            }
        ]
        project = {
            "entrypoint": "site.yml",
            "files": {"site.yml": json.dumps(plays)},
            "args": ["--force-handlers"],
            "hosts": ["one"],
        }
        request.write_text(json.dumps(project))
        rid = json.loads(command(*prefix, "stage", str(request)))["request_id"]
        with self.assertRaises(subprocess.CalledProcessError):
            command(*prefix, "execute", rid)
        statement = self.root / "decision.json"
        statement.write_text(command(*prefix, "review", rid, "approve") + "\n")
        signed = json.loads(statement.read_text())["request"]
        self.assertEqual(signed["project"], project)
        self.assertEqual(signed["selected_endpoints"]["one"]["apply_user"], "writer")
        self.assertEqual(signed["selected_endpoints"]["one"]["preview_user"], "reader")
        command(
            "ssh-keygen",
            "-Y",
            "sign",
            "-f",
            str(signer),
            "-n",
            "ansible-harness-approval-v1",
            str(statement),
        )
        register = [*prefix, "register", rid, str(request), str(statement), str(statement) + ".sig"]
        request.write_text(json.dumps({**project, "hosts": ["two"]}))
        with self.assertRaises(subprocess.CalledProcessError):
            command(*register)
        request.write_text(json.dumps(project))
        command(*register)
        original = cfg.read_bytes()
        changed = json.loads(original)
        changed["operator"]["image"] = "sha256:" + "a" * 64
        cfg.write_text(json.dumps(changed))
        with self.assertRaises(subprocess.CalledProcessError):
            command(*prefix, "execute", rid)
        cfg.write_bytes(original)
        data = self.inventories["writer"].read_bytes()
        self.inventories["writer"].write_bytes(data + b" ")
        with self.assertRaises(subprocess.CalledProcessError):
            command(*prefix, "execute", rid)
        self.inventories["writer"].write_bytes(data)
        first = json.loads(command(*prefix, "execute", rid))
        self.assertEqual(first["status"], "passed", first)
        self.assertEqual(first["hosts"]["one"]["changed"], 1)
        self.assertEqual(
            json.loads(command(*prefix, "execute", rid)), {**first, "delivery": "existing"}
        )
        command("docker", "exec", self.containers["two"], "test", "!", "-e", "/managed/value")
