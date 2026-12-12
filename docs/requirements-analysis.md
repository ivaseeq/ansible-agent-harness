# Inspect a project requirements manifest

Use the offline analyzer to see which entries in a Galaxy requirements file
fit the current Harness root-manifest format. Pass one UTF-8 file or use
`-` to read standard input. [Synthetic mixed manifest](../examples/requirements/mixed.yml)

```sh
python -m ansible_agent_harness.requirements examples/requirements/mixed.yml
python -m ansible_agent_harness.requirements - < examples/requirements/mixed.yml
```

The JSON report includes the analysis status, compatibility flags and diagnostics.

- `status` is `analyzed` when the command recognizes the document's structure
  and `invalid` when it reports an input or structural error. The exit codes
  are 0 and 2 respectively.
- `harness_root_manifest_supported` reports whether the document has only
  a `collections` list with lowercase `namespace.collection` names and exact
  `x.y.z` versions. The example reports `false` because it includes a
  `roles` section and a version range. Its first collection still reports
  `harness_entry_supported: true`. The runtime checks the selected image's
  installed versions separately.
- `entries` records the recognized forms, such as a shorthand string, mapping
  or role include. `diagnostics` provides a severity, code, message and
  a JSON Pointer. For example, `/collections/1/version` points to the
  second collection's version field. An empty pointer means the root.
  Unknown fields are reported at their containing object so arbitrary keys,
  values, filenames and YAML parser excerpts stay out of the report.

The analysis reads one document of at most 2 MiB and uses Harness's safe
YAML parser with limits on depth and parser events. It leaves aliases,
duplicate keys and custom YAML tags outside the accepted input. It classifies
common Galaxy forms without following includes, opening collection artifacts,
loading Ansible configuration or contacting Galaxy. Source and version
semantics, signatures, dependency resolution and installability require
separate verification. [Galaxy roles 2.19][roles-219] · [Galaxy roles 2.20][roles-220] ·
[Galaxy collections 2.19][collections-219] · [Galaxy collections 2.20][collections-220]

[roles-219]: https://docs.ansible.com/projects/ansible-core/2.19/galaxy/user_guide.html#installing-multiple-roles-from-a-file
[roles-220]: https://docs.ansible.com/projects/ansible-core/2.20/galaxy/user_guide.html#installing-multiple-roles-from-a-file
[collections-219]: https://docs.ansible.com/projects/ansible-core/2.19/collections_guide/collections_installing.html#install-multiple-collections-with-a-requirements-file
[collections-220]: https://docs.ansible.com/projects/ansible-core/2.20/collections_guide/collections_installing.html#install-multiple-collections-with-a-requirements-file
