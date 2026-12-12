# Run a selected environment on an SSH inventory

Use a single stdio server for preparation, discovery, preview and apply. Add the following arguments to your catalog launcher. The project root is optional when the MCP client supplies a `files` object.

```json
{
  "command": "/absolute/path/to/.venv/bin/ansible-harness-stdio",
  "args": [
    "--catalog", "/absolute/path/to/environments.json",
    "--targets", "/absolute/path/to/targets.json",
    "--project-root", "/absolute/path/to/playbooks"
  ]
}
```

For initial setup, `targets.json` can contain `{}`. The server lists an empty target array, accepts environment preparation and refuses execution on an unregistered target.

## Configure an SSH group

Each entry names an operator-controlled group in a native Ansible INI or YAML inventory. Use the Docker network's full ID from `docker network inspect --format '{{.Id}}' NETWORK`. The worker uses that network for SSH. Configure routing and egress for the intended endpoints. Docker Desktop can reach an SSH server on the Mac at `host.docker.internal` if Remote Login, the firewall and the configured accounts allow it. From a worker, `127.0.0.1` and Ansible's local connection refer to that worker. For native execution on the Mac itself, use the existing separate `--workspace` launcher.

```json
{
  "web": {
    "group": "web",
    "inventory": "/absolute/path/to/hosts.ini",
    "network": "<full Docker network ID>",
    "known_hosts": "/absolute/path/to/known_hosts",
    "preview": {"user": "ansible_reader", "key": "/absolute/path/to/reader_key"},
    "apply": {"user": "ansible_writer", "key": "/absolute/path/to/writer_key"}
  }
}
```

```ini
[web]
web01 ansible_host=192.0.2.10
web02 ansible_host=192.0.2.11
```

Use the Ansible inventory name, including a fully qualified name such as `web01.example.org`, in `--limit`, per-host key maps and `known_hosts`. Inventory names used in this SSH path must be literal host names without Ansible pattern operators or SSH option separators.

The target registry passes the operator's login string as `ansible_user`. The selected controller checks that OpenSSH preserves the exact string in Ansible's native `User` option. Account names such as `user@example.org` and `DOMAIN\user` can pass this check. The SSH server and its account backend determine which names can authenticate. Supply an actual login as a JSON string, with backslashes escaped for JSON. Control characters, Ansible template delimiters and values that OpenSSH rejects or rewrites are configuration errors.

Both pinned Ansible Core versions pass a single `User` option to OpenSSH. The worker uses the same option with `ssh -G` and compares the resulting value byte for byte before starting the playbook. This uses the selected SSH client's parser and requires no connection. OpenSSH can expand tokens in `User`, so the comparison also catches a change to the configured name. [Ansible Core 2.20.12](https://github.com/ansible/ansible/blob/v2.20.12/lib/ansible/plugins/connection/ssh.py#L859-L865) · [Ansible Core 2.19.15](https://github.com/ansible/ansible/blob/v2.19.15/lib/ansible/plugins/connection/ssh.py#L864-L870) · [OpenSSH client manual](https://man.openbsd.org/ssh.1)

Supply verified host keys in `known_hosts` under the inventory aliases, such as `web01 ssh-ed25519 ...`. Use absolute paths to operator-owned files and private keys with mode 0600. For per-host keys, use a `key` mapping from host alias to path. Configure distinct users and SSH identities for preview and apply. Set the reader's OS permissions to deny writes to managed resources and allow Ansible transport temporary files.

The selected image evaluates the inventory with its own `ansible-inventory`. The worker receives the selected group membership and variables, the applicable SSH identities and known hosts. Keep passwords, credentials and signing material outside the project and inventory variables. No host home, SSH agent, Docker socket or workspace mount is passed to the worker. Playbooks and plugins are trusted code with the network and account rights the operator grants. Inventory groups and Ansible check mode alone cannot constrain arbitrary code.

## Prepare, preview and apply

1. Call `prepare_environment` with `{"python":"3.13.17","ansible_core":"2.20.11","collections":{"ansible.posix":"2.1.0"}}` or a catalog profile. Copy the returned `environment_id` into the next tool call. The receipt records the probed Python, Core, Runner and installed collections.
2. Call `list_inventory_targets`. For a configured group call `preview_inventory_project` with `{"environment_id":"sha256:…","target":"web","entrypoint":"site.yml","args":["--limit","web01","--tags","deploy"]}`. The worker runs `--check --diff`. Its response identifies the content revision, hosts, counters and `execution_id`.
3. Call `apply_inventory_project` with `{"execution_id":"…"}`. It reuses the preview's image, snapshot of the project, native argument tokens and selected hosts. Later edits to project files need a new preview to take effect. An inventory, policy, SSH key or network change invalidates the preview. A missing image is an error. In the trusted mode another apply runs the same snapshot again and returns fresh counters. The launcher retains the last 64 successful previews per connection.

Use an ordinary playbook tree with roles, templates, handlers and group variables. The directory snapshot supports up to 256 regular UTF-8 files and 2 MiB total, excluding `.git`. Keep the virtual environment and operator files outside this directory. Alternatively include `files` in preview using relative paths and text values. A root `requirements.yml` with exact collection pins is checked against the prepared environment.

An operator can also import an existing local Docker image by adding a catalog entry with `image` in place of `context` and `target`, plus the four expected version fields. Use its full local image ID and a Docker engine supporting its platform. Preparation probes OpenSSH, installed versions and the Harness source fingerprint. A catalog containing at least one build context can resolve other compatible Python and Core versions.

## Require a signature on a group

Set a target entry to `{"approval_config":"/absolute/path/to/approval.json"}` to use the operator approval policy and its static SSH target snapshot. Set `operator.image` in that policy to `"prepared"` to authorize selection from catalog-prepared images. A literal digest pins the group to that one image. A successful MCP preview stages the exact project, native arguments, accounts, host aliases and image ID in the ledger and returns a `request_id`. Use the existing approval CLI to review and sign the statement. For an MCP-staged request the register command accepts `register REQUEST_ID STATEMENT SIGNATURE`; the canonical project bytes are already in the signed manifest. The apply tool requires the registered signature and returns the existing receipt on replay. [Approval workflow](approval.md)

For a module that imports Python packages on the SSH node, opt into the bundled role and set the interpreter for those tasks. [Managed-host Python dependencies](managed-python.md)
