# Contributing

Use English for user-facing documentation, examples, issue descriptions, and pull requests. For an ordinary bug report, include the host platform and architecture, launcher mode, lab profile or image ID, tool name, and the relevant error code. Use a minimal playbook with synthetic values. Report security issues through the private process in the [security policy](SECURITY.md).

## Develop and verify

1. Follow the [quickstart](docs/quickstart.md) from an authorized checkout. Use the versions and lockfile recorded in the repository.
2. Keep Ansible YAML, installed `ansible-doc`, CLI flags, and Runner as the sources of behavior. The MCP layer enforces the supported local scope and exposes the structured result. Use the [design](docs/design.md) and [roadmap](docs/roadmap.md) for changes to supported behavior or across components.
3. Keep test targets disposable and local. Use synthetic fixtures for file bytes, paths, inventories, and signing identities. Store any run output you need to inspect in a temporary directory.
4. Run the [CI-equivalent checks](docs/ci.md) when changing behavior, including the real stdio client tests for affected tools. Include the commands, actual results, and any unverified platforms or scenarios with the change.

To accept a change to an agent-facing workflow, demonstrate that an agent can
complete a representative task on a configured MCP endpoint using only the
short tool descriptions and schemas and the official documentation for the
selected Ansible version, including `ansible-doc` from that environment. Keep
operator permissions and approval requirements explicit. Reuse native Ansible
semantics and a small set of general-purpose tools. Avoid a separate DSL,
mandatory analyzers, duplicated Ansible behavior, and tools for individual
Ansible operations.

For dependency changes, update the source pins and regenerate the hash-locked file using the command in the [release guide](docs/release.md#dependency-updates). Review the updated artifacts, both profile branches, and relevant upstream advisories.

For consequential changes, check the official documentation for the versions in use and compare viable approaches against the behavior, compatibility, installation cost, or performance that matters to the change. Record the evidence and limits in a linked ADR or the design document. Ask an independent reviewer to check the design and actual verification results. Resolve material changes to the user experience or product scope with the owner before implementation. [Example architecture decision](docs/adr-001-mcp-stack.md) · [Example measured comparison](docs/ux-benchmark.md)

GitHub recognizes this file as the repository's contributor guide. [GitHub contributor documentation](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/setting-guidelines-for-repository-contributors)

## Source checkout references

Keep the public source archive documents and examples listed by name in
`MANIFEST.in`. To check a built source archive from the checkout, run
`python -I tests/check_distribution.py --sdist-only /path/to/dist`.

- [Changelog](CHANGELOG.md), [release procedures](docs/release.md), and [third-party notices](docs/third-party-notices.md)
- [Requirements](docs/spec-agent-ansible-runs.md), [design](docs/design.md), and [roadmap](docs/roadmap.md)
- [Acceptance matrix](docs/acceptance.md), [0.3 compatibility matrix](docs/project-compatibility-0.3.md), and [MCP and CLI measurements](docs/ux-benchmark.md)
- [Lab experiments](docs/experiments.md), [recorded observations](docs/observations.json), and [research](docs/research.md)
- [Catalog](examples/environments.json), [role example](examples/project), and [managed Python example](examples/remote-python)
- [Module validation tests](tests/test_modules.py), [lab phase and postcondition tests](tests/test_lab.py), and [approval tests](tests/test_approval.py)
