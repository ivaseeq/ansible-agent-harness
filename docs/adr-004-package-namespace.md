# ADR 004 — Package namespace: `harness` vs `ansible_agent_harness`

**Proposed · 11 December 2026.** Rename the top-level Python module from `harness` to `ansible_agent_harness` before publication. The generic name occupies a global namespace and will conflict in any environment that has another package called `harness`.

## Context

The project's distribution package is already well-named: `ansible-agent-harness` on PyPI. The entry points are namespaced: `ansible-harness`, `ansible-harness-stdio`, `ansible-harness-approval`. But the top-level Python module is simply `harness` — a single generic English word.

This matters because:
- Python has a flat global namespace for top-level modules. Any other package that also uses `harness` as its top-level module will conflict.
- `harness` is a common word in testing and CI tooling — the probability of conflict is non-trivial.
- The project is pre-publication (0.1.0), so the cost of renaming is lowest now.
- Once published and depended upon, renaming becomes a breaking change.

## Current state

| Artefact | Current name | Already namespaced? |
|---|---|---|
| PyPI distribution | `ansible-agent-harness` | Yes |
| Top-level Python module | `harness` | **No** — generic |
| CLI entry points | `ansible-harness`, `ansible-harness-stdio`, `ansible-harness-approval` | Yes |
| Docker image tag | `ansible-agent-harness:local` | Yes |
| Git repository | `ansible-agent-harness` | Yes |

## Proposed change

Rename `harness/` → `ansible_agent_harness/` and update all references.

### Impact assessment

| Component | Files affected | Change |
|---|---|---|
| **Python source** | 6 files in `harness/` | `from harness.X` → `from ansible_agent_harness.X` (0 changes needed — intra-package imports can stay relative) |
| **Tests** | 9 test files | `from harness import X` → `from ansible_agent_harness import X`; `patch("harness.schema...")` → `patch("ansible_agent_harness.schema...")` |
| **pyproject.toml** | 1 file | `packages = ["harness"]` → `packages = ["ansible_agent_harness"]`; 3 script entry points updated |
| **Dockerfile** | 1 file | `COPY harness harness` → `COPY ansible_agent_harness ansible_agent_harness` (2 occurrences: current + compat stages) |
| **CI workflow** | 1 file | `ruff check harness tests` → `ruff check ansible_agent_harness tests` |
| **Documentation** | 2–3 files | ADR-001 references `../harness/lab.py` etc.; no user-facing docs import the module directly |

### Files requiring changes (full inventory)

**Source imports (relative — no change needed):**
- `harness/schema.py`: `from harness.playbook import load_playbook`
- `harness/profiles.py`: `from harness.client import ...`
- `harness/server.py`: `from harness.lab import ...`
- `harness/client.py`: `from harness.profiles import run_catalog`
- `harness/approval.py`: `from harness.playbook import ...`

These can be converted to relative imports (`from .playbook import ...`) as part of the rename — cleaner and avoids the namespace question entirely.

**Test imports (absolute — must change):**
- `tests/test_server.py`: `from harness import server`
- `tests/test_approval.py`: `from harness import approval`
- `tests/test_schema.py`: `from harness.schema import ...` + `patch("harness.schema...")`
- `tests/test_discovery.py`: `from harness.client import session`
- `tests/test_stdio.py`: `from harness.client import session, docker_command, docker_local`
- `tests/test_lab.py`: `from harness.lab import _PhaseEvents, run_lab`
- `tests/test_profiles.py`: likely imports from harness
- `tests/test_ci_stdio.py`: likely imports from harness

**Configuration:**
- `pyproject.toml`: `packages`, 3 `[project.scripts]` entries
- `Dockerfile`: 2 `COPY harness harness` lines
- `.github/workflows/ci.yml`: `ruff check harness tests`

**Documentation (code references, not user-facing):**
- `docs/adr-001-mcp-stack.md`: references `../harness/lab.py`, `../harness/schema.py`, `../harness/server.py`, `../harness/client.py`, `../harness/profiles.py`
- `docs/adr-002-local-component-precedents.md`: may reference harness files
- `docs/audit/source-notice-bundle.md`: references `harness` directory

### Cost estimate

| Category | Effort |
|---|---|
| Rename directory | 1 `git mv` |
| Update internal imports (6 files) | ~12 lines, mechanical |
| Update test imports (9 files) | ~18 lines, mechanical |
| Update pyproject.toml | 4 lines |
| Update Dockerfile | 2 lines |
| Update CI workflow | 1 line |
| Update docs (3 files) | ~5 path references |
| Run full test suite to verify | ~2 min |
| **Total** | **~30 min, low risk** |

## Decision criteria

| Factor | `harness` (keep) | `ansible_agent_harness` (rename) |
|---|---|---|
| Conflict risk | High — generic word, flat Python namespace | Low — unique, matches distribution name |
| Import ergonomics | Short: `from harness.client import session` | Verbose: `from ansible_agent_harness.client import session` |
| Consistency | Inconsistent: package is namespaced, module is not | Consistent: all layers use the same namespace |
| Migration cost now | Zero | ~30 min |
| Migration cost post-publication | Breaking change for all dependents | N/A |

## Recommendation

**Rename to `ansible_agent_harness` before the first public release.** The 30-minute cost is negligible compared to the permanent namespace collision risk. The verbosity of imports is an acceptable trade-off — test files already use fully qualified paths, and the entry points (`ansible-harness-stdio`) are unchanged.

### If the owner prefers to keep `harness`

At minimum, convert all intra-package imports to relative form (`from .playbook import ...`) so the module can be renamed later without touching internal imports. This is a 5-minute change with no downside.

## References

- [Python packaging namespace guidance](https://packaging.python.org/en/latest/discussions/distribution-package-vs-import-package/)
- [pyproject.toml](../pyproject.toml)
- [Dockerfile](../Dockerfile)