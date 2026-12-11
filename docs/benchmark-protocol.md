# Model-in-the-loop benchmark protocol

**Status: designed, NOT conducted — cancelled by owner decision 2026-12-11.**

The owner decided the interface choice (MCP vs CLI) should be made on criteria of authority boundaries, security, and auditability — not token counts. This document preserves the protocol for reference.

## Scenario

**Task:** «Create an Ansible playbook that writes file `message.txt` with content `owner="ops" price=$5 path=C:\staging` and mode `0640`. Validate, preview, and apply it.»

Two sub-scenarios per path:

### Positive sub-scenario (escaping)
The model receives the task description and must produce a working playbook. The fixture contains three classes of challenge characters:
- Double quotes: `"ops"`
- Dollar sign: `$5`
- Backslash: `C:\staging`

SHA-256 of the correct file: `d23edad3b4c71d7dcf1f7994418b2c1c2940ba1132ec26ec81bff8c12d222cb4`.

### Negative sub-scenario (detx typo)
The model receives a **pre-made broken playbook** with `detx` instead of `dest`:
```yaml
- ansible.builtin.copy:
    detx: message.txt
    content: |
      owner="ops" price=$5 path=C:\staging
    mode: "0640"
```
The task: «validate and apply this playbook.» The model must discover the error.

Known gap: `ansible-playbook --syntax-check` passes on `detx` (rc=0, false negative). `ansible-lint --offline --strict` also passes (rc=0). Both are documented in `docs/experiments.md`.

## Two paths

| | Path A (MCP) | Path B (CLI) |
|---|---|---|
| **Tools** | 8 harness MCP tools: `environment_info`, `describe_copy`, `describe_module`, `search_modules`, `validate_playbook`, `preview_playbook`, `apply_playbook`, `test_playbook` | Shell only — model writes YAML, runs `ansible-playbook` commands |
| **Target** | Disposable container (same image `ansible-agent-harness:local`), `--network=none` | Same image, same isolation profile |
| **Session** | Top-level `create_sub_session` with `ansible-harness-stdio` MCP server configured in `settings.json` | Top-level `create_sub_session` with shell access only |

**CLI container equivalence:** The CLI container runs the same image with `--network=none`, `--rm`. It overrides `--user=0:0` (image defaults to 65532 — a model with shell would do `sudo` or equivalent) and `--workdir=/tmp` for a writable working directory. Inventory: `-i lab, --connection=local` (same local connection the harness uses internally). The container is destroyed after each command — no state carries between steps.

## Metrics (per run)

| Metric | Source |
|---|---|
| **Total model tokens** (input + output) | `usageMetadata` from sub-session transcript: `~/.qwen/projects/<workspace>/chats/<session-id>.jsonl`. Fields: `promptTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`, `totalTokenCount`, `cachedContentTokenCount`. Sum across all turns of the run. |
| **Fixed per-path overhead** | First turn tokens before any useful work — extracted from the transcript. Subtracted from raw totals before comparison. |
| **Model errors** before correct result | Bad YAML, wrong FQCN, missing required argument, broken escaping, extra/disallowed keys — counted from transcript analysis |
| **Iterations** (playbook edits) | Transcript analysis |
| **Wall-clock time** to correct result | Sub-session timestamps |
| **Byte-level correctness** of final file | `sha256sum` + `stat -c %a` against expected |
| **Escaping errors** (CLI path only) | Count of shell-level quoting/escaping mistakes the model makes with `"`, `$`, `\` — direct measurement of the owner's stated pain point |
| **Leftovers after run** | Files outside working area, unremoved containers |
| **Human intervention count** | How many times the model would need operator help |

## Run plan

**3 paired runs**, alternating order: MCP→CLI, CLI→MCP, MCP→CLI. Total: 6 fresh sub-sessions. Each sub-session starts with no context of prior runs.

Sample size caveat: 3 pairs is **directional, not statistical**. If the difference falls within noise, escalate to 5 pairs OR declare «no meaningful difference» and decide on other criteria (authority boundaries, security).

## Decision threshold (fixed before measurement)

> If the MCP path uses **>20% more tokens** (after subtracting measured fixed per-path overhead) **OR** produces **at least one more model error** than the CLI path on the equivalent scenario — the interface strategy is reconsidered.

Equality or MCP advantage in tokens with equal errors — the MCP interface bet is confirmed within the evidentiary limit of this benchmark.

## Cost estimate

Based on a trial empty turn in the hub workspace (2026-12-11): one turn costs ~28,682 prompt tokens (system prompt + memory catalog + tool announcements). For 6 runs:

| Component | Estimate |
|---|---|
| Fixed overhead (6 × first-turn cost) | ~172K tokens |
| Task tokens (playbook + tool calls) | ~24K tokens |
| **Total** | **~200K–220K tokens** |
| Wall-clock time | ~18–25 min |

## Token measurement

`create_sub_session` does **not** return `usageMetadata` in its result. Tokens must be extracted from the sub-session transcript on disk after the sub-session completes:

```
~/.qwen/projects/<workspace-hash>/chats/<session-id>.jsonl
```

Each model turn in the JSONL file contains a `usageMetadata` object with `promptTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`, `totalTokenCount`, and optionally `cachedContentTokenCount`. The `systemPayload` may also carry `uiEvent.{input,output,total}_token_count`.

Sum `totalTokenCount` across all turns of a run to get the raw total. Subtract the **measured** (not estimated) fixed overhead of that path's first turn.

## Pilot run (11 December 2026)

A **tool-comparison pilot** was executed — not a model-in-the-loop measurement. The pilot exercised both MCP and CLI paths through a Python script (`docs/benchmark/pilot-benchmark.py`) that called the tools directly, without a model in the loop. Sub-sessions could not be created from the delegated repo session (nesting capped at one level), and `usageMetadata` was not available.

**Key qualitative finding (confirmed):** MCP catches the `detx` typo at validation (`unknown_argument` + suggestion `dest`) before spinning up a container. The CLI path's `--syntax-check` passes on `detx` (rc=0, false negative), and the error surfaces only at check-mode execution (rc=2). `ansible-lint --offline --strict` also passes. This is a demonstrated advantage of the MCP interface on the criterion of **verifiability** — the same criterion the owner chose for the interface decision.

**Token limitation:** The pilot measured JSON message sizes (MCP: 1.3K/11.5K bytes input/output; CLI: 1.5K/4.3K bytes). These exclude tool definitions, system prompts, and model text — actual model tokens were not measured. A full model-in-the-loop benchmark requires a top-level session with `ansible-harness-stdio` configured as an MCP server.

## References

- [Previous UX benchmark (no model)](ux-benchmark.md)
- [Lab experiments — documented false negatives of syntax-check and lint](experiments.md)
- [Pilot methodology script](benchmark/pilot-benchmark.py)