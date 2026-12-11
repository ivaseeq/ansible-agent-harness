# MCP API

Connect over stdio with `ansible-harness-stdio`. Initialize the session and call `tools/list` for the live input schemas. Tool arguments are JSON objects. In catalog mode, each lab tool takes a required `profile` in addition to the arguments below. In fixed-image mode, omit `profile`. [Quickstart](quickstart.md) · [MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

## Operator workspace

With `--workspace`, call `run_playbook` with a playbook `entrypoint` and an
optional array of native `args`. The tool runs the files in place with the
operator's configured inventory. `preview: true` selects the check inventory
and adds `--check --diff`. `include_output: true` returns the last 64 KiB of
native output. By default, the result contains the exit code, Runner status,
host recap and up to 256 task outcomes identified by task number and host.
A run with no host outcomes fails. Informational options such as
`--list-hosts` and `--syntax-check` return the native exit status. Use
`describe_module` and `search_modules` to query documentation in this
environment. The operator workspace accepts all installed Ansible modules.

## Native project in the catalog

Call `prepare_environment` with a profile name or a Python version, Core
version and collection version mapping. Pass its returned profile to
`run_project`, with `files`, `entrypoint`, `operation` and an optional native
argument array. The operation can be `preview`, `apply` or `test`. The latter
expects a clean repeat after applying on the same disposable target.
[Project example](quickstart.md#run-a-role-from-an-ansible-project)

## Discovery and environment

| Tool | Arguments | Result |
|---|---|---|
| `list_environments` | `{}`, catalog mode | Configured profile names, expected versions, collections, and whether each profile is prepared in the current session. |
| `prepare_environment` | `profile`, catalog mode | Builds and probes that profile. Returns `profile`, the verified `environment_id`, `python`, `ansible_core`, `ansible_runner`, and `collections`. Repeated successful preparation in the same session reuses the result. |
| `environment_info` | `{}` | Actual versions and additional installed collections from the selected image. `ansible.builtin` ships with Ansible Core. |
| `search_modules` | Optional `query` (up to 120 characters), `collection` (`namespace.collection`), and `limit` (1–50, default 20). | Case-insensitive substring search of module names and descriptions from installed `ansible-doc`. Returns `modules` with `module` and `description` and a `truncated` flag. Descriptions are capped at 240 characters. |
| `describe_module` | `module` as a fully qualified name, for example `ansible.builtin.copy`. | The installed module's `short_description`, `description`, `options`, and `attributes` where present. |
| `describe_copy` | `{}` | Installed `ansible.builtin.copy` options plus `allowed_arguments` and `playbook_constraints` for the lab. |

Installed documentation describes all available module capabilities. Execution is limited to the input below. [Ansible `ansible-doc` reference](https://docs.ansible.com/projects/ansible-core/2.20/cli/ansible-doc.html)

## Playbook input

Pass ordinary Ansible YAML as a string in `playbook`. A JSON array representing the same play is also accepted. Use one play with `hosts: lab`, `gather_facts: false`, and 1–16 tasks. Each task contains one `ansible.builtin.copy` action. Play and task `name` fields are optional strings. The YAML loader accepts one document with unique string keys, up to 2 MiB. YAML aliases and templated `content` are rejected. The JSON form supports literal Jinja delimiters in file content and can omit `gather_facts`.

| Required argument | Accepted value |
|---|---|
| `dest` | A single filename of up to 128 characters. Start with an ASCII letter or digit and use only ASCII letters, digits, dots, underscores, and hyphens. The lab rejects consecutive dots, reserved names such as `ansible.cfg`, and duplicate destinations regardless of case. |
| `content` | A literal UTF-8 string, up to 64 KiB per file and 256 KiB for the play. |
| `mode` | One of the strings `"0600"`, `"0640"`, or `"0644"`. Quote it in YAML. |

[Example YAML](../examples/copy.yml) · [Equivalent JSON](../examples/copy.json)

## Validation and run tools

| Tool | Operation | Passing result |
|---|---|---|
| `validate_playbook` | Parses and validates input against installed module documentation and lab restrictions. | `status: valid` and `revision`. |
| `preview_playbook` | Runs Ansible `--check --diff` on an empty target and verifies it stayed empty. Optional `include_diff` defaults to `false`. | One `check` phase with a passing `absent` postcondition. |
| `apply_playbook` | Runs the file tasks once on a fresh target and verifies the actual bytes and modes. | One `apply` phase with a passing `exact` postcondition. |
| `test_playbook` | Tests idempotency with preview, apply, and a real second run on the same target. | `check`, `apply`, and `repeat` phases. The repeat reports zero changes and verifies the same files again. |

Read tool data from `structuredContent`. Worker results also include a JSON text copy for older clients. Discovery success is `status: ok`, validation success is `status: valid`, and run success is `status: passed`. Worker replies include `environment_id`, a full local Docker image ID. Catalog errors can occur before an image is available.

A run reports `run_id`, `revision`, and `phases`. The revision hashes the normalized file specifications in task order. Equivalent accepted YAML and JSON yield the same revision. Each executed phase reports `status`, the Runner return code `rc` when available, the `lab` host counters, task outcomes, error codes, and a filesystem `postcondition`. Task labels are deterministic identifiers such as `copy-1`. A failure stops subsequent phases. A zero return code alone is insufficient to pass.

The default run report omits file contents and destination names. When expressly requested, a preview can return up to four entries per task from Ansible's available diff. String values in `before` and `after` are bounded to 4,096 characters each. Check mode predicts the changes on the current lab target. Module support and the input type affect the available diff. [Ansible check and diff mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html)

## Errors and retries

An unregistered tool name returns JSON-RPC error `-32602` with the message `Unknown tool` in either mode. This check precedes catalog profile validation. A well-formed `tools/call` for a registered tool with invalid input fields returns an MCP result with `isError: true` and an `errors[]` entry with a machine-readable `code`. Input errors can also include an input `path`, a `message`, and a `suggestion`. Malformed protocol requests are reported separately as JSON-RPC errors. [MCP error handling](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#error-handling)

| Code or phase status | What to check |
|---|---|
| `invalid_tool_arguments`, `invalid_module_name` | Use the live schema, a fully qualified module name, and the fields allowed in the current mode. |
| `module_documentation_unavailable` | Confirm the module name and the collection installed in the selected image. |
| `invalid_yaml`, `invalid_playbook`, `unsupported_play_field`, `invalid_name`, `invalid_hosts`, `invalid_gather_facts`, `invalid_tasks`, `invalid_task`, `invalid_arguments` | Check the playbook's shape and use the accepted play and task fields. |
| `unknown_argument`, `unsupported_argument`, `missing_argument` | Check the installed options and the lab argument list with `describe_copy`. Unknown argument errors can suggest a spelling. A documented argument can still fall outside the lab scope. |
| `invalid_destination`, `reserved_destination`, `duplicate_destination`, `invalid_content`, `unsupported_template`, `invalid_utf8`, `content_too_large`, `total_content_too_large`, `invalid_mode` | Check the value and the limits in the playbook input table. |
| `unknown_environment_profile`, `environment_not_prepared` | List the profiles and prepare one before using it. |
| `environment_build_failed`, `environment_build_timeout`, `environment_probe_failed`, `environment_version_mismatch`, `environment_unavailable` | Check the local Docker connection, trusted build context, and pinned image inputs. Reconnect and prepare again if a cached image was removed. |
| `lab_busy` | Wait for the active lab operation to finish and retry. |
| Run `failed`, phase `failed`, `timeout` or `canceled` | Inspect the phase outcomes and postcondition. A phase can fail on Runner execution, missing or unexpected events, or a mismatch in actual files, bytes, or mode. |
| `internal_error`, `lab_io` | Check the local launcher and environment. If the error persists, report a sanitized reproduction with the profile or image ID and error code. |

An MCP client cancellation can end waiting before the Runner stops. With a fixed-image session, further calls can receive `lab_busy` until the active work finishes or times out. In catalog mode, a canceled preparation can continue in the same session. Once the service is available, a new run gets a new `run_id` and its own empty target.
