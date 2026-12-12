# Implementation roadmap

## 0.1.4 — local lab and operator workflow

- The installed stdio launcher offers native Ansible documentation, literal file
  validation, isolated preview and byte verification. The catalog prepares
  exact Python, Ansible and collection combinations.
- Native operator and catalog SSH runs use ordinary Ansible projects and
  arguments. The SSH workflow supports literal logins, FQDN inventory names,
  separate preview and apply identities, and signed approval over a pinned
  project and environment.
- Distribution checks cover the installed package, source archive, native
  runtime and notices. Public distribution and protected CI approval remain
  separate release decisions.

[Quickstart](quickstart.md) · [Release and verification](release.md) · [Notices](third-party-notices.md)

## 0.2 — execution reports and recovery

- Report the requested operation and native invocation mode for each run
  and phase. Capture bounded per-host and per-task outcomes through Runner.
- Keep raw Runner output out of default responses and durable history.
  Offer bounded, explicit output in the operator workspace.
- Record execution and client wait states in a local SQLite history. Keep
  partial outcomes, require reconciliation after an unknown outcome, and
  return signed receipts without repeating the original execution.
- Verify the 26 scenarios on the candidate revision with an installed
  wheel, isolated targets, and independent review.

[Acceptance matrix](acceptance.md#02-run-acceptance) · [API](api.md)

## 0.3 — Ansible compatibility

- Exercise roles, handlers, templates, inventory variables, Vault, and dynamic
  inventory with representative existing repositories.
- Resolve project requirements through Ansible Galaxy and record the resulting
  environment. Expand snapshots to handle binary files and selected exclusions.
- Verify compatibility for limits, tags, extra vars, check and diff. Evaluate
  native ad hoc execution and remove redundant validation where safe.

## 0.4 — agent workflow

- Add filtered host outcomes, actionable compatibility diagnostics, and
  reusable prepared environments across sessions.
- Compare the complete MCP and CLI workflows on time and success rate.
  Measure context and token usage in an agreed benchmark.

## 0.5 — optional team server

- Add users and roles, a project and inventory registry, references to
  protected credentials, job queues, scheduling, approval and audit history.
- Use the same execution and approval contracts as the standalone launcher.
  Keep installation and local operation independent of the team service.

## 0.6 — team administration

- Add a web interface for configuring projects, inventory, environments and
  schedules. Expose running and historical outcomes through the team API.

## 1.0 — stable distribution

- Confirm API compatibility, migrations, backup and recovery. Complete the
  independent architecture, security, and licensing reviews for the specific
  artifacts proposed for release.
