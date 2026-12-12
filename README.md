# Ansible Agent Harness

Harness is a thin MCP layer over native Ansible. Agents use the tool
descriptions and schemas to make calls and the official Ansible documentation
to write playbooks. Harness works within the operator's configured inventory,
SSH identities and permissions. [Ansible playbook guide](https://docs.ansible.com/projects/ansible/latest/playbook_guide/index.html)

Start the stdio launcher with
`--workspace /path/to/project --inventory /path/to/inventory`. The
`run_playbook` tool executes the project's entrypoint through native Ansible
Runner and accepts ordinary CLI arguments, roles, handlers and collections.

For an isolated test, launch with `--catalog examples/environments.json`.
The catalog prepares the requested Python, Ansible Core and collection
versions. Use `run_project` to run an ordinary playbook in a disposable
container. Catalog and fixed-image modes both expose the
[restricted lab tools](docs/api.md#playbook-input).

## Run the selected environment on your inventory

Enable `--targets` on the catalog launcher to run the exact prepared Python, Core and collection versions on an SSH group. Preview returns an execution ID that applies the same image and project revision. Start with an empty targets file (`{}`) to use discovery before registering hosts. [Inventory setup and example calls](docs/catalog-inventory.md)

For modules with managed-host Python dependencies, the optional `harness_remote_venv` role prepares a project venv under the SSH user’s home during apply. [Role and example](docs/managed-python.md)

## Installation

Install the launcher in the Python environment you use for Ansible. The
quickstart uses CPython 3.13.18 and uv. The optional Docker lab requires
Linux containers, BuildKit and a local Docker socket. [Quickstart](docs/quickstart.md) · [CI checks](docs/ci.md)

| Lab profile | CPython | Ansible Core | Ansible Runner | Additional collections |
|---|---|---|---|---|
| `current` | 3.13.18 | 2.20.12 | 2.4.3 | None |
| `compat` | 3.12.16 | 2.19.15 | 2.4.3 | `ansible.posix` 2.1.0 |

Both profiles include `ansible.builtin`. Use a fixed local image ID or let the agent choose a profile from an operator-provided catalog. [Install and connect a client](docs/quickstart.md)

## Typical session

This restricted-lab example uses `ansible.builtin.copy`.

1. In catalog mode, call `list_environments` and `prepare_environment`, then use the selected profile on subsequent calls. `environment_info` gives the versions and collections actually installed.
2. Use `search_modules` to find a module and `describe_module` to read its installed documentation. `describe_copy` gives the lab's specific constraints for `copy`.
3. Pass the contents of [the example playbook](examples/copy.yml) to `validate_playbook`. A successful result includes a SHA-256 revision.
4. Use `preview_playbook` for standard Ansible `--check --diff` and an independent check that the target directory is empty after the run. File content in the diff is opt-in. [Ansible check and diff mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html)
5. Use `apply_playbook` for one write on a fresh disposable target with verification of exact bytes and mode. Use `test_playbook` when you also need an idempotency test with preview, apply, and repeat on the same target.

[MCP inputs, results, and errors](docs/api.md)

## Development

- [Contributing](CONTRIBUTING.md) and [GitHub CI checks](docs/ci.md)
- [Security policy](SECURITY.md), [changelog](CHANGELOG.md), and [release rehearsal and licensing](docs/release.md)
- [Requirements](docs/spec-agent-ansible-runs.md), [design](docs/design.md), and [implementation roadmap](docs/roadmap.md)
- [Acceptance matrix](docs/acceptance.md) and [local MCP and CLI measurements](docs/ux-benchmark.md)
- [Lab experiments](docs/experiments.md), [recorded observations](docs/observations.json), and [historical research](docs/research.md)
- [Operator approval record](docs/approval.md) for recording a signed independent decision after a local retest. The current CI workflow tests the lab.
- [Language and process boundaries](docs/adr-001-mcp-stack.md) and [component precedents](docs/adr-002-local-component-precedents.md)

## License

The Harness source code is licensed under GNU GPL version 3 or later. [License text](LICENSE) · [Third-party notices and distribution review](docs/third-party-notices.md)
