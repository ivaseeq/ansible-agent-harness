# Changelog

## 0.2.0

- Report the requested operation and effective Ansible mode across playbook execution paths.
- Return bounded diagnostic outcomes by host and task. Keep opt-in output and diffs out of run history.
- Save execution state in SQLite, expose history and cancellation over MCP, and recover signed SSH receipts after launcher restart.

## 0.1.4

- Pass operator SSH logins through the selected OpenSSH client and support FQDNs as inventory host names in trusted and signed runs.

## 0.1.3

- Accept dotted SSH logins for operator inventory targets.

## 0.1.2

- Add an optional Ansible role for per-project Python dependencies on SSH nodes, with check-mode reporting, private generations, pip mirror support and atomic activation.

## 0.1.1

- Prepare a catalog environment and run the same image and project snapshot on an operator SSH inventory through stdio. Preview and apply support native flags, isolated SSH identities, inventory groups and optional signed approval.
- Import a pinned local SSH-capable image into the catalog and begin with an empty target configuration.

## Previous changes

- Add a local stdio MCP lab with environment selection, installed module search and documentation, and argument validation for native Ansible playbooks.
- Rehearse literal file copies with standard check and diff mode, a single apply, or a separate idempotency test. Verify the resulting bytes and file modes.
- Add pinned `current` and `compat` environments and exercise them through an installed MCP client.
- Add a separate operator CLI for retesting and recording signed approval decisions in a local ledger.
- Add GitHub CI, release rehearsal, and English documentation for users and contributors.
- Return JSON-RPC `-32602` for unregistered MCP tools. Clients should handle this as a protocol error.
- Check the installed stdio launcher on host CPython 3.12 and 3.13, and verify license metadata and text in the wheel and source archive.

The public interface for versioning is defined in the [release guide](docs/release.md#versioning).
