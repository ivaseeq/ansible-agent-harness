# Record an approval decision in trusted CI

The operator can submit a YAML or JSON file playbook to a trusted CI process for a local retest. CI uses its own stdio MCP client and records a decision in a durable ledger after an independent reviewer signs the request. This command records the decision. Any production change requires a separate authorized executor and independent human approval.

## Operator setup

The trusted process needs the installed `ansible-harness-approval` command, local Docker with a preloaded lab image pinned by its full local ID, and OpenSSH with `/usr/bin/ssh-keygen -Y verify`. The operator controls the configuration file, reviewer public key, target snapshot, and their parent directories. The agent supplies the playbook file. The operator sets up the delivery channel and CI permissions for a deployment.

Use the following configuration as an example. Replace the `image` value with the output of `docker image inspect --format '{{.Id}}' IMAGE_TAG`.

```json
{
  "state_dir": "/var/lib/ansible-harness/approvals",
  "target_snapshot": "/etc/ansible-harness/targets.json",
  "public_key": "/etc/ansible-harness/reviewer.pub",
  "image": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "principal": "change-reviewer",
  "ttl_seconds": 1800
}
```

The snapshot lists a group and unique target identifiers from a trusted source, for example `{"group":"demo","hosts":["demo-01","demo-02"]}`. CI records its structure and a SHA-256 hash of its original bytes, then checks both during registration. The lab retest uses its own disposable file target.

Place `state_dir` on a durable local disk. The CI user must own it and restrict it to mode `0700`. Use one ledger for all CI jobs that share the same approval policy. Keep the ledger, clock, and trusted CI code under operator control. Using isolated job disks or rolling the ledger back from an earlier copy breaks the once-only registration guarantee. If the ledger is lost, suspend registration of existing requests and restart with a new trust configuration.

CI accepts up to 2 MiB of YAML or JSON playbook source, including whitespace. This allows for the supported 256 KiB of content even when each byte needs JSON escaping in a compact representation. CI hashes the exact source bytes.

## Retest, review, and register

1. **Retest.** CI reads the supplied playbook once, hashes the original bytes, and passes the playbook to the local MCP client. After a successful retest in the selected image, CI records the revision, run ID, parsed playbook and source digest, target snapshot, image, approver identity and key fingerprint, issue time, and expiration. Set `REQUEST_ID` to the `request_id` returned by the command.

   ```sh
   ansible-harness-approval --config /etc/ansible-harness/ci.json stage playbook.json
   ```

2. **Review.** The command produces a statement for the independent reviewer that includes the file contents, target IDs, issue and expiration times in Unix seconds, and the proposed decision. Deliver it through the operator's protected channel and review it in a private interface. Use `reject` in place of `approve` to generate a refusal.

   ```sh
   umask 077
   ansible-harness-approval --config /etc/ansible-harness/ci.json review "$REQUEST_ID" approve > decision.json
   ```

3. **Sign.** The reviewer verifies the exact contents and targets on their own machine and signs the statement bytes in the approval protocol's namespace. The Ed25519 private key stays with the reviewer. OpenSSH creates `decision.json.sig` beside the statement.

   ```sh
   ssh-keygen -Y sign -f "$REVIEWER_KEY" -n ansible-harness-approval-v1 decision.json
   ```

4. **Register.** CI receives the statement and detached signature. It compares the statement with the staged request, verifies the signer and signature, and rechecks the original playbook bytes and current operator configuration. The first registration checks that the request has not expired. SQLite serializes the write with `BEGIN IMMEDIATE`. Two concurrent identical submissions produce one registered decision with the same `request_id`, `registered_decision`, and `registered_at` on both receipts. The first returns `delivery: new`. The replay returns `delivery: existing`. A rejection also closes the request.

   ```sh
   ansible-harness-approval --config /etc/ansible-harness/ci.json register "$REQUEST_ID" playbook.json decision.json decision.json.sig
   ```

After a failure before commit, a still-valid decision can be submitted again. After commit, an exact replay can return the original receipt even after expiration. Modified statement, signature, or playbook bytes, a different request ID, or changed CI binding values are rejected. The operator can inspect `decision`, `signature`, and `registered_at` in the `requests` table by `id`. Stage a new request for an expired unregistered decision or changed approval material and ask the independent reviewer for a fresh decision.

## Verify the local flow

```sh
.venv/bin/python -m unittest discover -s tests -p test_approval.py -v
```

The unit tests use temporary Ed25519 keys, OpenSSH, and a temporary SQLite database. They substitute controlled responses from the lab client. The E2E suite also runs the stdio retest with a pinned local image. Review independence, protected CI permissions, package delivery, and ledger durability depend on the operator's deployment. [CI checks and commands](ci.md)

## Optional approval for operator projects

The workspace launcher runs directly with the operator's normal permissions.
For a separately approved job, use the approval CLI and a private ledger.
Build the protected SSH worker with `docker build --target current-ssh -q .`.
Use the same configuration fields as above and replace the top-level `image`
field with this object.

```json
{
  "operator": {
    "image": "sha256:<full-local-image-id>",
    "network": "<full-docker-network-id>",
    "inventory": "/absolute/apply.json",
    "check_inventory": "/absolute/preview.json",
    "known_hosts": "/absolute/known_hosts"
  }
}
```

Use static JSON inventories with one named group, `hosts` and optional group
`vars`. Specify `ansible_user`, `ansible_host` and an absolute
`ansible_ssh_private_key_file` for each host. Give each host distinct preview
and write identities and pin its host key under its inventory alias in
`known_hosts`. The network must give the worker SSH connectivity to those
endpoints. The operator controls access to the network and the managed files.

Use each host's inventory name in the target snapshot and known-hosts file.
This includes fully qualified names such as `web01.example.org`. Provide the
literal login in `ansible_user`. The worker checks both accounts with its own
OpenSSH before preview so the signed statement can show the exact account
names. [SSH inventory and login handling](catalog-inventory.md)

The supervisor starts a fresh nonroot container with a read-only root and
sends the project, selected inventory entries and the selected phase's keys
over stdin. The worker stores them in temporary memory-backed storage. The
signing key, decision ledger, host filesystem and Docker socket stay with
their owners. The statement binds the immutable worker image, including
installed collection code, and the digests of the operator inputs.

Stage a JSON request with `files` (project-relative paths mapped to UTF-8 file
contents), `entrypoint`, `args` (individual CLI tokens) and `hosts` (aliases in
the operator's target snapshot). Staging previews the project as the preview
account. Review and sign the resulting statement using the existing
`stage`, `review` and `register` commands. The statement contains the exact
project, arguments, requested hosts, inventory digests and runtime identifier.

Run `ansible-harness-approval --config policy.json execute REQUEST_ID` to
apply the approved project. A committed SQLite claim precedes execution.
A repeated delivery returns the recorded receipt. An interrupted execution
with a claim and no receipt requires checking the actual hosts before issuing
a fresh approval. Failed and partial recaps are retained.

The operator reviews trusted Ansible code, including delegation and connection
settings. The selected aliases become the native host limit. Project code
and installed plugins execute with the chosen account's privileges. The
ledger records the decision and the run. OS and SSH configuration determine
what that account can access.
