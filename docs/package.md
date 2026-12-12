# Ansible Agent Harness

Harness connects MCP clients to native Ansible through `ansible-harness-stdio`.
Use the MCP tool descriptions for inputs and the
[Ansible playbook guide](https://docs.ansible.com/projects/ansible/latest/playbook_guide/index.html)
for playbook syntax. The operator configures access to the workspace and inventory.

For offline help, unpack the `ansible_agent_harness-<version>.tar.gz` source
archive listed alongside your wheel in the same release manifest. Open
`README.md` at the archive root for links to the guides and examples.
`docs/quickstart.md` covers client configuration and the offline analyzers.
`docs/api.md` explains tool results and errors. Steps marked as requiring a
source checkout use development files outside the distribution.
