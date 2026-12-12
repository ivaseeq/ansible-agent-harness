# Inspect project layout and configuration selection

Pass a JSON snapshot on standard input. Use the same `files` map and
`entrypoint` as the catalog project tool. Set `stock_profile` to `compat` or
`current` only when modeling the corresponding unmodified repository image.
[Synthetic snapshot](../examples/project-layout/snapshot.json)

```sh
python -m ansible_agent_harness.project_layout < examples/project-layout/snapshot.json
```

The example reports a root `ansible.cfg` and another beside the entrypoint.
It finds the conventional role and group-variable directories beside the
entrypoint. For the stock image it reports `/etc/ansible/ansible.cfg` as the
selected config because the image sets `ANSIBLE_CONFIG` and creates that file.
The snapshot configs are visible for inspection. The stock profile uses the
image config, even when the root config and playbook are at the same level.
[Dockerfile](../Dockerfile) · [Catalog profiles](../examples/environments.json)

## How Core finds the configuration

Core 2.19 and 2.20 choose the first available config in this order.

1. The explicitly configured `ANSIBLE_CONFIG` location, if set.
2. `ansible.cfg` in the working directory, provided Core can use that directory for discovery.
3. `~/.ansible.cfg`.
4. `/etc/ansible/ansible.cfg`.

Core skips automatic discovery from a world-writable working directory. An
explicit `ANSIBLE_CONFIG` location can still select a file there. The playbook
directory can differ from the working directory. A config next to a nested
entrypoint has no special discovery priority. The snapshot format carries
file text and relative paths, so it cannot establish directory permissions,
the controller's actual cwd, home contents or inherited environment.
[Core 2.19 configuration][config-219] · [Core 2.20 configuration][config-220]

Environment settings can override corresponding INI values. CLI options such
as `-i` override the default configured inventory source. The Harness lab
passes a generated inventory. The stock images also set
`ANSIBLE_COLLECTIONS_PATH=/opt/collections`. Core can still search for
playbook-adjacent roles and collections through its own loaders. The generated
runtime builder currently writes the same two environment settings as the
stock images. The analyzer reports `unknown` for omitted or unrecognized
profiles because it cannot confirm an image or its environment.
[Core 2.19 precedence][precedence-219] · [Core 2.20 precedence][precedence-220] ·
[Lab project inputs](../ansible_agent_harness/project.py#L78-L95) ·
[Generated runtime](../ansible_agent_harness/profiles.py#L134-L168)

## What the report shows

| Field | What it means |
| --- | --- |
| `layout` | Conventional directories with files at the snapshot root and beside a nested entrypoint. The report describes file placement only. |
| `snapshot_configs` | Parsed summaries for the root and entrypoint-directory configs, with a count of other nested configs. `null` marks an absent config or a separate entrypoint directory that does not apply. INI errors and inspection limits have dedicated status values. |
| `selection` | The defaults declared by the requested stock build, or `unknown`. This is a source-based prediction without a runtime probe. |

The INI summary covers `roles_path`, `collections_path` and `inventory`.
For ordinary path options Core resolves relative paths from the selected config
file. `{{CWD}}` can explicitly anchor a path to the working directory. These
settings can make a project depend on a different role or collection tree or
select a different inventory source. Absolute paths depend on the controller
filesystem. A parent component can reach beyond the snapshot. Environment and
home references depend on the running process.
[Core 2.19 configuration][config-219] · [Core 2.20 configuration][config-220]

The tool classifies path text and shows known override setting names. It
does not expand references, check whether targets exist, or parse playbook and
inventory contents. The only input read by the command is stdin. Config values,
arbitrary filenames and parser error excerpts are omitted. Each inspected INI
file has a 64 KiB limit and a 1,024-character line limit. JSON input is bounded,
and decoded project paths and text use the existing snapshot limits. The command
exits 0 for a completed analysis and 2 for invalid input.

[config-219]: https://docs.ansible.com/projects/ansible-core/2.19/reference_appendices/config.html#the-configuration-file
[config-220]: https://docs.ansible.com/projects/ansible-core/2.20/reference_appendices/config.html#the-configuration-file
[precedence-219]: https://docs.ansible.com/projects/ansible-core/2.19/reference_appendices/general_precedence.html
[precedence-220]: https://docs.ansible.com/projects/ansible-core/2.20/reference_appendices/general_precedence.html
