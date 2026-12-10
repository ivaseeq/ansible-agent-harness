# Contributing

Use English for user-facing documentation, examples, issue descriptions, and pull requests. For an ordinary bug report, include the host platform and architecture, launcher mode, lab profile or image ID, tool name, and the relevant error code. Use a minimal playbook with synthetic values. Report security issues through the private process in the [security policy](SECURITY.md).

## Develop and verify

1. Follow the [quickstart](docs/quickstart.md) from an authorized checkout. Use the versions and lockfile recorded in the repository.
2. Keep Ansible YAML, installed `ansible-doc`, CLI flags, and Runner as the sources of behavior. The MCP layer enforces the supported local scope and exposes the structured result. Use [the existing OpenSpec change](openspec/changes/design-agent-ansible-harness/) for changes to supported behavior or across components.
3. Keep test targets disposable and local. Use synthetic fixtures for file bytes, paths, inventories, and signing identities. Store any run output you need to inspect in a temporary directory.
4. Run the [CI-equivalent checks](docs/ci.md) when changing behavior, including the real stdio client tests for affected tools. Include the commands, actual results, and any unverified platforms or scenarios with the change.

For dependency changes, update the source pins and regenerate the hash-locked file using the command in the [release guide](docs/release.md#dependency-updates). Review the updated artifacts, both profile branches, and relevant upstream advisories.

For consequential changes, check the official documentation for the versions in use and compare viable approaches against the behavior, compatibility, installation cost, or performance that matters to the change. Record the evidence and limits in OpenSpec or a linked ADR. Ask an independent reviewer to check the design and actual verification results. Resolve material changes to the user experience or product scope with the owner before implementation. [Example architecture decision](docs/adr-001-mcp-stack.md) · [Example measured comparison](docs/ux-benchmark.md)

GitHub recognizes this file as the repository's contributor guide. [GitHub contributor documentation](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/setting-guidelines-for-repository-contributors)
