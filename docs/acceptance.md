# Local lab acceptance

This matrix maps spec scenarios to automated tests. The lab records document the test runs already completed. [Requirements](spec-agent-ansible-runs.md) · [Lab records](experiments.md)

## 0.2 run acceptance

Use the installed-wheel checks in the CI guide to verify these scenarios on
the candidate revision. Workspace and SSH tests use synthetic inputs and
disposable targets. [CI-equivalent checks](ci.md)

| ID | Observable result | Automated check |
|---|---|---|
| M01 | Preview reports `check` and leaves the target empty. | [Installed local MCP](../tests/test_execution.py) · [SSH preview](../tests/test_operator.py) |
| M02 | Apply reports `apply` and writes the expected bytes. | [Installed local MCP](../tests/test_execution.py) · [Signed and trusted SSH](../tests/test_operator.py) |
| M03 | Apply with `--check` reports `check` without writing. | [Installed local MCP](../tests/test_execution.py) · [Catalog](../tests/test_profiles.py) · [Signed SSH](../tests/test_operator.py) |
| M04 | Apply with `-C` has the same mode and filesystem outcome. | [Installed local MCP](../tests/test_execution.py) · [Catalog](../tests/test_profiles.py) |
| M05 | A repeat with zero changes still reports `apply`. | [Installed local MCP](../tests/test_execution.py) · [Trusted SSH](../tests/test_operator.py) · [Project phases](../tests/test_profiles.py) |
| M06 | Syntax check and host listing report `informational`. | [Installed local MCP](../tests/test_execution.py) · [Catalog](../tests/test_profiles.py) |
| M07 | An explicit task-level override can write during a check-mode invocation. | [Local bytes and reported outcome](../tests/test_execution.py) |
| M08 | An empty host selection reports `no_host_outcomes`. | [Installed local MCP](../tests/test_execution.py) · [Catalog](../tests/test_profiles.py) |
| D01 | Successful censored task output remains absent. | [Installed local MCP](../tests/test_execution.py) |
| D02 | A censored failure reports its category and host without its contents. | [Installed local MCP](../tests/test_execution.py) |
| D03 | Default reports and history omit synthetic stdout and stderr. | [Installed local MCP](../tests/test_execution.py) |
| D04 | Default reports and history omit synthetic diff content. | [Installed local MCP](../tests/test_execution.py) · [Disposable lab](../tests/test_stdio.py) |
| D05 | Opt-in output still omits censored results. | [Installed local MCP](../tests/test_execution.py) |
| D06 | Large output is bounded with a truncation flag. | [Installed local MCP](../tests/test_execution.py) |
| D07 | A regular failure includes a safe task identifier, host and category. | [Installed local MCP](../tests/test_execution.py) |
| D08 | A two-host run retains the successful and unreachable outcomes separately. | [Disposable SSH targets](../tests/test_operator.py) |
| C01 | A canceled queued row never invokes the executor. | [Controlled scheduler](../tests/test_execution.py) |
| C02 | An active cancellation stays pending until the run terminates. | [Controlled scheduler and installed MCP](../tests/test_execution.py) |
| C03 | Cancellation after a file change preserves the observed outcome. | [Installed local MCP counter](../tests/test_execution.py) |
| C04 | Loss of worker confirmation records `unknown` and leaves the counter at one. | [Controlled disconnect](../tests/test_execution.py) |
| C05 | A timeout preserves partial outcomes in the result and history. | [Installed local MCP](../tests/test_execution.py) |
| C06 | A second request cannot overlap the active execution. | [Installed local MCP](../tests/test_execution.py) |
| C07 | Restart recovers the last outcomes and requires reconciliation. | [Killed and restarted installed launcher](../tests/test_execution.py) |
| C08 | Signed replay returns the existing receipt and original ID with one write. | [Signed SSH approval and catalog restart](../tests/test_operator.py) |
| C09 | A claim without a receipt blocks another write. | [Signed SSH claim and counter](../tests/test_operator.py) |
| C10 | An explicit trusted repeat gets a new ID and performs its own write. | [Trusted SSH counter](../tests/test_operator.py) |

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
| Execution scope | The restricted lab lists `ansible.builtin.command` in `executable_modules` and documents it via `describe_module`. It is absent from `tools/list` as a standalone tool. `validate_playbook` accepts the test’s `command` task with `argv` and returns a revision. Substituting `ansible.builtin.shell` yields `module_not_executable_in_lab`. | [test_discovery.py](../tests/test_discovery.py#L146-L194) |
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
| Common builtin project on both version pairs | The isolated Linux CLI baseline exercised a role, an included task, a template and a handler with zero changes on repeat. | Real catalog execution on both profiles remains open. [Run evidence and criteria](project-compatibility-0.3.md#native-builtin-project-on-both-version-pairs) |
| Dot cloud Work image build and launcher discovery | Both profile images were built and exported with a temporary wheelhouse Dockerfile. The installed launcher passed catalog discovery. | Stock image builds, hosted CI and MCP end-to-end execution remain unverified for this revision. [Dot check record](#dot-cloud-work-build-and-discovery) |
| Measured UX | For preview followed by a one-time write, both paths used two operations and passed all 7 attempts. | The benchmark measures the complete run and verification for ready-to-use YAML. Module discovery and model tokens were outside the measurement. [Method and results](ux-benchmark.md) |

The 26 execution-report and recovery scenarios have test mappings above.
Historical runs cover installed stdio discovery, structured failures, cancellation
and isolation. The synthetic tests on the native baseline revision cover
pre-dispatch lab validation, catalog inventory and result validation. A full
installed-wheel run on the revision under acceptance is still needed to attach
current evidence to the 26 scenarios. The previous paired benchmark covers
the measured local UX criterion for the file fixture.
[Acceptance specification](spec-agent-ansible-runs.md) · [CI matrix](ci.md)

The reported Mac run passed both synthetic release-candidate verifier tests
on CPython 3.12.16 and 3.13.18. [Verifier tests](../tests/test_release_candidate.py)

### Dot cloud Work build and discovery

Dot checked revision `743a4dea0c7457bca125592a6db3b77dfaca9137` on cloud Work
with Docker 29.9.2. Both stock builds stopped at the pip step with a PyPI TLS
error. A follow-up used the official amd64 `python:3.13-slim` image at
`sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`.
PyPI returned HTTP 200 from the Work host. Python standard-library HTTPS and
pip both failed in `docker run` and in a minimal BuildKit `RUN`. Proxy
variables were present. The container did not inherit the host CA store, and
Work had no approved way to pass it through. The cause of the TLS failure
remains undetermined.

The experiment used 42 local wheels per profile, verified against the lockfile,
and a separate temporary `Dockerfile.wheelhouse`. TLS verification stayed
enabled. The build kept the tracked sources and release Dockerfile intact.
Both images were built and exported with the following versions.
[Lockfile](../requirements.lock) · [Stock Dockerfile](../Dockerfile)

| Profile | CPython | Ansible Core | Ansible Runner | Additional collections | UID |
|---|---|---|---|---|---|
| `current` | 3.13.18 | 2.20.12 | 2.4.3 | None | 65532 |
| `compat` | 3.12.16 | 2.19.15 | 2.4.3 | `ansible.posix` 2.1.0 | 65532 |

The installed launcher answered `initialize`, `tools/list` (16 tools), and
`list_environments`. Both profiles reported `prepared: false`. The check
stopped at discovery, before any worker launch, environment preparation,
playbook execution or SSH connection. The experiment removed its temporary
files and images and left the existing installation intact.

## Reproduce the local checks

From the repository root, [install the launcher](quickstart.md#install-the-stdio-launcher). The acceptance run must rebuild the image from the current working tree before testing — otherwise fixed-image tests may execute against stale code from an earlier build. The `test_source_fingerprint_matches_working_tree` test catches this by comparing the installed package against the working tree. In catalog mode the image is built from the current context during the test and is fresh by construction. The approval tests also require `/usr/bin/ssh-keygen`. Profile builds use pinned dependencies from operator-configured sources. Ansible test execution runs without network access.

```sh
docker build --target current --tag ansible-agent-harness:local .
export HARNESS_TEST_IMAGE=$(docker image inspect --format '{{.Id}}' ansible-agent-harness:local)
export HARNESS_TEST_PROFILES=1
.venv/bin/python -m unittest discover -s tests -v
```

The fixed-image and CLI tests skip without `HARNESS_TEST_IMAGE`. The profile tests skip without `HARNESS_TEST_PROFILES=1`.

- The CI matrix checks GPL metadata in the wheel and sdist and launches the installed stdio entry point outside the checkout on both CPython versions. The full hosted matrix for the revision under acceptance still needs a run record. [CI matrix](ci.md)
- Protected CI permissions, independent reviewer authority, and production execution remain deployment criteria. [Approval record](approval.md) · [Roadmap](roadmap.md)
