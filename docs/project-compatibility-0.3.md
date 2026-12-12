# Ansible project compatibility for Harness 0.3

This matrix uses Harness 0.2 at `25deb672a11528c27672c00095922c709f54927e`. The catalog pins Ansible Core **2.19.15** on Python 3.12.16 (`compat`) and **2.20.12** on Python 3.13.18 (`current`). This matrix covers the project layout and dependency scenarios in the [0.3 roadmap](roadmap.md#03--ansible-compatibility). The [0.2 run acceptance matrix](acceptance.md#02-run-acceptance) covers execution reports and recovery. [Profile definitions](../examples/environments.json)

Ansible Core loads roles, resolves files and variables, renders templates, and schedules handlers. The Galaxy CLI installs content when explicitly invoked during preparation. Harness selects the environment and inventory, supplies a workspace or reconstructs a snapshot, and passes the entrypoint and arguments through Runner. [Runner invocation](../ansible_agent_harness/execution.py#L171-L226) · [Galaxy preparation](../ansible_agent_harness/profiles.py#L171-L189)

| Scenario | Ansible Core or Galaxy behavior in 2.19 and 2.20 | Harness 0.2 behavior and evidence | 0.3 verification target |
| --- | --- | --- | --- |
| **Local role** loaded with play-level `roles:` | Core searches for `roles/` beside the playbook and in its configured role paths. It loads the role's standard directories, including `tasks/`, `defaults/`, `vars/` and `handlers/`. [2.19 roles][roles-219] · [2.20 roles][roles-220] | Snapshots preserve relative paths and send the supplied entrypoint to Runner. The existing `compat` test exercises the root-level example role. The new nested fixture passes native syntax checking on both pins. [Snapshot materialization](../ansible_agent_harness/project.py#L77-L93) · [Catalog test](../tests/test_profiles.py#L180-L219) | Compare native CLI and Harness for the same built-in-only project on both pins. Exercise a root playbook and a nested playbook with adjacent roles. Compare selected tasks and file postconditions. |
| **Role-local Jinja template** with a relative `src` | Core resolves the source on the controller using task and role context, including the role's `templates/` directory. Both series include the templating changes introduced in 2.19. [2.19 search paths][paths-219] · [2.20 search paths][paths-220] · [2.19 porting guide][porting-219] · [2.20 porting guide][porting-220] | The new test verifies unchanged UTF-8 and CRLF bytes at the Runner boundary. The existing `compat` comparison checks a rendered output sample. A separate catalog inventory test asserts complete rendered bytes and project variables on Core 2.20.11. [Packaging test](../tests/test_project_compatibility.py) · [Native CLI assertions](../tests/project_cli.py#L52-L53) · [2.20.11 assertions](../tests/test_operator.py#L373-L389) | Compare complete rendered bytes on both pins, including default and overridden variables. Compare the native diagnostic for a missing template. |
| **Role handler** with `notify` | Core loads role handlers into the play. A changed task can notify a handler by name or topic, and multiple notifications normally invoke the handler once per flush. [2.19 handlers][handlers-219] · [2.20 handlers][handlers-220] | The `compat` example checks a handler's output file and zero changes on repeat. The new test checks packaging and native playbook syntax only. [Example task](../examples/project/roles/message/tasks/main.yml) · [Example handler](../examples/project/roles/message/handlers/main.yml) · [Catalog comparison](../tests/test_profiles.py#L283-L297) | Assert the handler postcondition after a change, its absence after an unchanged repeat, and one invocation for two notifications in the same flush on both pins. |
| **Vendored role dependency** in `roles/<role>/meta/main.yml` | Core loads available dependencies before the consuming role. Galaxy can also install dependencies when installing a role. For Galaxy's `meta/requirements.yml` form, the role still needs to reference installed content in its play or tasks. [2.19 roles][roles-219] · [2.20 roles][roles-220] · [2.19 Galaxy roles][galaxy-219] · [2.20 Galaxy roles][galaxy-220] | Harness transports role metadata as project text. The new fixture parses on both pins with the sibling dependency present. Removing it yields a role lookup error on both pins. Dependency ordering, duplication rules and execution outcomes remain open. [Fixture](../tests/test_project_compatibility.py#L11-L29) | Compare dependency order and duplicate-role behavior with the native CLI in a disposable run. |
| **Project requirements and collection lookup** | Galaxy accepts an explicitly selected requirements file for installing roles or collections, including a combined mapping. Collection requirements can use version constraints and explicit sources. Core can load installed collections from configured search paths or `collections/ansible_collections/` beside the playbook. [2.19 Galaxy roles][galaxy-219] · [2.20 Galaxy roles][galaxy-220] · [2.19 collections][collections-219] · [2.20 collections][collections-220] | `prepare_environment` invokes Galaxy with a generated manifest from explicit exact collection pins. It records the probed installed set, including transitive additions when the requested pins match. Catalog run preflight examines only root `requirements.yml` and accepts only a `collections` list with exact `name` and `version` pairs. A legacy role list, combined manifest or range fails validation. A nested manifest is carried as text. Preflight checks the prepared environment's reported versions, so vendored content alone cannot satisfy an image version mismatch. No project manifest discovery or installation path is wired into preparation. [Preparation and probe](../ansible_agent_harness/profiles.py#L278-L348) · [Offline validation](../ansible_agent_harness/project.py#L37-L75) · [Catalog inventory validation](../ansible_agent_harness/inventory_runs.py#L345-L359) | Exercise root and explicitly selected nested manifests with local artifacts, a mixed manifest, conflicting pins and a transitive dependency. Compare Galaxy's installed versions with the environment receipt and verify Core lookup for a playbook-adjacent collection. |
| **Project root, configuration and inventory variables** | For configuration lookup Core checks `ANSIBLE_CONFIG` before `ansible.cfg` in the working directory. Playbook-relative resource lookups use the playbook or role location. The default vars plugin loads applicable `group_vars/` and `host_vars/` alongside inventory or playbook sources. [2.19 configuration][config-219] · [2.20 configuration][config-220] · [2.20 sample tree][sample-220] · [2.19 vars][vars-219] · [2.20 vars][vars-220] | Operator `--workspace` uses the existing directory and the operator's Ansible configuration and inventory context. The stock catalog images set `ANSIBLE_CONFIG=/etc/ansible/ansible.cfg` and `ANSIBLE_COLLECTIONS_PATH=/opt/collections`. A transported project config therefore does not take effect by directory discovery in those images. Offline catalog runs start with a generated `lab` inventory. The catalog inventory mode snapshots the configured inventory and adjacent vars separately. Its 2.20.11 test also exercises project-side `group_vars`. [Operator workspace](../ansible_agent_harness/operator.py#L24-L28) · [Images](../Dockerfile) · [Inventory snapshot](../ansible_agent_harness/inventory_runs.py#L105-L124) · [Project vars test](../tests/test_operator.py#L152-L165) | Compare workspace and snapshot behavior for top-level config, a nested playbook, adjacent vars and an alternate role path. Capture the selected config and the effective variable value. |
| **Repository packaging** with binary, symlink or excluded files | The sample tree organizes playbooks, inventories, vars and role assets on disk. Each Core plugin defines which local resources it can consume. [2.20 sample tree][sample-220] · [2.19 search paths][paths-219] · [2.20 search paths][paths-220] | The directory reader skips `.git`, accepts regular UTF-8 files and rejects other entries, including symlinks. The snapshot validator also enforces relative path constraints, a 256-file cap and a 2 MiB budget on names plus UTF-8 contents. Directory exclusions beyond `.git`, binary assets, symlinks and filesystem metadata are unavailable through the snapshot format. The operator workspace uses files in place. [Directory reader](../ansible_agent_harness/inventory_runs.py#L41-L57) · [Revision validator](../ansible_agent_harness/snapshot.py#L9-L34) · [Packaging tests](../tests/test_project_compatibility.py) | Define and verify the 0.3 snapshot contract for binary inputs and selected exclusions. Verify revision binding for every included path and its exact bytes. |

## Verification on the 0.2 baseline

- `python -m unittest discover -s tests -p test_project_compatibility.py -v` selects the four new regressions in a project environment with the locked dependencies. All four passed under each pinned Python/Core pair on macOS arm64 using cached dependencies and a network-denied process. The round-trip test replaces Runner with a mock and inspects the reconstructed project and call arguments. The other tests cover binary input, symlinks, and manifest validation.
- Native `ansible-playbook -i inventory.ini --syntax-check playbooks/site.yml` passed on both pinned pairs in a temporary project from the same synthetic fixture. The process used a synthetic local inventory, isolated configuration and search paths, and a network-denied sandbox. Both versions returned a missing-role error after removing the vendored dependency. The check covers playbook and static role loading. Template rendering, handler notifications, variable evaluation, dependency execution order, Galaxy resolution, and actual module execution remain unverified by this check.
- Coverage from existing execution tests comes from reading their assertions at the baseline revision. In particular, the existing example's `current` profile case expects `collection_version_mismatch` because that profile lacks the example's collection. Successful execution of that example on Core 2.20.12 remains unverified. [Existing comparison and mismatch assertions](../tests/test_profiles.py#L283-L303)

## Native builtin project on both version pairs

Dot's isolated Linux run used the [localhost fixture](../tests/fixtures/builtin-local/site.yml)
from commit `9dfdcacc01a9d3f4b695a313a6019bc18555dbbc`. The SHA-256 of the
fixture, lock and catalog archive was
`a26afc9d48a07346db9c8fcb3678b3cb6e2455abff2fc45dd24f786b2163078b`.
Both environments used hash-checked locked dependencies and a dedicated
`ansible_remote_tmp` inside the sandbox.

| CPython / Ansible Core | Check | Apply | Repeat |
| --- | --- | --- | --- |
| 3.12.16 / 2.19.15 | `changed=2`, no output files | `ok=4 changed=2 failed=0` | `ok=3 changed=0 failed=0` |
| 3.13.18 / 2.20.12 | `changed=2`, no output files | `ok=4 changed=2 failed=0` | `ok=3 changed=0 failed=0` |

Direct `ansible-playbook` selected only `localhost` with a local connection.
Apply exercised `include_tasks`, rendered `message.txt` and notified the
handler that wrote `handler.txt`. Both files had the expected bytes and
mode `0600`. The handler did not run on the unchanged repeat. The runner
removed the temporary files.

This closes the native baseline for this root-level builtin project on both
version pairs. The installed MCP discovery and archive checks have separate
coverage. The catalog contract tests verify the generated `lab` inventory,
preview arguments and rejection of unexpected host reports using a fake
backend. [Offline checks](ci.md#offline-package-and-compatibility-checks) ·
[Contract tests](../tests/test_project_compatibility.py)

The catalog end-to-end criterion remains open on this revision. Run the
equivalent builtin fixture through the installed MCP client and the actual
disposable `lab` profile on both pins. Verify check leaves both files absent,
apply renders the expected bytes and mode and triggers the handler, and
repeat changes zero tasks without another handler invocation. Keep the
existing incompatible collection pin case as an independent negative test.
This evidence covers one variable set and one notification. Nested playbook
execution, overrides, missing-template diagnostics and handler coalescing
remain separate matrix cases.

[roles-219]: https://docs.ansible.com/projects/ansible-core/2.19/playbook_guide/playbooks_reuse_roles.html
[roles-220]: https://docs.ansible.com/projects/ansible-core/2.20/playbook_guide/playbooks_reuse_roles.html
[paths-219]: https://docs.ansible.com/projects/ansible-core/2.19/playbook_guide/playbook_pathing.html
[paths-220]: https://docs.ansible.com/projects/ansible-core/2.20/playbook_guide/playbook_pathing.html
[porting-219]: https://docs.ansible.com/projects/ansible-core/2.19/porting_guides/porting_guide_core_2.19.html
[porting-220]: https://docs.ansible.com/projects/ansible-core/2.20/porting_guides/porting_guide_core_2.20.html
[handlers-219]: https://docs.ansible.com/projects/ansible-core/2.19/playbook_guide/playbooks_handlers.html
[handlers-220]: https://docs.ansible.com/projects/ansible-core/2.20/playbook_guide/playbooks_handlers.html
[galaxy-219]: https://docs.ansible.com/projects/ansible-core/2.19/galaxy/user_guide.html
[galaxy-220]: https://docs.ansible.com/projects/ansible-core/2.20/galaxy/user_guide.html
[collections-219]: https://docs.ansible.com/projects/ansible-core/2.19/collections_guide/collections_installing.html
[collections-220]: https://docs.ansible.com/projects/ansible-core/2.20/collections_guide/collections_installing.html
[config-219]: https://docs.ansible.com/projects/ansible-core/2.19/reference_appendices/config.html#the-configuration-file
[config-220]: https://docs.ansible.com/projects/ansible-core/2.20/reference_appendices/config.html#the-configuration-file
[vars-219]: https://docs.ansible.com/projects/ansible-core/2.19/collections/ansible/builtin/host_group_vars_vars.html
[vars-220]: https://docs.ansible.com/projects/ansible-core/2.20/collections/ansible/builtin/host_group_vars_vars.html
[sample-220]: https://docs.ansible.com/projects/ansible-core/2.20/tips_tricks/sample_setup.html
