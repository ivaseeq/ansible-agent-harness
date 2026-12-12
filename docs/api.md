# MCP API

Connect over stdio with `ansible-harness-stdio`. Initialize the session and call `tools/list` for the live input schemas. Tool arguments are JSON objects. In catalog mode, each lab tool takes a required `profile` in addition to the arguments below. In fixed-image mode, omit `profile`. [Quickstart](quickstart.md) · [MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

## Operator workspace

With `--workspace`, call `run_playbook` with a playbook `entrypoint` and an
optional array of native `args`. The tool runs the files in place with the
operator's configured inventory. `preview: true` selects the check inventory
and adds `--check --diff`. Set `timeout` to a positive number of seconds to
override the Runner job timeout. The result contains the exit code, Runner
status, host recap and up to 256 task outcomes identified by task number and
host. Use
`describe_module` and `search_modules` to query documentation in this
environment. The operator workspace accepts all installed Ansible modules.

## Native project in the catalog

Call `prepare_environment` with a profile name or a Python version, Core
version and collection version mapping. Pass its returned profile to
`run_project`, with `files`, `entrypoint`, `operation` and an optional native
argument array. Use `hosts: lab` for the local disposable target. The catalog
supplies a local inventory containing only `lab` and rejects an `inventory`
field in the project request. Ansible resolves play targets. For a successful
non-informational phase, Harness checks the reported hosts after Runner
returns and rejects any set other than exactly `lab` with
`unexpected_host_outcomes`. The [restricted lab tools](#playbook-input)
check the literal `hosts` field before calling the lab backend.

The operation
can be `preview`, `apply` or `test`. With default arguments, `test` runs check,
apply and repeat on the same target and expects zero changes on repeat.
[Project example](quickstart.md#run-a-role-from-an-ansible-project)

## Execution reports

The top-level request and each executed phase include `requested_operation`
(`preview`, `apply` or `test`) and `effective_mode`. Preflight errors can
leave the mode `unknown`.

| Effective mode | Interpretation |
|---|---|
| `check` | The native invocation enables check mode through a preview or a flag such as `--check` or `-C`. |
| `apply` | The native invocation runs tasks in ordinary execution mode. An idempotent repeat can have zero changes. |
| `informational` | The invocation requests syntax checking, listing, help or version information. |
| `unknown` | There is insufficient evidence to classify the invocation, or the top-level report has phases with different modes. Read the phase modes for a multi-phase test. |

The mode describes the invocation. Ansible allows individual tasks to override
check mode. A task outcome and its `changed` value describe what Ansible
reported, and a file postcondition records independently verified bytes when
available. An ordinary invocation with an empty host selection returns
`no_host_outcomes`. Informational invocations can pass with an empty recap.
[Ansible check mode](https://docs.ansible.com/projects/ansible-core/2.20/playbook_guide/playbooks_checkmode.html)

Native and SSH diagnostics use selected Runner task outcomes and host counters.
A task report identifies the host and a task ordinal and gives an outcome and
a failure category when applicable. `hosts_complete` indicates a complete
recap within the report limits. Before a recap, counters describe observed
events and can undercount changes for censored tasks. `tasks_truncated` and
`hosts_truncated` indicate when a report exceeded its caps.

In operator mode, `include_output: true` includes up to 16 KiB from
`stdout`, `stderr` and `msg` fields in non-censored task results.
`output_truncated` indicates when older output was dropped. Treat this
opt-in output as sensitive. The saved history always omits this output and
any opt-in lab diffs. Default reports omit Runner console text, task names,
task arguments and raw module results. Custom playbook logging and callback
configuration follow the operator's Ansible configuration.
[Runner event interface](https://ansible.readthedocs.io/projects/runner/en/stable/python_interface/)

## Local run history

The launcher stores a redacted run history in SQLite. The default directory
is `${XDG_STATE_HOME:-$HOME/.local/state}/ansible-agent-harness`, scoped to the
workspace, catalog file, or current directory and fixed image. Supply
`--history /absolute/path/runs.sqlite3` to select a database explicitly.
The launcher and history tools only need local state.

| Tool | Arguments | Result |
|---|---|---|
| `list_runs` | Optional `limit` (1–100, default 20) | Most recent run summaries. |
| `get_run` | `run_id` | Current state and saved report, including partial outcomes when available. |
| `get_run_events` | `run_id` | Bounded task outcomes, grouped by phase where applicable. |
| `cancel_run` | `run_id` | Requests cancellation and returns the current state. |
| `reconcile_run` | `run_id` | Records an operator's acknowledgement that execution and target state have been checked after an unknown result. |

`wait_state` tracks the original client request. `execution_state` tracks the
worker. A queued cancellation prevents dispatch. Once work starts, the state
is `cancel_requested` until the worker reports a final result. A confirmed
stop is `canceled`. `timed_out` records a reported timeout and keeps available
outcomes. Cancellation and timeout do not roll back changes or prove that a
remote asynchronous task stopped. A concurrent execution in the same history
scope receives `runner_busy` or `lab_busy`.

If the launcher loses confirmation or reopens a history with an unfinished
run, the state becomes `unknown`. New runs in that scope require reconciliation.
Check any continuing process and the target state before acknowledging the
run. The acknowledgement releases the guard and preserves the recorded
outcomes. It does not resume the operation.

A signed SSH request has a separate durable execution claim. Re-delivering a
completed request returns its saved receipt with `delivery: existing` and the
original `run_id`. A claim without a receipt blocks execution of that request.
A new explicit trusted apply is a separate run with its own `run_id`.
[Approval and execution](approval.md)

## Discovery and environment

| Tool | Arguments | Result |
|---|---|---|
| `list_environments` | `{}`, catalog mode | Configured profile names, expected versions, collections, and whether each profile is prepared in the current session. |
| `prepare_environment` | `profile`, catalog mode | Builds and probes that profile. Returns `profile`, the verified `environment_id`, `python`, `ansible_core`, `ansible_runner`, and `collections`. Repeated successful preparation in the same session reuses the result. |
| `environment_info` | `{}` | Actual versions, additional installed collections, and the restricted lab's `executable_modules` from the selected image. `ansible.builtin` ships with Ansible Core. |
| `search_modules` | Optional `query` (up to 120 characters), `collection` (`namespace.collection`), and `limit` (1–50, default 20). | Case-insensitive substring search of module names and descriptions from installed `ansible-doc`. Returns `modules` with `module` and `description` and a `truncated` flag. Descriptions are capped at 240 characters. |
| `describe_module` | `module` as a fully qualified name, for example `ansible.builtin.copy`. | The installed module's `short_description`, `description`, `options`, and `attributes` where present. The lab reply includes `executable_in_lab` for membership in the restricted toolset's module list. |
| `describe_copy` | `{}` | Installed `ansible.builtin.copy` options plus `allowed_arguments` and `playbook_constraints` for the lab. |

Use installed module documentation for ordinary Ansible playbooks. The
restrictions below apply to the lab's four `*_playbook` tools, available in both
fixed-image and catalog modes. In catalog mode, use `run_project` for ordinary
playbooks. [Ansible `ansible-doc` reference](https://docs.ansible.com/projects/ansible-core/2.20/cli/ansible-doc.html)

## Playbook input

Pass Ansible YAML as a string in `playbook`, or send the equivalent JSON array.
Use one play with `hosts: lab`, `gather_facts: false`, and 1–16 tasks. Each task
uses one fully qualified action from the table. Play and task `name` fields
are optional strings. The YAML loader accepts one document up to 2 MiB with
unique string keys and rejects aliases. The JSON form can omit `gather_facts`.

| Module | Lab arguments and restrictions |
|---|---|
| `ansible.builtin.copy` | Requires `dest`, literal UTF-8 `content` and `mode`. Content is capped at 64 KiB per file and 256 KiB per play. Templated YAML content is rejected. JSON content can contain literal Jinja delimiters. |
| `ansible.builtin.command` | Requires a nonempty string array in `argv`. Optional `chdir` is a string of up to 256 characters. Optional `creates` and `removes` use single filenames under the lab target. The lab disables argument variable expansion. |
| `ansible.builtin.file` | Requires `path`. Optional `state` is `file` (default), `touch` or `absent`. Optional `mode` uses the same values as `copy`. The lab rejects `recurse`. |
| `ansible.builtin.stat` | Requires `path`. Only `path` is passed to the module. The MCP report carries the task outcome. |

A lab filename is a single name of up to 128 characters. Start with an ASCII
letter or digit and use only ASCII letters, digits, dots, underscores and
hyphens. Consecutive dots are rejected. `copy`, `file` and `stat` reject
reserved names such as `ansible.cfg`. A `copy` or `file` task cannot reuse a
filename already used by `copy`, `file` or `stat`, regardless of case.
A later `stat` may inspect an earlier destination. Allowed modes are the
strings `"0600"`, `"0640"` and `"0644"`. Quote them in YAML.

Validation checks argument names against installed module documentation.
The lab builds tasks from the fields in the table, so additional documented
options may pass validation and still be dropped. Modules outside the table,
including `shell`, `raw` and `script`, are rejected by the restricted tools.
[Validator](../ansible_agent_harness/schema.py#L303-L439) ·
[Task construction](../ansible_agent_harness/lab.py#L183-L237)

[Example YAML](../examples/copy.yml) · [Equivalent JSON](../examples/copy.json)

## Validation and run tools

| Tool | Operation | Passing result |
|---|---|---|
| `validate_playbook` | Parses and validates input against installed module documentation and lab restrictions. | `status: valid` and `revision`. |
| `preview_playbook` | Runs Ansible `--check --diff` and checks that the target directory is empty after the run. Optional `include_diff` defaults to `false`. | One `check` phase with a passing `absent` postcondition. |
| `apply_playbook` | Runs the validated tasks once on a fresh target and checks the applicable filesystem postconditions. | One `apply` phase with a passing `exact` postcondition. |
| `test_playbook` | Tests idempotency with check, apply, and a real second run on the same target. | `check`, `apply`, and `repeat` phases. The repeat checks the applicable postconditions again. |

The lab requires a successful outcome for every task. Validation alone can
succeed for tasks that are later skipped.
[Phase checks](../ansible_agent_harness/lab.py#L122-L155)

For check mode, `absent` labels the empty-directory postcondition. For apply
and repeat, `exact` labels the checks applicable to each task.
`copy` verifies a regular file with the exact bytes and mode. `file` checks
that an existing result is a regular file, checks the mode if requested,
and permits a missing result for `state: absent`. `command` and `stat` add
no per-task filesystem postcondition.
[Filesystem checks](../ansible_agent_harness/lab.py#L248-L283)

Read tool data from `structuredContent`. Worker results also include a JSON text copy for older clients. Discovery success is `status: ok`, validation success is `status: valid`, and run success is `status: passed`. Worker replies include `environment_id`, a full local Docker image ID. Catalog errors can occur before an image is available.

A restricted lab run reports `run_id`, `revision`, and `phases`. The revision hashes the normalized task specifications in task order. Equivalent accepted YAML and JSON yield the same revision. Each executed phase reports `status`, the Runner return code `rc` when available, the `lab` host counters, task outcomes, error codes, and a filesystem `postcondition`. Task labels are deterministic identifiers such as `copy-1`. A failure stops subsequent phases. A zero return code alone is insufficient to pass.

The default run report omits file contents and destination names. When expressly requested, a preview can return up to four entries per task from Ansible's available diff. String values in `before` and `after` are bounded to 4,096 characters each. Check mode predicts the changes on the current lab target. Module support and the input type affect the available diff. [Ansible check and diff mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html)

## Errors and retries

An unregistered tool name returns JSON-RPC error `-32602` with the message `Unknown tool` in either mode. This check precedes catalog profile validation. A well-formed `tools/call` for a registered tool with invalid input fields returns an MCP result with `isError: true` and an `errors[]` entry with a machine-readable `code`. Input errors can also include an input `path`, a `message`, and a `suggestion`. Malformed protocol requests are reported separately as JSON-RPC errors. [MCP error handling](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#error-handling)

| Code or phase status | What to check |
|---|---|
| `invalid_tool_arguments`, `invalid_module_name` | Use the live schema, a fully qualified module name, and the fields allowed in the current mode. |
| `module_documentation_unavailable` | Confirm the module name and the collection installed in the selected image. |
| `invalid_yaml`, `invalid_playbook`, `unsupported_play_field`, `invalid_name`, `invalid_hosts`, `invalid_gather_facts`, `invalid_tasks`, `invalid_task`, `invalid_arguments` | Check the playbook's shape and use the accepted play and task fields. |
| `unknown_argument`, `unsupported_argument`, `missing_argument` | Check installed options with `describe_module` and the restricted lab argument list above. Unknown argument errors can suggest a spelling. `describe_copy` includes the lab's specific constraints for `copy`. |
| `module_not_executable_in_lab` | Check the restricted module list above. Use `run_project` in catalog mode for ordinary playbooks. |
| `invalid_destination`, `reserved_destination`, `duplicate_destination`, `invalid_content`, `unsupported_template`, `invalid_utf8`, `content_too_large`, `total_content_too_large`, `invalid_mode`, `invalid_argument_type`, `invalid_argument_value` | Check the restricted lab arguments and limits above. |
| `unknown_environment_profile`, `environment_not_prepared` | List the profiles and prepare one before using it. |
| `environment_build_failed`, `environment_build_timeout`, `environment_probe_failed`, `environment_version_mismatch`, `environment_unavailable` | Check the local Docker connection, trusted build context, and pinned image inputs. Reconnect and prepare again if a cached image was removed. |
| `lab_busy` | Wait for the active lab operation to finish and retry. |
| `unexpected_change_count` | In the restricted lab, `check` and `apply` require one reported change per task, and `repeat` requires zero. A read-only `stat` task reporting `changed=0` fails `check` or `apply` even when Ansible succeeds with `rc=0`. The source checkout covers this in `tests/test_lab.py:125`. |
| Run `failed`, phase `failed`, `timeout` or `canceled` | Inspect the phase outcomes and postcondition. A phase can fail on Runner execution, missing or unexpected events, or a mismatch in actual files, bytes, or mode. |
| `internal_error`, `lab_io` | Check the local launcher and environment. If the error persists, report a sanitized reproduction with the profile or image ID and error code. |

A canceled catalog preparation can continue in the same session. Use the run history to check an execution after the client stops waiting. A new disposable run starts with its own empty target.
