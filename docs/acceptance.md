# Local lab acceptance

This matrix maps spec scenarios to automated tests. The lab records document the test runs already completed. [Requirements](spec-agent-ansible-runs.md) · [Lab records](experiments.md)

## End-to-end scenarios

The MCP SDK client connects over stdio. The lab runs file operations with Ansible Runner inside a disposable Docker container and reads documentation from the installed `ansible-doc`.

| Scenario | Acceptance criterion | Automated check |
|---|---|---|
| Connect with a local image ID | The installed launcher responds to `initialize` and `tools/list`. The client sees the documented lab tools and input schemas. Tool results identify the environment. | [test_stdio.py](../tests/test_stdio.py) |
| Module discovery | `search_modules` returns the module name and summary, applies the collection filter and result limit, and reports truncation. For the query `file` with `limit=1`, the exact name ranks ahead of matches in descriptions. A query with no matches returns an empty list. | [test_discovery.py](../tests/test_discovery.py) |
| MCP output schemas | In catalog mode, the schemas from `tools/list` validate against the JSON Schema metaschema. Structured argument errors and errors before profile preparation conform to the declared output schema. | [test_profiles.py](../tests/test_profiles.py) |
| MCP protocol errors | An unregistered tool name returns JSON-RPC `-32602` in fixed-image and catalog modes, including a catalog request without a profile. Invalid arguments to a registered tool return `isError`. The client can make another call in the same session. | [test_discovery.py](../tests/test_discovery.py) · [test_profiles.py](../tests/test_profiles.py) |
| Exact documentation | Looking up a discovered fully qualified module name returns documentation from the same image. `describe_copy` shows native options and lab constraints. Malformed and missing module names produce distinct errors without echoing the original input. | [test_discovery.py](../tests/test_discovery.py) · [test_stdio.py](../tests/test_stdio.py) |
| Static validation | Valid input yields a SHA-256 revision. The misspelled `detx` identifies the task path and suggests `dest`. An extra option, invalid mode, path outside the target directory, or incorrect group is rejected before a run ID or phases appear. Equivalent supported tasks in Ansible YAML and JSON yield the same revision. | [test_stdio.py](../tests/test_stdio.py) · [test_profiles.py](../tests/test_profiles.py) · [test_schema.py](../tests/test_schema.py) |
| Execution scope | `describe_module` can display `ansible.builtin.command` documentation. Calling that module as an MCP tool or requesting it in a playbook is rejected. The private fixture marker is absent from the response and stderr. | [test_discovery.py](../tests/test_discovery.py) |
| Interactive preview | `preview_playbook` uses Ansible's native `--check --diff`. The result includes a `check` phase and a postcondition confirming the target stayed empty. With `include_diff: true`, the client receives the available `after` content. | [test_profiles.py](../tests/test_profiles.py) |
| One-time file write | `apply_playbook` returns a single `apply` phase and confirms the exact bytes and mode. The response omits the original file content. | [test_profiles.py](../tests/test_profiles.py) |
| Explicit idempotency test | `test_playbook` returns `check`, `apply`, and `repeat` with `changed` values of `1`, `1`, and `0`. The report identifies the task and host in each phase. File checks confirm absence after preview and the exact bytes and mode after apply and repeat. | [test_stdio.py](../tests/test_stdio.py) |
| Clean targets and privacy | Two requests for the same playbook receive different `run_id` values, the same revision, and clean targets. The byte check covers literal UTF-8, NUL, CRLF, and Jinja syntax. The test file name and content are absent from the default structured result, text response, and stderr. | [test_stdio.py](../tests/test_stdio.py) |
| Environment selection and preparation | MCP lists profiles, rejects unknown names and premature calls, builds both documented Python and Ansible combinations, and verifies the installed versions. The compatibility profile can discover and describe `ansible.posix.synchronize`. Both environments run the file fixture with different image IDs and the same YAML revision. A failed build and an incorrect expected version produce distinct errors. A prepared profile stays available after a failure. | [test_profiles.py](../tests/test_profiles.py) |
| Explicit handoff for a local approval record | The CLI repeats the MCP test and binds the bundle, target snapshot, and image to a signable request. It rejects a foreign key, a modified bundle, and an invalid playbook. Exact replay returns the original registration. | [test_ci_stdio.py](../tests/test_ci_stdio.py) |

## Failure tests with controlled inputs

| Scenario | Acceptance criterion | Automated check |
|---|---|---|
| YAML validation and lab constraints | Duplicate keys, aliases, and multiple documents are rejected. Tests cover size, types, file names, duplicate destinations, and playbook directives. Module documentation is checked against the local `ansible-doc`. The client receives no subprocess diagnostic text. | [test_schema.py](../tests/test_schema.py) |
| Execution failures | An empty or incomplete event stream fails even when `rc=0`. Module failure, skipping, unreachable hosts, timeouts, and cancellation are distinct outcomes. A preview side effect, incorrect bytes, or incorrect mode fails verification. | [test_lab.py](../tests/test_lab.py) |
| MCP request cancellation | A second call cannot start while the worker is still processing the call the client cancelled. | [test_server.py](../tests/test_server.py) |
| Approval record rules | Tests cover expiry, the signature, target and environment binding, immutability, atomicity, and exact replay of the saved receipt. They use OpenSSH, a temporary SQLite database, and a fixture lab response. | [test_approval.py](../tests/test_approval.py) |

## Acceptance evidence and limits

| Criterion | Recorded evidence | Coverage and limits |
|---|---|---|
| Native Ansible formats and tools | Runner performed preview, apply, and repeat on a disposable target. The local `ansible-doc` provided the index and module documentation used by discovery. | Stdio coverage includes discovery, documentation, standard YAML, `--check --diff`, and file postconditions. [Lab records](experiments.md) · [Discovery tests](../tests/test_discovery.py) · [Profile tests](../tests/test_profiles.py) |
| Disposable environments, concurrency, and cleanup | Two MCP clients wrote different bytes to the same relative path on independent targets. Docker removed the named container after a process-limit failure. HEAD, the index, and the bytes of 47 tracked or unignored files matched after six interactive operations. | Recovery after forcibly stopping the Docker daemon remains unverified. [Stdio tests](../tests/test_stdio.py) · [Lab records](experiments.md) |
| MCP errors, failures, cancellation, and retry | End-to-end tests distinguished argument errors from Runner failure. The cancellation notification ended the client wait. The lab returned `lab_busy` while the worker finished. A retry then received a clean target. Fixture markers were absent from the default result and stderr. | Controlled inputs exercise rare Runner events separately. [Stdio tests](../tests/test_stdio.py) · [Runner event tests](../tests/test_lab.py) |
| Measured UX | For preview followed by a one-time write, both paths used two operations and passed all 7 attempts. | The benchmark measures the complete run and verification for ready-to-use YAML. Module discovery and model tokens were outside the measurement. [Method and results](ux-benchmark.md) |

## Reproduce the local checks

From the repository root, [install the launcher](quickstart.md#install-the-stdio-launcher). The acceptance run must rebuild the image from the current working tree before testing — otherwise fixed-image tests may execute against stale code from an earlier build. The `test_source_fingerprint_matches_working_tree` test catches this by comparing the installed package against the working tree. In catalog mode the image is built from the current context during the test and is fresh by construction. The approval tests also require `/usr/bin/ssh-keygen`. Profile builds use pinned dependencies from operator-configured sources. Ansible test execution runs without network access.

```sh
docker build --target current --tag ansible-agent-harness:local .
export HARNESS_TEST_IMAGE=$(docker image inspect --format '{{.Id}}' ansible-agent-harness:local)
export HARNESS_TEST_PROFILES=1
.venv/bin/python -m unittest discover -s tests -v
```

The fixed-image and CLI tests skip without `HARNESS_TEST_IMAGE`. The profile tests skip without `HARNESS_TEST_PROFILES=1`.

- The CI matrix checks GPL metadata in the wheel and sdist and launches the installed stdio entry point outside the checkout on both CPython versions. A run on GitHub-hosted Ubuntu remains to be verified. [CI matrix](ci.md)
- Protected CI permissions, independent reviewer authority, and production execution remain deployment criteria. [Approval record](approval.md) · [Roadmap](roadmap.md)
