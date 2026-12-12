import asyncio
import json
import os
import shlex
import sqlite3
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

from ansible_agent_harness.client import docker_command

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
        fixture = (
            "minimal-python" if self._testMethodName == "test_managed_project_python" else "ssh"
        )
        image = command(
            "docker", "build", "-q", "--target", fixture, str(ROOT / "tests/ssh"), timeout=300
        )
        self.network = command("docker", "network", "create", "--internal", self.name)
        self.addCleanup(command, "docker", "network", "rm", self.name)
        known = self.root / "known"
        hosts = {}
        self.containers = {}
        worker_dns = (
            self._testMethodName != "test_native_ssh_preview_apply_partial_cancel_and_retry"
        )
        for name in ("one.example.test", "two"):
            path = self.root / name
            path.mkdir()
            command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path / "host"))
            for role in ("t.dzhaparov", "test.reader+fixture"):
                key = self.root / f"{name}-{role}"
                command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
                (path / (role + ".pub")).write_bytes(key.with_name(key.name + ".pub").read_bytes())
            target = command(
                "docker",
                "run",
                "--detach",
                "--network",
                self.name,
                "--network-alias",
                name,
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
                **({"ansible_host": addr} if name == "two" or not worker_dns else {}),
                "ansible_python_interpreter": "auto_silent"
                if fixture == "minimal-python"
                else "/usr/local/bin/python",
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
        for role in ("t.dzhaparov", "test.reader+fixture"):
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
                str(self.inventories["t.dzhaparov"]),
                "--check-inventory",
                str(self.inventories["test.reader+fixture"]),
            ],
        )

    async def test_selected_environment_runs_native_inventory(self):
        from datetime import timedelta

        project = self.root / "project"
        role = project / "roles" / "stamp"
        (role / "tasks").mkdir(parents=True)
        (role / "templates").mkdir()
        (project / "group_vars").mkdir()
        (project / "group_vars" / "web.yml").write_text("stamp: exact-runtime\n")
        (project / "site.yml").write_text(
            "- hosts: fleet\n  gather_facts: false\n  roles: [stamp]\n"
        )
        (role / "templates" / "value.j2").write_text(
            "{{ stamp }} {{ inventory_hostname }} {{ ansible_version.full }}\n"
        )
        tasks = [
            {
                "ansible.builtin.assert": {
                    "that": [
                        "ansible_version.full == '2.20.11'",
                        """lookup('pipe', ansible_playbook_python ~ ' --version') == 'Python 3.13.17'""",
                        """lookup('env','SSH_AUTH_SOCK') == ''""",
                        """lookup('pipe','ls /tmp/credentials | sort | paste -sd, -') in ['key-0,key-1,known_hosts','key-0,known_hosts']""",
                        """lookup('pipe', 'test ! -S /var/run/docker.sock && echo absent') == 'absent'""",
                    ]
                }
            },
            {
                "ansible.builtin.template": {
                    "src": "value.j2",
                    "dest": "/managed/value",
                    "mode": "0644",
                }
            },
            {
                "ansible.posix.mount": {
                    "path": "/mnt/harness",
                    "src": "tmpfs",
                    "fstype": "tmpfs",
                    "opts": "defaults",
                    "state": "present",
                    "fstab": "/managed/fstab",
                }
            },
        ]
        fingerprints = {}
        for user in ("test.reader+fixture", "t.dzhaparov"):
            fingerprints[user] = [
                command("ssh-keygen", "-lf", str(self.root / f"{h}-{user}.pub")).split()[1]
                for h in ("one.example.test", "two")
            ]
        tasks[:0] = [
            {
                "ansible.builtin.command": "id -un",
                "check_mode": False,
                "changed_when": False,
                "register": "remote_user",
            },
            {
                "ansible.builtin.assert": {
                    "that": [
                        "remote_user.stdout == ('test.reader+fixture' if ansible_check_mode else 't.dzhaparov')",
                        "lookup('pipe', 'for f in /tmp/credentials/key-*; do ssh-keygen -lf $f | cut -d\" \" -f2; done').split() | difference(reader_ids if ansible_check_mode else writer_ids) | length == 0",
                    ]
                },
                "vars": {
                    "reader_ids": fingerprints["test.reader+fixture"],
                    "writer_ids": fingerprints["t.dzhaparov"],
                },
            },
        ]
        (role / "tasks" / "main.yml").write_text(json.dumps(tasks))
        (project / "requirements.yml").write_text(
            "collections:\n  - name: ansible.posix\n    version: 2.1.0\n"
        )
        inv = self.root / "fleet.ini"
        native = json.loads(self.inventories["t.dzhaparov"].read_bytes())["managed"]["hosts"]
        inv.write_text(
            "[web]\n"
            + "".join(
                f"{h} ansible_python_interpreter=/usr/local/bin/python"
                + (f" ansible_host={v['ansible_host']}" if "ansible_host" in v else "")
                + "\n"
                for h, v in native.items()
            )
            + "[fleet:children]\nweb\n[outside]\nother ansible_host=192.0.2.1\n"
        )
        for c in self.containers.values():
            command(
                "docker",
                "exec",
                c,
                "install",
                "-m",
                "0644",
                "-o",
                "t.dzhaparov",
                "/dev/null",
                "/managed/fstab",
            )
        config = {
            "inventory": str(inv),
            "network": self.network,
            "known_hosts": str(self.root / "known"),
            "group": "fleet",
        }
        for mode, user in [("preview", "test.reader+fixture"), ("apply", "t.dzhaparov")]:
            config[mode] = {
                "user": user,
                "key": {h: str(self.root / f"{h}-{user}") for h in native},
            }
        targetfile = self.root / "targets.json"
        cfg, prefix, signer, _ = self.approval_policy("prepared")
        targets = {"fleet": config, "signed": {"approval_config": str(cfg)}}
        ephemeral = self.root / "variant"
        ephemeral.mkdir()
        catalog = json.loads((ROOT / "examples/environments.json").read_bytes())
        for item in catalog.values():
            item["context"] = str(ROOT)
        fixture_profile = {
            **catalog["current"],
            "context": str(ephemeral),
            "target": "test",
            "python": "3.13.17",
            "ansible_core": "2.20.11",
            "collections": {"ansible.posix": "2.1.0"},
        }
        catfile = self.root / "catalog.json"
        catfile.write_text(json.dumps(catalog))
        targetfile.write_text(json.dumps(targets))
        params = StdioServerParameters(
            command=self.params.command,
            args=[
                "--catalog",
                str(catfile),
                "--targets",
                str(targetfile),
                "--project-root",
                str(project),
            ],
            env={
                key: os.environ[key]
                for key in ("DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT")
                if key in os.environ
            },
        )
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write, read_timeout_seconds=timedelta(minutes=12)) as client,
        ):
            await client.initialize()

            async def call(name, arguments, *, success=True, rpc=None):
                result = await (rpc or client).call_tool(name, arguments)
                self.assertEqual(not result.isError, success, result.structuredContent)
                return result.structuredContent

            targetfile.write_text("{}")
            self.assertEqual((await call("list_inventory_targets", {}))["targets"], [])
            exact = {
                "python": "3.13.17",
                "ansible_core": "2.20.11",
                "collections": {"ansible.posix": "2.1.0"},
            }
            env = await call("prepare_environment", exact)
            image = env["environment_id"]
            self.assertEqual({k: env[k] for k in exact}, exact)
            cmd = docker_command(image)
            cmd[-1:-1] = ["--entrypoint", "python"]
            command(
                *cmd,
                "-I",
                "-c",
                "import sys; from ansible_agent_harness.approved_project import open_ssh_preserves_login; "
                "assert all(open_ssh_preserves_login(user) for user in sys.argv[1:])",
                "user@example.org",
                r"DOMAIN\user",
                "оператор",
                "a" * 65,
                "Ops User",
            )
            preview = {"environment_id": image, "entrypoint": "site.yml", "target": "fleet"}
            step = "preview_inventory_project"
            apply = "apply_inventory_project"
            self.assertIn(
                "environment_not_prepared",
                str(
                    await call(
                        step, {**preview, "environment_id": "sha256:" + "0" * 64}, success=False
                    )
                ),
            )
            self.assertIn("unknown_inventory_target", str(await call(step, preview, success=False)))
            for login in (
                "",
                "-option",
                "x\ny",
                'x"y',
                "x\\",
                "{{ invalid }}",
                "%u",
                "test.reader+fixture",
            ):
                with self.subTest(apply_login=login):
                    bad = {**config, "apply": {**config["apply"], "user": login}}
                    targetfile.write_text(json.dumps({"fleet": bad}))
                    rejected = await call(step, preview, success=False)
                    self.assertEqual(
                        rejected["errors"][0]["code"], "invalid_inventory_request_or_configuration"
                    )
            targetfile.write_text(json.dumps(targets))
            await call(step, {**preview, "hosts": ["other"]}, success=False)
            staged = await call(step, preview)
            self.assertEqual(staged["environment_id"], image)
            self.assertEqual(
                (staged["requested_operation"], staged["effective_mode"]), ("preview", "check")
            )
            self.assertEqual(set(staged["hosts"]), {"one.example.test", "two"})
            for c in self.containers.values():
                command("docker", "exec", c, "test", "!", "-e", "/managed/value")
                command("docker", "exec", c, "test", "!", "-s", "/managed/fstab")
            (role / "templates" / "value.j2").write_text("changed after preview\n")
            applied = await call(apply, {"execution_id": staged["execution_id"]})
            self.assertEqual(applied["revision"], staged["revision"])
            self.assertEqual(applied["environment_id"], image)
            self.assertEqual(
                (applied["requested_operation"], applied["effective_mode"]), ("apply", "apply")
            )
            for h, c in self.containers.items():
                expected = f"exact-runtime {h} 2.20.11\n".encode()
                for path, data in [
                    ("/managed/value", expected),
                    ("/managed/fstab", b"tmpfs /mnt/harness tmpfs defaults 0 0\n"),
                ]:
                    self.assertEqual(
                        subprocess.check_output(["docker", "exec", c, "cat", path]), data
                    )
                self.assertEqual(applied["hosts"][h]["changed"], 2)
            repeated = await call(apply, {"execution_id": staged["execution_id"]})
            self.assertTrue(all(h["changed"] == 0 for h in repeated["hosts"].values()))
            self.assertEqual(repeated["effective_mode"], "apply")
            self.assertNotEqual(repeated["run_id"], applied["run_id"])
            counter = {
                "site.yml": "- hosts: managed\n  gather_facts: false\n  tasks:\n"
                "    - ansible.builtin.shell: printf x >> /managed/trusted-count\n"
            }
            counted = await call(step, {**preview, "files": counter, "hosts": ["one.example.test"]})
            args = {"execution_id": counted["execution_id"]}
            one = await call(apply, args)
            two = await call(apply, args)
            self.assertNotEqual(one["run_id"], two["run_id"])
            self.assertEqual(
                command(
                    "docker",
                    "exec",
                    self.containers["one.example.test"],
                    "cat",
                    "/managed/trusted-count",
                ),
                "xx",
            )

            limited = await call(step, {**preview, "args": ["--limit", "web[1]"]})
            self.assertEqual(set(limited["hosts"]), {"two"})
            self.assertEqual(
                set((await call(apply, {"execution_id": limited["execution_id"]}))["hosts"]),
                {"two"},
            )
            inv.write_text(inv.read_text() + "\n")
            await call(apply, {"execution_id": limited["execution_id"]}, success=False)
            known = self.root / "known"
            original_known = known.read_bytes()
            known.write_bytes(b"")
            untrusted_host = await call(
                step, {**preview, "hosts": ["one.example.test"]}, success=False
            )
            self.assertEqual(untrusted_host["hosts"]["one.example.test"]["dark"], 1)
            known.write_bytes(original_known)
            denied = await call(
                step,
                {
                    **preview,
                    "files": {
                        "site.yml": "- hosts: web\n  gather_facts: false\n  tasks:\n    - ansible.builtin.shell: echo forbidden > /managed/value\n      check_mode: false\n"
                    },
                },
                success=False,
            )
            self.assertTrue(all(h["failures"] == 1 for h in denied["hosts"].values()))
            signed_project = {
                "site.yml": "- hosts: managed\n  gather_facts: false\n  tasks:\n    - ansible.builtin.copy: {dest: /managed/signed, content: approved, mode: '0644'}\n"
            }
            signed = await call(
                step,
                {
                    **preview,
                    "target": "signed",
                    "files": signed_project,
                    "args": ["--limit", "one.example.test"],
                },
            )
            self.assertTrue(signed["requires_approval"])
            self.assertEqual(set(signed["hosts"]), {"one.example.test"})
            rid = signed["request_id"]
            apply_args = {"execution_id": signed["execution_id"]}
            await call(apply, apply_args, success=False)
            command(
                "docker",
                "exec",
                self.containers["one.example.test"],
                "test",
                "!",
                "-e",
                "/managed/signed",
            )
            statement = self.root / "approval-statement.json"
            statement.write_bytes(subprocess.check_output([*prefix, "review", rid, "approve"]))
            self.assertEqual(json.loads(statement.read_bytes())["request"]["environment_id"], image)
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
            command(*prefix, "register", rid, str(statement), str(statement) + ".sig")
            first = await call(apply, apply_args)
            self.assertEqual(first["delivery"], "new")
            self.assertEqual(first["effective_mode"], "apply")
            self.assertEqual(await call(apply, apply_args), {**first, "delivery": "existing"})
            async with (
                stdio_client(params) as (r, w),
                ClientSession(r, w) as reopened,
            ):
                await reopened.initialize()
                self.assertEqual(
                    await call(apply, apply_args, rpc=reopened), {**first, "delivery": "existing"}
                )
                saved_run = await call("get_run", {"run_id": first["run_id"]}, rpc=reopened)
                self.assertEqual(saved_run["execution_state"], "passed")
            self.assertEqual(
                command(
                    "docker", "exec", self.containers["one.example.test"], "cat", "/managed/signed"
                ),
                "approved",
            )
            command("docker", "exec", self.containers["two"], "test", "!", "-e", "/managed/signed")

            # Remove a uniquely labelled image owned by this test. A different prepared
            # image remains available and must never be substituted.
            tag = "ansible-harness-fixture:" + self.name
            command("docker", "tag", image, tag)
            self.addCleanup(command, "docker", "image", "rm", tag)
            (ephemeral / "Dockerfile").write_text(
                f"FROM {tag} AS test\nLABEL fixture={self.name}\n"
            )
            catfile.write_text(
                json.dumps(
                    {
                        "ephemeral": fixture_profile,
                        "imported": {
                            **exact,
                            "ansible_runner": env["ansible_runner"],
                            "image": image,
                        },
                    }
                )
            )
            async with (
                stdio_client(params) as (r, w),
                ClientSession(r, w, read_timeout_seconds=timedelta(minutes=3)) as extra,
            ):
                await extra.initialize()
                imported = await call("prepare_environment", {"profile": "imported"}, rpc=extra)
                self.assertEqual(imported["environment_id"], image)
                gone = await call("prepare_environment", {"profile": "ephemeral"}, rpc=extra)
                self.assertNotEqual(gone["environment_id"], image)
                command("docker", "image", "rm", gone["environment_id"])
                unavailable = await call(
                    step,
                    {**preview, "environment_id": gone["environment_id"]},
                    success=False,
                    rpc=extra,
                )
                self.assertIn("environment_or_inventory_unavailable", str(unavailable))
            if receipt_path := os.environ.get("HARNESS_TEST_INVENTORY_RECEIPT"):
                command("docker", "tag", image, "ansible-agent-harness:verified-ssh-" + image[7:19])
                Path(receipt_path).write_text(
                    json.dumps(
                        {
                            "environment": env,
                            "preview": staged,
                            "apply": applied,
                            "repeat": repeated,
                            "limited": limited,
                            "denied": denied,
                        },
                        indent=2,
                    )
                )

    async def test_managed_project_python(self):
        from datetime import timedelta

        cfg, prefix, signer, _ = self.approval_policy("prepared")
        targets = self.root / "target-registry.json"
        operator_inventory = self.root / "trusted.yml"
        native = json.loads(self.inventories["t.dzhaparov"].read_bytes())["managed"]["hosts"]
        operator_inventory.write_text(
            json.dumps(
                {
                    "managed": {
                        "hosts": {
                            alias: {
                                k: data[k]
                                for k in ("ansible_host", "ansible_python_interpreter")
                                if k in data
                            }
                            for alias, data in native.items()
                        }
                    }
                }
            )
        )
        trusted = {
            "inventory": str(operator_inventory),
            "group": "managed",
            "network": self.network,
            "known_hosts": str(self.root / "known"),
        }
        for mode, login in (("preview", "test.reader+fixture"), ("apply", "t.dzhaparov")):
            trusted[mode] = {
                "user": login,
                "key": {alias: str(self.root / f"{alias}-{login}") for alias in native},
            }
        targets.write_text(
            json.dumps({"managed": {"approval_config": str(cfg)}, "trusted": trusted})
        )
        if catalog_path := os.environ.get("HARNESS_TEST_SSH_CATALOG"):
            catalog = Path(catalog_path)
        else:
            catalog = self.root / "managed-catalog.json"
            profile = json.loads((ROOT / "examples/environments.json").read_bytes())["current"]
            profile.update(context=str(ROOT), target="current-ssh")
            catalog.write_text(json.dumps({"selected": profile}))
        params = StdioServerParameters(
            command=self.params.command,
            args=["--catalog", str(catalog), "--targets", str(targets)],
            env={
                k: os.environ[k]
                for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")
                if k in os.environ
            },
        )
        example = ROOT / "examples/remote-python"
        files = {
            "library/remote_python_info.py": (
                example / "library/remote_python_info.py"
            ).read_text(),
            "requirements-remote.txt": (example / "requirements-remote.txt").read_text(),
        }
        tasks = [
            {
                "name": "Prove interpreter and imported library",
                "remote_python_info": {},
                "register": "observed",
                "vars": {"ansible_python_interpreter": "{{ harness_remote_venv.python }}"},
                "when": "harness_remote_venv.ready",
            },
            {
                "ansible.builtin.copy": {
                    "dest": "/managed/python.json",
                    "content": "{{ {'module': observed, 'base': harness_remote_venv.base_python, 'revision': harness_remote_venv.requirements_revision} | to_json }}",
                    "mode": "0644",
                },
                "when": "harness_remote_venv.ready",
            },
        ]
        play = {
            "hosts": "managed",
            "gather_facts": False,
            "roles": ["harness_remote_venv"],
            "vars": {
                "harness_venv_project": "integration",
                "harness_venv_bootstrap_url": "file:///opt/test-packages/virtualenv.pyz",
            },
            "tasks": tasks,
        }
        # Store only stable proof fields so a repeated write is naturally idempotent.
        tasks[1]["ansible.builtin.copy"]["content"] = (
            "{{ {'executable': observed.executable, 'uid': observed.uid, 'home': observed.home, 'library': observed.library, 'version': observed.version, 'base': harness_remote_venv.base_python} | to_json }}"
        )
        play["environment"] = {
            "PIP_CONFIG_FILE": "/etc/harness-test-pip.conf",
            "PIP_TARGET": "/managed/pip-target-escape",
            "PIP_PREFIX": "/managed/pip-prefix-escape",
            "PIP_USER": "true",
        }
        for container in self.containers.values():
            subprocess.run(
                ["docker", "exec", "-i", container, "tee", "/etc/harness-test-pip.conf"],
                input=b"[global]\nno-index=true\nfind-links=file:///opt/test-packages\nindex-url=https://example:FAKE-PIP-MARKER@mirror.invalid/simple\ntarget=/managed/pip-config-escape\n",
                stdout=subprocess.DEVNULL,
                check=True,
            )
        files["site.yml"] = json.dumps([play])
        async with (
            stdio_client(params) as (r, w),
            ClientSession(r, w, read_timeout_seconds=timedelta(minutes=12)) as client,
        ):
            await client.initialize()

            async def call(name, args, *, ok=True):
                result = await client.call_tool(name, args)
                self.assertNotIn("FAKE-PIP-MARKER", result.model_dump_json())
                self.assertEqual(not result.isError, ok, result.structuredContent)
                return result.structuredContent

            env = await call(
                "prepare_environment",
                {"profile": "selected"},
            )

            async def preview(files, args=None, ok=True):
                return await call(
                    "preview_inventory_project",
                    {
                        "target": "managed",
                        "environment_id": env["environment_id"],
                        "entrypoint": "site.yml",
                        "args": args or [],
                        "files": files,
                    },
                    ok=ok,
                )

            async def authorize_apply(staged, ok=True):
                rid = staged["request_id"]
                statement = self.root / (rid + ".json")
                statement.write_bytes(subprocess.check_output([*prefix, "review", rid, "approve"]))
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
                command(*prefix, "register", rid, str(statement), str(statement) + ".sig")
                return await call(
                    "apply_inventory_project", {"execution_id": staged["execution_id"]}, ok=ok
                )

            root = "/home/t.dzhaparov/.ansible-harness-venvs/integration"

            def remote(c, *args):
                return command("docker", "exec", c, *args)

            def actual(c):
                return json.loads(remote(c, "cat", "/managed/python.json"))

            initial = await preview(files)
            self.assertTrue(all(v["changed"] == 1 for v in initial["hosts"].values()))
            await call(
                "apply_inventory_project", {"execution_id": initial["execution_id"]}, ok=False
            )
            for c in self.containers.values():
                for user in ("t.dzhaparov", "test.reader+fixture"):
                    remote(c, "test", "!", "-e", f"/home/{user}/.ansible-harness-venvs")
            applied = await authorize_apply(initial)
            self.assertTrue(all(v["changed"] == 2 for v in applied["hosts"].values()))
            generations = {}
            for h, c in self.containers.items():
                data = actual(c)
                self.assertEqual(data["uid"], int(remote(c, "id", "-u", "t.dzhaparov")))
                self.assertEqual(data["home"], "/home/t.dzhaparov")
                self.assertEqual(data["version"], "1.17.0")
                self.assertTrue(data["base"].startswith("/usr/bin/python3"), data)
                self.assertTrue(data["library"].startswith(root + "/env-"), data)
                generations[h] = remote(c, "readlink", root + "/current")
                self.assertEqual(data["executable"], root + "/" + generations[h] + "/bin/python")
                self.assertEqual(
                    remote(c, "stat", "-c", "%U", root + "/" + generations[h]), "t.dzhaparov"
                )
                remote(
                    c,
                    "/usr/bin/python3",
                    "-c",
                    "import importlib.util; assert importlib.util.find_spec('six') is None",
                )
            repeat = await authorize_apply(await preview(files))
            clean = await authorize_apply(await preview(files, ["--check"]))
            self.assertEqual(repeat["effective_mode"], "apply")
            self.assertEqual(clean["effective_mode"], "check")
            for report in (repeat, clean):
                self.assertTrue(all(v["changed"] == 0 for v in report["hosts"].values()), report)
            locked = files["requirements-remote.txt"]
            files["requirements-remote.txt"] = locked + "not-an-installed-fixture-package==0.0.1\n"
            failed = await authorize_apply(await preview(files), ok=False)
            self.assertTrue(all(v["failures"] == 1 for v in failed["hosts"].values()))
            for h, c in self.containers.items():
                self.assertEqual(remote(c, "readlink", root + "/current"), generations[h])
                remote(
                    c, actual(c)["executable"], "-c", "import six; assert six.__version__=='1.17.0'"
                )
            files["requirements-remote.txt"] = (
                "six==1.16.0 --hash=sha256:8abb2f1d86890a2dfb989f9a77cfcfd3e47c2a354b01111771326f8aa26e0254\n"
            )
            updated = await authorize_apply(await preview(files))
            observations = {}
            for h, c in self.containers.items():
                for path in ("pip-target-escape", "pip-prefix-escape", "pip-config-escape"):
                    remote(c, "test", "!", "-e", "/managed/" + path)
                observations[h] = actual(c)
                self.assertEqual(observations[h]["version"], "1.16.0")
                self.assertNotEqual(remote(c, "readlink", root + "/current"), generations[h])
                remote(c, "test", "!", "-e", "/home/test.reader+fixture/.ansible-harness-venvs")
            alt_play = {
                **play,
                "vars": {**play["vars"], "harness_venv_project": "other-project"},
                "tasks": [],
            }
            alt = await authorize_apply(
                await preview(
                    {**files, "site.yml": json.dumps([alt_play])}, ["--limit", "one.example.test"]
                )
            )
            self.assertEqual(set(alt["hosts"]), {"one.example.test"})
            remote(
                self.containers["one.example.test"],
                "test",
                "-x",
                "/home/t.dzhaparov/.ansible-harness-venvs/other-project/current/bin/python",
            )
            remote(
                self.containers["two"],
                "test",
                "!",
                "-e",
                "/home/t.dzhaparov/.ansible-harness-venvs/other-project",
            )
            for h, c in self.containers.items():
                self.assertEqual(actual(c), observations[h])
            bad = {
                **files,
                "site.yml": json.dumps(
                    [{**play, "vars": {**play["vars"], "harness_venv_project": "../escape"}}]
                ),
            }
            await preview(bad, ok=False)
            trusted_project = {
                **play,
                "vars": {**play["vars"], "harness_venv_project": "trusted-project"},
            }
            trusted_preview = await call(
                "preview_inventory_project",
                {
                    "target": "trusted",
                    "environment_id": env["environment_id"],
                    "entrypoint": "site.yml",
                    "files": {**files, "site.yml": json.dumps([trusted_project])},
                },
            )
            for c in self.containers.values():
                remote(
                    c, "test", "!", "-e", "/home/t.dzhaparov/.ansible-harness-venvs/trusted-project"
                )
            trusted_args = {"execution_id": trusted_preview["execution_id"]}
            trusted_apply = await call("apply_inventory_project", trusted_args)
            trusted_repeat = await call("apply_inventory_project", trusted_args)
            for h, c in self.containers.items():
                self.assertEqual(trusted_apply["hosts"][h]["changed"], 2)
                self.assertEqual(trusted_repeat["hosts"][h]["changed"], 0)
                self.assertEqual(actual(c)["uid"], int(remote(c, "id", "-u", "t.dzhaparov")))
                self.assertEqual(actual(c)["home"], "/home/t.dzhaparov")
                self.assertIn("/trusted-project/env-", actual(c)["executable"])
                self.assertEqual(actual(c)["version"], "1.16.0")
            if output := os.environ.get("HARNESS_MANAGED_PYTHON_RECEIPT"):
                command(
                    "docker",
                    "tag",
                    env["environment_id"],
                    "ansible-agent-harness:verified-remote-" + env["environment_id"][7:19],
                )
                Path(output).write_text(
                    json.dumps(
                        dict(
                            environment=env,
                            initial=initial,
                            apply=applied,
                            repeat=repeat,
                            check=clean,
                            failed=failed,
                            updated=updated,
                            hosts=observations,
                            trusted_preview=trusted_preview,
                            trusted_apply=trusted_apply,
                            trusted_repeat=trusted_repeat,
                            trusted_hosts={h: actual(c) for h, c in self.containers.items()},
                        ),
                        indent=2,
                    )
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
            self.assertEqual(set(preview["hosts"]), {"one.example.test", "two"})
            self.assertEqual(
                {item["host"] for item in preview["tasks"]}, {"one.example.test", "two"}
            )
            none = await run(args=["--limit", "absent"])
            self.assertEqual(none["status"], "failed")
            listed = await run(args=["--list-hosts"])
            self.assertEqual(listed["status"], "passed")
            applied = await run()
            self.assertEqual(
                {h: v["changed"] for h, v in applied["hosts"].items()},
                {"one.example.test": 1, "two": 1},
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
                result = await run(args=["--limit", "one.example.test"])
                if result["status"] != "error" or time.monotonic() > deadline:
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(set(result["hosts"]), {"one.example.test"})
            command("docker", "stop", "-t", "1", self.containers["two"])
            partial = await run()
            self.assertEqual(partial["status"], "failed")
            self.assertEqual(partial["hosts"]["two"]["dark"], 1)
            self.assertEqual(partial["hosts"]["one.example.test"]["ok"], 1)
            saved = await client.call_tool("get_run", {"run_id": partial["run_id"]})
            self.assertEqual(saved.structuredContent["report"]["hosts"], partial["hosts"])
            self.assertIn("unreachable", {task.get("category") for task in partial["tasks"]})

    def approval_policy(self, image):
        approval = str(Path(sysconfig.get_path("scripts")) / "ansible-harness-approval")
        signer = self.root / "reviewer"
        command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(signer))
        state = self.root / "state"
        state.mkdir(mode=0o700)
        snapshot = self.root / "snapshot.json"
        snapshot.write_text(json.dumps({"group": "managed", "hosts": ["one.example.test", "two"]}))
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
                        "inventory": str(self.inventories["t.dzhaparov"]),
                        "check_inventory": str(self.inventories["test.reader+fixture"]),
                    },
                }
            )
        )
        prefix = [approval, "--config", str(cfg)]
        return cfg, prefix, signer, state

    def test_signed_project_claim_and_replay(self):
        image = command("docker", "build", "--target", "current-ssh", "-q", str(ROOT), timeout=360)
        cfg, prefix, signer, state = self.approval_policy(image)
        request = self.root / "request.json"
        plays = json.loads(self.play.read_text())
        protected_paths = [
            str(signer),
            str(state),
            str(self.root / "one.example.test-t.dzhaparov"),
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
        plays[0]["tasks"].append(
            {
                "ansible.builtin.shell": "printf x >> /managed/signed-count",
            }
        )
        project = {
            "entrypoint": "site.yml",
            "files": {"site.yml": json.dumps(plays)},
            "args": ["--force-handlers"],
            "hosts": ["one.example.test"],
        }
        request.write_text(json.dumps(project))
        apply_inventory = self.inventories["t.dzhaparov"]
        saved = apply_inventory.read_bytes()
        invalid = json.loads(saved)
        for login in ("test.reader+fixture", "{{ inventory_hostname }}", "%u"):
            with self.subTest(invalid_apply_login=login):
                invalid["managed"]["vars"]["ansible_user"] = login
                apply_inventory.write_text(json.dumps(invalid))
                with self.assertRaises(subprocess.CalledProcessError):
                    command(*prefix, "stage", str(request))
        apply_inventory.write_bytes(saved)
        rid = json.loads(command(*prefix, "stage", str(request)))["request_id"]
        with self.assertRaises(subprocess.CalledProcessError):
            command(*prefix, "execute", rid)
        statement = self.root / "decision.json"
        statement.write_text(command(*prefix, "review", rid, "approve") + "\n")
        signed = json.loads(statement.read_text())["request"]
        self.assertEqual(signed["project"], project)
        self.assertEqual(
            signed["selected_endpoints"]["one.example.test"]["apply_user"], "t.dzhaparov"
        )
        self.assertEqual(
            signed["selected_endpoints"]["one.example.test"]["preview_user"], "test.reader+fixture"
        )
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
        data = self.inventories["t.dzhaparov"].read_bytes()
        self.inventories["t.dzhaparov"].write_bytes(data + b" ")
        with self.assertRaises(subprocess.CalledProcessError):
            command(*prefix, "execute", rid)
        self.inventories["t.dzhaparov"].write_bytes(data)
        first = json.loads(command(*prefix, "execute", rid))
        self.assertEqual(first["status"], "passed", first)
        self.assertEqual(first["requested_operation"], "apply")
        self.assertEqual(first["effective_mode"], "apply")
        self.assertEqual(first["hosts"]["one.example.test"]["changed"], 2)
        self.assertEqual(
            json.loads(command(*prefix, "execute", rid)), {**first, "delivery": "existing"}
        )
        self.assertEqual(
            command(
                "docker",
                "exec",
                self.containers["one.example.test"],
                "cat",
                "/managed/signed-count",
            ),
            "x",
        )
        from ansible_agent_harness.approval import LEDGER

        # Simulate a controller interruption between the durable claim and receipt.
        with sqlite3.connect(state / LEDGER) as ledger:
            ledger.execute("UPDATE executions SET receipt=NULL WHERE id=?", (rid,))
        with self.assertRaises(subprocess.CalledProcessError) as claimed:
            command(*prefix, "execute", rid)
        self.assertIn("Execution claimed", claimed.exception.stderr)
        self.assertEqual(
            command(
                "docker",
                "exec",
                self.containers["one.example.test"],
                "cat",
                "/managed/signed-count",
            ),
            "x",
        )
        command("docker", "exec", self.containers["two"], "test", "!", "-e", "/managed/value")
