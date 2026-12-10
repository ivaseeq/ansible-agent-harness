# Changelog

## Unreleased

- Add a local stdio MCP lab with environment selection, installed module search and documentation, and argument validation for native Ansible playbooks.
- Rehearse literal file copies with standard check and diff mode, a single apply, or a separate idempotency test. Verify the resulting bytes and file modes.
- Add pinned `current` and `compat` environments and exercise them through an installed MCP client.
- Add a separate operator CLI for retesting and recording signed approval decisions in a local ledger.
- Add GitHub CI, release rehearsal, and English documentation for users and contributors.
- Return JSON-RPC `-32602` for unregistered MCP tools. Clients should handle this as a protocol error.
- Check the installed stdio launcher on host CPython 3.12 and 3.13, and verify license metadata and text in the wheel and source archive.

The public interface for versioning is defined in the [release guide](docs/release.md#versioning).
