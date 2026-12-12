# Quickstart

## Install from a release

Verify the wheel and source archive against the same approved manifest.
Unpack the source archive and run these commands from its root. Use a new
virtual environment and set `WHEEL` to the absolute path of the verified wheel.
The first install needs access to PyPI or a populated uv cache.

```sh
uv venv --python 3.13.18 .venv
uv pip install --python .venv/bin/python --default-index https://pypi.org/simple \
  --require-hashes --only-binary=:all: -r requirements.lock
uv pip install --offline --python .venv/bin/python --no-deps "$WHEEL"
uv pip check --python .venv/bin/python
.venv/bin/python -I -c 'from importlib.metadata import version; print(version("ansible-agent-harness"))'
```

Check the printed version against the manifest. The launcher is
`.venv/bin/ansible-harness-stdio`. Keep the previous environment and its
matching lab images until you have verified the new one. For an upgrade,
repeat the installation in a separate directory. To roll back, return to
the previous launcher path and matching images. If the old environment
is gone, recreate it from its own verified wheel and lock file.
This restores the software only. Reconcile any unfinished runs before
switching versions and never retry an uncertain operation automatically.

## Install the stdio launcher

Run these commands from an authorized checkout with [uv 0.13.13](https://github.com/astral-sh/uv/releases/tag/0.13.13) for the operator launcher. The optional container lab also needs a local Docker Engine with Linux containers, BuildKit and a Unix socket. The dependency install and image build need access to the package and base-image sources. Lab runs use containers with networking disabled.

```sh
uv venv --python 3.13.18 .venv
uv pip install --python .venv/bin/python --default-index https://pypi.org/simple \
  --require-hashes --only-binary=:all: -r requirements.lock
uv pip install --offline --python .venv/bin/python --no-deps --no-build-isolation .
uv pip check --python .venv/bin/python
```

## Run your existing Ansible checkout

Use this MCP server entry with your own paths. Install the launcher in the
Python environment used by your project. Existing system OpenSSH configuration,
agent credentials, inventory variables and Ansible plugins work as they do for
the operator account. Configure the MCP client to pass your usual environment,
including `SSH_AUTH_SOCK` or `ANSIBLE_CONFIG` when your setup uses them.

```json
{
  "command": "/absolute/path/to/.venv/bin/ansible-harness-stdio",
  "args": ["--workspace", "/absolute/path/to/project", "--inventory", "/absolute/path/to/inventory.yml"]
}
```

Call `run_playbook` with
`{"entrypoint":"site.yml","args":["--tags","deploy","--limit","web"]}`.
Native playbooks can use `shell`, `command`, roles, collections and ordinary
Ansible CLI options. The tool returns Runner's status, exit code and per-host
recap. On failure, check `errors` and the task outcomes. For example, a
`--limit` that selects no hosts can produce `no_host_outcomes`.

For troubleshooting, `include_output: true` returns `output_tail` with up to
16 KiB combined from non-censored task results (`stdout`, `stderr` and `msg`).
Check `output_truncated` for discarded text. Runner console logs and diffs
are excluded even with `--diff`. Treat the returned text as sensitive.
[Execution reports](api.md#execution-reports)

Set `preview` to true for `--check --diff`. To run previews as a separate SSH
account on the same nodes, add `--check-inventory /path/to/preview.yml` to the
launcher arguments. Configure that account's OS permissions for read access
to managed resources and a writable temporary directory for Ansible. Tasks
can override check mode. With no separate inventory, preview uses the normal
operator inventory and permissions.

## Run the selected environment on your inventory

Enable `--targets` on the catalog launcher to run the exact prepared Python, Core and collection versions on an SSH group. Preview returns an execution ID that applies the same image and project revision. Start with an empty targets file (`{}`) to use discovery before registering hosts. [Inventory setup and example calls](catalog-inventory.md)

## Connect with a fixed image

```sh
docker build --target current --tag ansible-agent-harness:local .
docker image inspect --format '{{.Id}}' ansible-agent-harness:local
```

Set the following fields in your stdio MCP client's server entry. Replace the path with the launcher's absolute path and the example digest with the full local image ID printed by Docker. To use `compat` as a fixed image, build with `--target compat` and inspect the resulting tag.

```json
{
  "command": "/absolute/path/to/ansible-agent-harness/.venv/bin/ansible-harness-stdio",
  "args": ["--image", "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]
}
```

The client must be able to find the local `docker` CLI and access its Unix socket. If your client supplies its own process environment, include Docker in its executable search path and set `DOCKER_HOST` there if needed to identify the local socket.

## Let the agent choose an environment

For catalog mode, keep the same command and use these arguments in place of the previous `args`.

```json
["--catalog", "/absolute/path/to/ansible-agent-harness/examples/environments.json"]
```

Call `list_environments` with `{}`, then call `prepare_environment` with `{"profile":"current"}` or `{"profile":"compat"}`. Allow at least 12 minutes for a client call that includes a cold image build. On success, the result includes a verified local image ID and the installed versions. Add the same `profile` to each lab tool call. Use `environment_info` to read the versions and `search_modules` with `{"profile":"compat","query":"synchronize","collection":"ansible.posix"}` to find the installed module. Then pass its fully qualified name to `describe_module`.

The operator controls the catalog, Dockerfiles, and build contexts. Paths in the catalog resolve relative to the catalog file, so preserve that layout when copying it or update the paths. The MCP client supplies the name of an existing profile. The built-in profiles use base image digests, pinned Python wheel hashes, and a SHA-256-verified collection archive installed offline. The server verifies the exact Python, Ansible Core, Runner, and additional collection versions before routing calls to a prepared profile. Docker may keep the images and build cache. Each file run uses a fresh temporary target.

## Validate and preview a playbook

Use the text of [`examples/copy.yml`](../examples/copy.yml) as the `playbook` value. This JSON object shows the arguments to pass to `validate_playbook` in fixed-image mode.

```json
{
  "playbook": "- hosts: lab\n  gather_facts: false\n  tasks:\n    - ansible.builtin.copy:\n        dest: message.txt\n        content: |\n          owner=\"ops\" price=$5 path=C:\\staging\n        mode: \"0640\"\n"
}
```

Expect `status: valid` and a `revision`. Send the same arguments to `preview_playbook` and check for a passing `check` phase with a passing `absent` postcondition. Add `"include_diff": true` when you want the native diff for this example and are comfortable exposing the fixture content to your client. For a one-time write on a clean lab target, call `apply_playbook` and look for the passing `exact` postcondition. Call `test_playbook` separately to test idempotency.

[MCP API and troubleshooting](api.md)

The fixed-image launcher compares the worker's Python source fingerprint with
the installed wheel before starting the MCP server. A worker from an older
checkout exits with “Lab image has a mismatched source fingerprint.” An older
worker that omits the field reports “Lab image has a missing source fingerprint.”
Rebuild the selected Docker target, inspect its new image ID, and reinstall the
wheel from the same checkout.

## Run a role from an Ansible project

From the source checkout, prepare the `compat` profile and open `examples/project`.
It installs a template, runs a handler and uses `ansible.posix.mount` to update
a temporary fstab. Assemble the tool arguments from the files with Python.

```python
from pathlib import Path

root = Path("examples/project")
arguments = {
    "profile": "compat",
    "entrypoint": "site.yml",
    "files": {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in root.rglob("*") if path.is_file()
    },
    "args": ["--tags", "message", "--limit", "lab"],
    "operation": "test",
}
```

Pass this object to the catalog's `run_project` tool. Each call starts a fresh
controller with a read-only root, private temporary storage and disabled
networking. The inventory contains the local host `lab`. The test operation runs
check, apply and repeat in the same container. The report includes phase
counters, the source revision and the selected image ID. A changed repeat fails
the test. Choose `preview` for a check-mode run or `apply` for one write.

Project files are UTF-8 text. Paths are relative to the project root. The limit
is 256 files and 2 MiB in total. The content revision includes every filename,
its bytes and the entrypoint. Pass native ansible-playbook options as an array of argument tokens. The
offline worker supports up to 256 tokens, each up to 8192 UTF-8 bytes. Runner
receives each token intact, including quotes, whitespace and backslashes. A top-level `requirements.yml` can
declare exact collection versions. The worker checks these against the selected
profile before running. Additional modules from installed collections work
through Ansible's normal plugin loader. Roles and plugins execute as code in
the disposable controller. Supply projects from sources you trust.

Use the [offline requirements analyzer](requirements-analysis.md) to inspect a
Galaxy manifest before preparing the catalog environment. Use the
[offline layout analyzer](project-layout-analysis.md) to inspect which
configuration files the snapshot contains and explain stock configuration
selection.

To select by version, call `prepare_environment` with the requested runtime
and exact collection versions. For example, pass
`{"python":"3.13.18","ansible_core":"2.20.12","collections":{"ansible.posix":"2.1.0"}}`.
The catalog reuses matching operator profiles. For other versions it builds a Python slim image at the requested patch version and resolves the Harness wheel with the exact Ansible Core version. When it needs extra
collections, a separate Docker build invokes Galaxy's dependency resolver.
This preparation step needs network access to Galaxy. The receipt lists the
resolved versions, including transitive dependencies. Use its `profile` for
module documentation and runs. Repeated requests reuse the prepared image in
the catalog session. Docker caches the build layers between sessions.
