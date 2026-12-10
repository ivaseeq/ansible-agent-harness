# Ansible Agent Harness

An interactive stdio MCP server for exploring installed Ansible modules and testing ordinary Ansible playbooks in a local lab. An agent can choose an environment, look up the exact module documentation, validate arguments, and test a supported file change on a disposable target.

The lab supports literal `ansible.builtin.copy` tasks on one disposable local target, with networking disabled during each run. Module discovery covers the installed collections, including modules the lab does not execute. Each run starts with an empty target and removes its temporary workspace afterward. The client receives the result and can explicitly save the YAML or export the result. Interactive calls do not write to Git.

## Installation

Start from an authorized checkout with CPython, uv 0.13.13, and a local Docker Engine with Linux containers, BuildKit, and a Unix socket. The quickstart uses CPython 3.13.18. Local verification on an Apple silicon Mac with Linux arm64 containers passed the CPython 3.13.18 suite and the installed-launcher smoke test on CPython 3.12.16. The GitHub workflow targets Ubuntu 24.04 x86-64. See the CI documentation for hosted verification status. [uv](https://docs.astral.sh/uv/) · [Local and hosted CI checks](docs/ci.md)

| Lab profile | CPython | Ansible Core | Ansible Runner | Additional collections |
|---|---|---|---|---|
| `current` | 3.13.18 | 2.20.12 | 2.4.3 | None |
| `compat` | 3.12.16 | 2.19.15 | 2.4.3 | `ansible.posix` 2.1.0 |

Both profiles include `ansible.builtin`. Use a fixed local image ID or let the agent choose a profile from an operator-provided catalog. [Install and connect a client](docs/quickstart.md)

## Typical session

1. In catalog mode, call `list_environments` and `prepare_environment`, then use the selected profile on subsequent calls. `environment_info` gives the versions and collections actually installed.
2. Use `search_modules` to find a module and `describe_module` to read its installed documentation. `describe_copy` also gives the restrictions enforced by this lab.
3. Pass the contents of [the example playbook](examples/copy.yml) to `validate_playbook`. A successful result includes a SHA-256 revision.
4. Use `preview_playbook` for standard Ansible `--check --diff` and an independent check that the target stayed empty. File content in the diff is opt-in. Check mode predicts changes for supporting modules on the current target state. [Ansible check and diff mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html)
5. Use `apply_playbook` for one write on a fresh disposable target with verification of exact bytes and mode. Use `test_playbook` when you also need an idempotency test with preview, apply, and repeat on the same target.

[MCP inputs, results, and errors](docs/api.md)

## Development

- [Contributing](CONTRIBUTING.md) and [GitHub CI checks](docs/ci.md)
- [Security policy](SECURITY.md), [changelog](CHANGELOG.md), and [release rehearsal and licensing](docs/release.md)
- [OpenSpec requirements](openspec/changes/design-agent-ansible-harness/specs/agent-ansible-runs/spec.md), [design](openspec/changes/design-agent-ansible-harness/design.md), and [implementation tasks](openspec/changes/design-agent-ansible-harness/tasks.md)
- [Acceptance matrix](docs/acceptance.md) and [local MCP and CLI measurements](docs/ux-benchmark.md)
- [Lab experiments](docs/experiments.md), [recorded observations](docs/observations.json), and [historical research](docs/research.md)
- [Operator approval record](docs/approval.md) for recording a signed independent decision after a local retest. The current CI workflow tests the lab.
- [Language and process boundaries](docs/adr-001-mcp-stack.md) and [component precedents](docs/adr-002-local-component-precedents.md)

## License

The Harness source code is licensed under GNU GPL version 3 or later. [License text](LICENSE) · [Third-party notices and distribution review](docs/third-party-notices.md)
