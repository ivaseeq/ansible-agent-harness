#!/usr/bin/python
"""Ansible module shipped with the opt-in harness_remote_venv role."""

import ast
import contextlib
import fcntl
import hashlib
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

from ansible.module_utils.basic import AnsibleModule

BOOTSTRAP_SHA = "3965fd7b3f140e5cb3890f44787ed5803c9fcc88b3065d39a1bb603bb5f9a01a"
PACKAGE_LIST = (
    "import sys, json, importlib.metadata as m; "
    "assert sys.prefix != sys.base_prefix; "
    "print(json.dumps(sorted((d.metadata['Name'], d.version) for d in m.distributions())))"
)


class PreparationError(ValueError):
    """A failure safe to show without package URLs or credentials."""


def private_dir(path, create):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink():
        raise PreparationError("A project environment directory is a symlink.")
    if path.exists():
        info = path.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PreparationError(
                "The SSH user must own the private environment directory (0700)."
            )


def run(args, stage, pip_settings=None):
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON", "VIRTUALENV_"))
    }
    env.update(
        PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1"
    )
    env.update(pip_settings or {})
    if env.get("PIP_CONFIG_FILE") == "":
        del env["PIP_CONFIG_FILE"]
    result = subprocess.run(
        args, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300
    )
    if result.returncode:
        raise PreparationError(f"{stage} failed (exit {result.returncode}).")
    return result.stdout


def index_settings(python):
    # Let this pip version resolve its system, user, site and PIP_CONFIG_FILE inputs.
    # Apply transport/source options to the installer without inheriting another prefix.
    allowed = {
        "index-url",
        "extra-index-url",
        "no-index",
        "find-links",
        "trusted-host",
        "cert",
        "client-cert",
        "proxy",
        "retries",
        "resume-retries",
        "timeout",
        "keyring-provider",
        "only-binary",
        "no-binary",
        "prefer-binary",
        "require-hashes",
    }
    probe = {
        k: v
        for k, v in os.environ.items()
        if k.startswith("PIP_") and k[4:].lower().replace("_", "-") in allowed
    }
    probe["PIP_CONFIG_FILE"] = os.environ.get("PIP_CONFIG_FILE", "")
    raw = run([python, "-Im", "pip", "config", "list"], "Read pip configuration", probe)
    settings = {}
    rows = raw.decode().splitlines()
    for section in ("global.", "install.", ":env:."):
        for row in rows:
            key, _, value = row.partition("=")
            option = key.removeprefix(section)
            if key.startswith(section) and option in allowed:
                settings["PIP_" + option.upper().replace("-", "_")] = ast.literal_eval(value)
    return settings


def packages(python):
    return json.loads(run([python, "-IB", "-c", PACKAGE_LIST], "Package inventory"))


def current(root, key):
    link = root / "current"
    try:
        generation = os.readlink(link)
    except FileNotFoundError:
        return None
    if not re.fullmatch(r"env-[a-zA-Z0-9_-]+", generation):
        raise PreparationError("The current generation points outside its project directory.")
    active = root / generation
    private_dir(active, False)
    python = active / "bin/python"
    try:
        receipt = json.loads((active / ".harness-ready.json").read_bytes())
        if receipt["key"] == key and receipt["packages"] == packages(python):
            return python
    except (FileNotFoundError, KeyError, ValueError):
        pass
    return None


def bootstrap(url, cache):
    target = cache / ("virtualenv-" + BOOTSTRAP_SHA + ".pyz")
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == BOOTSTRAP_SHA:
        return target
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with urlopen(url, timeout=60) as response, path.open("wb") as out:
            shutil.copyfileobj(response, out)
        if hashlib.sha256(path.read_bytes()).hexdigest() != BOOTSTRAP_SHA:
            raise PreparationError("The virtualenv bootstrap file has an unexpected digest.")
        os.replace(path, target)
    finally:
        path.unlink(missing_ok=True)
    return target


def build(root, key, requirements, bootstrap_url):
    dest = Path(tempfile.mkdtemp(prefix="env-", dir=root))
    link = root / (".current-" + uuid4().hex)
    python = dest / "bin/python"
    try:
        try:
            run([sys.executable, "-Im", "venv", dest], "Standard library venv")
            run([python, "-Im", "pip", "--version"], "Venv pip")
        except ValueError:
            # Minimal distribution Pythons can omit venv or ensurepip.
            tool = bootstrap(bootstrap_url, root)
            run(
                [
                    sys.executable,
                    "-I",
                    tool,
                    "--clear",
                    "--no-download",
                    "--no-periodic-update",
                    "--app-data",
                    root / "bootstrap-cache",
                    "--python",
                    sys.executable,
                    dest,
                ],
                "Virtualenv bootstrap",
            )
        with tempfile.NamedTemporaryFile(dir=dest, suffix=".txt") as req:
            req.write(requirements.encode())
            req.flush()
            run(
                [
                    python,
                    "-Im",
                    "pip",
                    "--require-virtualenv",
                    "--no-input",
                    "install",
                    "--no-cache-dir",
                    "-r",
                    req.name,
                ],
                "Project dependency install",
                index_settings(python),
            )
        run([python, "-Im", "pip", "check"], "Dependency check")
        (dest / ".harness-ready.json").write_text(
            json.dumps({"key": key, "packages": packages(python)})
        )
        link.symlink_to(dest.name)
        os.replace(link, root / "current")
    except BaseException:
        shutil.rmtree(dest)
        raise
    finally:
        link.unlink(missing_ok=True)
    return python


def prepare(module):
    project = module.params["project"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", project):
        raise PreparationError(
            "Use a project name of 1–64 ASCII letters, digits, underscores or hyphens."
        )
    account = pwd.getpwuid(os.geteuid())
    expected = module.params["expected_user"]
    if (expected and expected != account.pw_name) or os.environ.get(
        "SUDO_UID", str(account.pw_uid)
    ) != str(account.pw_uid):
        raise PreparationError(
            "Prepare the environment as the SSH login user without privilege escalation."
        )
    cache = Path(account.pw_dir) / ".ansible-harness-venvs"
    root = cache / project
    requirements = module.params["requirements"]
    key = hashlib.sha256(
        json.dumps([requirements, os.path.realpath(sys.executable), sys.version]).encode()
    ).hexdigest()
    private_dir(cache, not module.check_mode)
    private_dir(root, not module.check_mode)
    with contextlib.ExitStack() as stack:
        if not module.check_mode:
            # The private directory inode stays stable across generation switches.
            fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        python = current(root, key)
        changed = python is None
        if changed and not module.check_mode:
            python = build(root, key, requirements, module.params["bootstrap_url"])
        return dict(
            changed=changed,
            ready=python is not None,
            python=str(python) if python else None,
            project_path=str(root),
            uid=account.pw_uid,
            user=account.pw_name,
            home=account.pw_dir,
            base_python=sys.executable,
            requirements_revision=key,
        )


def main():
    module = AnsibleModule(
        argument_spec={
            "project": {"type": "str", "required": True},
            "expected_user": {"type": "str"},
            "requirements": {"type": "str", "required": True, "no_log": True},
            "bootstrap_url": {"type": "str", "required": True, "no_log": True},
        },
        supports_check_mode=True,
    )
    os.umask(0o077)
    try:
        result = prepare(module)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        module.fail_json(
            msg=str(exc)
            if isinstance(exc, PreparationError)
            else "Remote Python environment preparation failed."
        )
    module.exit_json(**result)


if __name__ == "__main__":
    main()
