# Lab records, December 9, 2026

These records cover early experiments and subsequent verification runs. The early SSH target, third-party MCP server, and approval experiments were limited to their respective local test setups. For the supported interactive workflow, see the [quickstart](quickstart.md) and [MCP API](api.md).

## Early experiment environment and fixture

The controller and target were two disposable Linux containers on an internal Docker network (`--internal`) with no published ports. The controller used OpenSSH and an ephemeral key to connect as the `lab` user without sudo. The target container supplied the host key recorded in `known_hosts`. The checkout was copied into the controller without the user's home directory or the Docker socket. The stack was Debian 13 arm64, Python 3.13.18, Ansible Core 2.20.12, Ansible Runner 2.4.3, and Ansible Lint 26.11.1. The Development Tools MCP experiment used Node 24 and the npm package `@ansible/ansible-mcp-server@26.6.0`.

The agent prepared this `site.yml`. Quotes, a backslash, and a dollar sign were part of the expected bytes.

```yaml
---
- name: Deploy lab message
  hosts: target
  gather_facts: false
  tasks:
    - name: Install message
      ansible.builtin.copy:
        dest: /tmp/harness-message
        content: |
          owner="ops" price=$5 path=C:\staging
        mode: "0640"
```

With a trailing newline, the file had SHA-256 `d23edad3b4c71d7dcf1f7994418b2c1c2940ba1132ec26ec81bff8c12d222cb4`. Replacing the `dest` key with `detx` produced the invalid version, `bad.yml`.

The record preserves selected event fields, independent checks, and negative controls. [Recorded observations](observations.json)

## Early Runner results

| Experiment | Observation |
|---|---|
| `ansible-doc -j ansible.builtin.copy` in the same image | `dest` was a `path` with `required: true`, `content` was a `str`, and `mode` was `raw`. The options omitted `detx`. |
| `ansible-playbook --syntax-check` on `bad.yml` | `rc=0`. |
| `ansible-lint --offline --strict -f json bad.yml` | `rc=0` with JSON `[]`. Moving the file to `playbooks/` and explicitly enabling the `args` rule in the configuration still missed the error. |
| Negative control with another module | The same explicit lint configuration returned `args[module]` for `ansible.builtin.file` with `path_typo` in place of `path`. It identified the line and the missing required `path`. |
| Invalid copy through Runner | `rc=2`, `runner_on_failed`, host `lab`, task `Install message`, and message `dest is required`. The file was absent on the target. |
| Corrected copy with `--check --diff` | `rc=0` and predicted `changed=1`. The file was absent on the target. |
| Apply over SSH to the disposable target | `rc=0` and `changed=1`. A separate SSH check read the complete line and mode `640`. |
| Repeat on the same target | `rc=0` and `changed=0`. The SSH check confirmed the same content and mode. |

The change counts came from actual `runner_on_ok` and `playbook_on_stats` events. For a **processed** host, an empty `changed` map means zero changes. In a separate diagnostic trial, `ansible.builtin.stat` on the same file returned `{"host":"lab","mode":"0640","exists":true,"changed":false}` and `rc=0` for the existing group. A misspelled group also gave `rc=0`, but `processed={}` and no per-host results. Comparing expected and processed hosts distinguished a successful check from an empty run. The trial used the same test user for both actions. Separation of read and write authority was left to integration acceptance.

An escaping trial used `command.argv` to pass one argument with a space, quotes, a semicolon, `$HOME`, and a backslash to `/usr/bin/printf`. With `expand_argument_vars: false`, the result matched this ASCII input byte for byte and returned `rc=0`. The trial did not use a shell on the target.

### Recorded Runner phase script

The script below records how the original disposable two-container trial drove the phases. The target had Python, the unprivileged test user, a verified host key, and an initially absent test file. The controller had the three Python packages at the versions listed above, a `project` directory with the two playbooks, and an `inventory` directory with a `target` group. Its host entry was `lab ansible_host=target ansible_user=lab ansible_python_interpreter=/usr/local/bin/python3`. Both names referred to the throwaway containers.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import ansible_runner

cases = [("bad.yml", ""), ("site.yml", "--check --diff"),
         ("site.yml", ""), ("site.yml", "")]
for playbook, flags in cases:
    with TemporaryDirectory() as work:
        for folder in ("project", "inventory"):
            shutil.copytree(folder, Path(work) / folder)
        r = ansible_runner.run(private_data_dir=work, playbook=playbook,
                               cmdline=flags, quiet=True)
        print(r.status, r.rc, r.stats)
        for event in r.events:
            if event["event"] in {"runner_on_ok", "runner_on_failed"}:
                data = event["event_data"]
                print(data["host"], data["task"], data["res"].get("changed"),
                      data["res"].get("msg"))
        subprocess.run(["ssh", "lab@target",
                        "if test -e /tmp/harness-message; then "
                        "stat -c %a /tmp/harness-message && cat /tmp/harness-message; "
                        "else echo ABSENT; fi"], check=True)
```

### Runner input directory reuse

The first trial used one `private_data_dir` for all four `ansible_runner.run` calls, with a different `ident` for each call. After preview, both calls with `cmdline=""` returned `rc=0` and `changed=1`, while the file stayed absent. Both commands in `artifacts/<ident>/command` contained `--check --diff`. The preview flags had stayed in `env/cmdline`. Fresh directories produced the results in the table. The `ident` changes the artifact directory. Runner stores its inputs separately. [Runner input format](https://docs.ansible.com/projects/runner/en/latest/intro/#env-cmdline) · [Runner 2.4.3 source](https://github.com/ansible/ansible-runner/blob/2.4.3/src/ansible_runner/utils/__init__.py)

### Development Tools MCP trial

In a separate container without network access, the client sent stdio `initialize`, `tools/list`, and `tools/call`. The 10 tools included `ansible_lint`, `ansible_navigator`, and `create_ansible_projects`. The `ansible_lint` call with `{"filePath":"/work/project/bad.yml","fix":false}` returned a text success response without findings. The response omitted the task, host, error, and unknown key for this case. In the first image, the Navigator call reported the missing `ansible-navigator` executable via MCP `isError: true`. The next image included Navigator 26.11.1 with the build dependencies for arm64. The trial reran `ansible_navigator` for `site.yml` with a local inventory inside the disposable container and `disableExecutionEnvironment=true`. The file appeared with the expected content and mode `640`. The tool returned the play recap as `content[0].text`, including `changed=1`. That response had no `structuredContent`. [Development Tools MCP tools](https://docs.ansible.com/projects/vscode-ansible/mcp/)

The lint documentation describes limits of static analysis. Issue #3128 concerned a Jinja false positive and was closed after a fix in March 2023. The lab case missed an error in a different module and version. [Lint args rule](https://docs.ansible.com/projects/lint/rules/args/) · [Original report and fix](https://github.com/ansible/ansible-lint/issues/3128)

### Signed fixture integrity trial

A separate local target without network access used the same `site.yml`, a one-host inventory with `ansible_connection=local`, and a variables file containing `{}`. A test Ed25519 key pair signed the list of SHA-256 sums for those three files. The worker received the public key, checksums, and test signature. It checked the signature with `ssh-keygen -Y verify` and the files with `sha256sum --check --strict` before the recorded `ansible-playbook -i inventory -e @vars.json site.yml` invocation.

| Input | Verification or run rc | File on the fresh target |
|---|---:|---|
| Missing signature | 255 | Absent |
| Comment appended to the playbook | 1 | Absent |
| Variables changed alone | 1 | Absent |
| Inventory changed alone | 1 | Absent |
| Original bundle and signature | 0 | Expected line, mode `640` |

A test program created the signature. The trial verified the integrity of the three inputs. Signer independence, expiry, replay protection, actual CI permissions, drift handling, and failure recovery remained integration criteria for that experiment. The evaluation of AAP, AWX, Jenkins, Semaphore, and Molecule used their documentation. All experiment targets were local fixtures.

## Harness stdio MCP and local approval registry

The build used a pinned Python 3.13 base and hash-checked Python packages. The SDK client started the installed `ansible-harness-stdio` command. The worker used Runner 2.4.3 in a container without network access. Ansible ran against a local file tree and one `lab` host.

| Check | Observation |
|---|---|
| Documentation and diagnostics | The tool returned 21 options for the installed `ansible.builtin.copy` from Ansible Core 2.20.12. The misspelled `detx` produced a structured error and suggested `dest`. |
| [File task used in this run](../examples/copy.json) | Revision `d15a69a290eed4744bc659f136fe8f7b2e7da63247568c4bac30eed1677fd0b9`. Check, apply, and repeat returned `rc=0` with `changed` of `1`, `1`, and `0`. Preview left the target empty. After apply and repeat, the worker read the expected bytes and mode `0640`. |
| Retry and privacy | Two requests in the same MCP session returned different `run_id` values and the same revision. Both started from a clean target. The test file name and content markers were absent from `structuredContent`, the text response, and stderr. The file contained UTF-8, NUL, CRLF, and literal Jinja braces. |
| CI CLI handoff | The `stage` command repeated the test through a fresh MCP process. A foreign signature and modified bundle were rejected. First registration of a signed decision returned `new`. Exact replay returned `existing` with the original registration time. A concurrent SQLite test confirmed a single decision record. |

All 34 tests in the suite at the time passed without skips with `HARNESS_TEST_IMAGE` set. The test image ID was `sha256:fbc7bb3593301146e4fa6ed5bef58afff7f4c824e7e91ccea84ab732f9338bb5`. A separate end-to-end run confirmed convergence for four 64 KiB files containing NUL bytes. The integration tests used real stdio, Docker, OpenSSH, and SQLite. Controlled Runner events reproduced failures and incomplete event streams separately. A test program signed the protocol fixture with an ephemeral key. Deployment still needs to verify the actual separation of authority among the agent, operator, and protected CI. [Current test commands](acceptance.md#reproduce-the-local-checks) · [Approval record](approval.md)

## Interactive lab, distribution checks, and UX

- An installed wheel ran **45 tests without skips** outside the checkout. Two profiles were tested through one MCP catalog. The `current` profile provided Python 3.13.18 and Ansible Core 2.20.12. The `compat` profile provided Python 3.12.16, Ansible Core 2.19.15, and `ansible.posix` 2.1.0. Both used Runner 2.4.3 and MCP SDK 1.30.0. Module discovery and documentation used the same image as preview and the trial write.
- A real stdio client sent a cancellation notification. A new request to the same lab returned `lab_busy` while Runner was still finishing. Once the worker was free, a retry received a clean target. Two concurrent clients verified independent state by writing to the same relative path. With an artificially reduced process limit, Runner failed without revealing the content marker, and Docker removed the container. After six interactive calls, HEAD, the Git index, and the bytes of 47 checkout files matched their original state. [Acceptance matrix](acceptance.md)
- The PyPI audit of pinned Python dependencies completed for both profiles, with 42 packages and no skips per profile after the MCP SDK and setuptools updates. Formatting, linting, sdist and wheel builds, the workflow, and Gitleaks rules on a test Git index were checked locally. A GitHub-hosted run, the working protected CI configuration, and the authority of an independent signer remained separate checks. [GitHub CI](ci.md)
- In the earlier build with MCP SDK 1.26.0, both benchmark paths passed all 7 attempts and used two operations each. Median latency was 1.860 s via MCP and 1.212 s via CLI. Model tokens were unmeasured. [UX benchmark](ux-benchmark.md)
- After the verification run, the owner chose GPL-3.0-or-later for Harness. The sdist, wheel, and installed packages in both images were checked for SPDX metadata and exact `LICENSE` bytes. Third-party distribution terms were outside that check. [License](../LICENSE) · [Release guide](release.md)

## MCP protocol and Python matrix

- A real stdio client using MCP 2025-11-25 confirmed JSON-RPC `-32602` for an unregistered tool in fixed-image and catalog modes, including a catalog request without a profile. Invalid arguments to a registered tool returned `isError`. Both modes advertised the installed Harness version. [MCP contract](api.md#errors-and-retries)
- The matrix workflow's build, test, and audit steps ran locally on macOS arm64. CPython 3.12.16 passed the installed launcher smoke test outside the checkout. CPython 3.13.18 passed all 46 tests without skips. Both matrix rows checked GPL-3.0-or-later and the `LICENSE` bytes in the wheel and sdist. The PyPI audit reported no known vulnerabilities in 42 packages on each row.
- The local 0.1.0 rehearsal produced both image IDs and the SHA-256 sums of the archives. The CI documentation command for CPython 3.12.16 was also run separately. At the time of this run, GitHub-hosted CI results and the audit of third-party distribution terms for the actual artifacts remained pending. [CI checks](ci.md) · [Release rehearsal](release.md)
