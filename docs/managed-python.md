# Python dependencies on SSH targets

Ansible Core, Runner, action plugins and collection discovery use the selected Docker controller. A Python module sent over SSH imports libraries using the **managed host's** Python. For a module with target-side dependencies, add the optional `harness_remote_venv` role to your ordinary playbook and scope `ansible_python_interpreter` to the tasks that need its result. The source checkout has a complete example in `examples/remote-python`. [Interpreter discovery](https://docs.ansible.com/projects/ansible/latest/reference_appendices/interpreter_discovery.html)

```yaml
- hosts: web
  gather_facts: false
  vars:
    harness_venv_project: reporting
  roles:
    - harness_remote_venv
  tasks:
    - name: Use the project's Python modules
      when: harness_remote_venv.ready
      vars:
        ansible_python_interpreter: "{{ harness_remote_venv.python }}"
      block:
        - name: Inspect the target library from the example module
          remote_python_info:
```

Put pip requirements in `requirements-remote.txt` next to the playbook. Set `harness_venv_requirements` to select another controller-side file. The role passes the contents of that one file to pip on each host. Use package versions and hashes when you need repeatable inputs. Local wheel paths and index URLs used by pip must be reachable from the target. Flatten nested requirements into one lock file or use target-accessible URLs. [pip requirements format](https://pip.pypa.io/en/stable/reference/requirements-file-format/)

The worker images include the role in the standard Ansible roles directory. For a host-native controller, copy the packaged role into the project's `roles/` directory once from the installed wheel:

```sh
python -c 'from importlib.resources import files; import shutil; shutil.copytree(files("ansible_agent_harness") / "roles/harness_remote_venv", "roles/harness_remote_venv")'
```

## Preview, apply and repeat

| Situation | Behavior |
| --- | --- |
| First preview | Checks the logged-in user's project directory. Reports `changed: true`, `ready: false` and a null interpreter. It creates no venv and downloads no packages. Guard dependent tasks with `when: harness_remote_venv.ready`. Ansible still uses its normal temporary files for SSH transport. |
| Authorized apply | Creates a private generation below `~/.ansible-harness-venvs/PROJECT/` as the SSH user, installs requirements, runs `pip check` and switches `current` atomically. Approved groups use the existing signed apply path. |
| Repeat or check with a matching environment | Compares the base interpreter, requirements bytes and installed package names and versions. Returns the existing generation's interpreter with `changed: false`. Dependent tasks can now run in check mode according to their own Ansible behavior. |
| Requirements change or failed install | Builds a separate generation under a per-project lock. A failed installation removes its incomplete generation. Earlier successful generations keep their absolute paths, including for running processes. Retry the apply after correcting the cause. |
| Distinct preview and apply accounts | Each user sees its own private HOME. A reader without a venv reports the planned change on every preview. A clean check of the writer's installed generation needs an authorized run as the writer with `--check`. An operator may also provision a separate reader-owned venv. |

The base Python is the existing interpreter selected by ordinary Ansible discovery or the inventory. The role turns off privilege escalation for its preparation task. Project names accept letters, digits, underscores and hyphens and must begin with a letter or digit. Keep the base interpreter for tasks that need distribution Python bindings, such as package-manager modules. Non-Python modules retain their own execution behavior.

## Fresh or disconnected SSH nodes

The target needs a working Python supported by the chosen Core for the first Python module. A node without Python needs separate operator-authorized bootstrap using the base image, provisioning system or an Ansible `raw` task. The role installs no system packages.

It first tries the standard library's `venv` and bundled pip. If those are unavailable it verifies the SHA-256 of PyPA's pinned `virtualenv.pyz` and runs it using the discovered system Python. The zipapp seeds the venv offline. For an isolated network, provide `harness_venv_bootstrap_url` pointing at an internal mirror or `file:///absolute/path/to/virtualenv.pyz` on each node. The pinned version is 21.12.1, SHA-256 `3965fd7b3f140e5cb3890f44787ed5803c9fcc88b3065d39a1bb603bb5f9a01a`. [Upstream release](https://github.com/pypa/virtualenv/releases/tag/21.12.1) · [PyPA release verification](https://virtualenv.pypa.io/en/latest/how-to/verify-release.html)

## Indexes, credentials and wheelhouses

Use the SSH account's pip configuration, `PIP_CONFIG_FILE`, or an Ansible task environment. The installer reads effective source and transport settings from pip, including index and extra-index URLs, `find-links`, `no-index`, trusted hosts, certificate and client certificate, proxies, retries, timeouts and keyring provider. Environment options take precedence over per-install and global options. Standard proxy environment variables and the remote account's authentication files remain available. Keep private mirror credentials in a protected target-side pip configuration or netrc. The role captures pip diagnostics and reports the failed stage and exit code. It excludes install-location overrides such as `target`, `prefix`, `user` and alternate pip interpreters from installation. [pip configuration](https://pip.pypa.io/en/stable/topics/configuration/) · [pip authentication](https://pip.pypa.io/en/stable/topics/authentication/)

For example, a bootstrap image can place wheels in `/srv/python-wheels` and configure:

```ini
[global]
no-index = true
find-links = file:///srv/python-wheels
```

The local Desktop stdio launcher can use a uv-managed Python environment and the installed Harness wheel. Docker supplies the selected Ansible controller. The SSH user's project venv supplies Python only for tasks that opt into it. This arrangement uses the existing local launcher and Docker client without passing the Docker socket, host SSH directory or agent to a worker.
