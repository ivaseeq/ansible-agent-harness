# ADR 003 — Real-target preview for representative check mode

**Proposed · 11 December 2026.** Split the current `--check --diff` flow into a two-stage gate: the container lab validates policy and syntax, a separate preview step gathers live facts from the real target with read-only credentials.

## Context

Today `preview_playbook` runs Ansible `--check --diff` on an **empty disposable target** — a fresh container with no prior state. For the supported `ansible.builtin.copy` with `content`, the prediction is always `changed=1`, which is trivially correct. But the design (decision 3) and spec require check mode to reflect *module behaviour on the current target state*.

When task 2.3 adds real SSH targets with inventory, the empty-container prediction becomes non-representative — it cannot show whether a file already exists, whether a package is already installed, or whether a service is already running. The model needs a truthful preview to decide whether to proceed.

## Problem

- **Container-only preview** is correct for syntax and policy but wrong for state-dependent predictions on real servers.
- **Giving the model direct SSH access** violates the authority boundary — the agent must not hold production credentials.
- **The spec already anticipates this:** «Прогноз использует штатный `--check --diff`. Поддержка зависит от модулей и исходного состояния.»

## Proposed model

Two distinct steps, each with its own authority boundary:

### Step 1: Container gate (existing `validate_playbook` + `preview_playbook` on empty target)

**What it checks:**
- YAML syntax and structure (play, hosts, tasks shape)
- Module argument validity against installed `ansible-doc` documentation
- Lab policy: allowed modules, allowed arguments, path constraints, content limits
- That the playbook produces valid Runner events on the empty container

**Authority:** The container has no network, no secrets, no target state. It can only reveal errors in the playbook itself.

**Outcome:** A revision (SHA-256 of canonical task specs) and a passing syntax/policy check. This step is mandatory — no playbook reaches a real target without passing it.

### Step 2: Real-target preview (new capability, gated by read-only credentials)

**Preconditions:**
- Step 1 must pass (validated revision)
- Operator must configure a **read-only inventory** with a dedicated service account that has:
  - SSH access to the target group
  - No sudo or write privileges
  - `ansible_connection` and `ansible_python_interpreter` pinned by the operator
  - A known host key verified by the harness, not the model
- The model supplies the validated revision (not raw YAML) — the harness maps it to the playbook it already validated

**What it checks:**
- Live `--check --diff` against the actual target state
- Fact gathering (`gather_facts: true` or explicit `setup`) to establish current state
- Module support for check mode on the actual target OS and version
- Connectivity: reachable hosts, valid Python interpreter

**What it does NOT do:**
- Write to the target (forced `--check`, enforced by the read-only account)
- Expose sensitive file contents in diff by default (opt-in `include_diff`, bounded to 4 KiB per entry)
- Change the target in any way

**Authority boundary:**
- The model never sees the credentials — it only supplies the revision and receives the structured preview result
- The read-only account is configured by the operator in the inventory, not passed by the model
- Diff content is redacted by the same rules as the container lab (opt-in, size-bounded)
- The preview step runs in a separate, short-lived Runner process; no state persists between calls

### Combined flow for task 2.3

```
Model writes playbook
  → validate_playbook (container gate: syntax, policy, revision)
  → preview_playbook (container: empty-target prediction, confirms playbook runs)
  → [NEW] preview_target(revision, target_group) (real-target: live facts, state-dependent diff)
  → apply_playbook (container: one write, byte verification)
  → [NEW] apply_target(revision, target_group, approval_token) (real-target: gated write)
```

## Trade-offs

| Aspect | Container-only (current) | Two-stage (proposed) |
|---|---|---|
| Prediction accuracy | Wrong for any non-empty target | Accurate for the actual state |
| Model's ability to decide | Blind — always "will change" | Informed — sees whether change is needed |
| Credential exposure | Zero (no network) | Read-only account, operator-managed |
| Additional infrastructure | None | Operator must maintain read-only inventory + host keys |
| Risk of information leak | None | Diff could expose existing file contents (mitigated by opt-in + size limits) |

## Security considerations

- The read-only account must be **incapable of writing** — enforced by OS permissions, not just Ansible flags
- `--check` is a convention, not a security boundary — the account's lack of write permission is the actual enforcement
- Host key verification must use operator-provided keys, never trust-on-first-use from the model's context
- The preview result must not include raw file contents unless the model explicitly opts in (`include_diff: true`), and even then bounded to 4 KiB per entry

## Open questions for owner decision

1. Should the real-target preview be a separate MCP tool (`preview_target`) or a parameter on the existing `preview_playbook`?
2. Should fact-gathering be automatic (like `gather_facts: true`) or a separate explicit step?
3. Is a read-only SSH account sufficient, or do we need an intermediate proxy that filters Ansible modules server-side?

## References

- [Design §3 — Проверка](design.md)
- [Roadmap §2.3 — SSH-inventory](roadmap.md)
- [Ansible check mode documentation](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html)