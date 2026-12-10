# Ansible Runner 2.4.3 source and notices

The December 10, 2026 check covered Runner in both audited `linux/arm64` images. The `compat` export and recovered `current` OCI archive contain the original image indexes, platform manifests, configs and runtime layers. The `current` recovery has different tar serialization from the original export. Both exact images contain the same Runner release. All 32 wheel members other than the installed `RECORD` matched files from the runtime layers. The installed `RECORD` matched each image's recorded hash and verified those files. All 27 packaged Runner source and data files matched the PyPI sdist byte for byte. Both PyPI archives matched the release metadata and locked SHA-256 values. [Image inventory](image-license-evidence.json) · [Source and wheel inventory](python-native-sources.json) · [PyPI release files](https://pypi.org/project/ansible-runner/2.4.3/#files)

| Material | SHA-256 |
|---|---|
| `ansible_runner-2.4.3.tar.gz` | `5f3025529bb968fdc3b627457dd8d418dbf9d53bc73735d50e69c28544d53031` |
| `ansible_runner-2.4.3-py3-none-any.whl` | `cdac6daa151a50084ffda710e769db23fa975fc0507796191d7708831b286e37` |
| Runner's `LICENSE.md` from sdist and installed wheel | `3e3f8281fb9edb7500ebed9d9f6fb008a3fce50220a4d318cf94dc9eccfb128a` |
| `awx_display.py` from sdist and installed wheel | `7c185b1c1df389a0e002db7673456890b66f84f6e65fe1d8b9a084408df8a7c3` |
| GPLv3 text from Ansible Core's installed `COPYING` in both profiles | `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986` |
| Runner's vendored `utils/base64io.py` from sdist and installed wheel | `7ff736b99a422a13a66289d6b6b081db4f440459bc36c067fffa31d349ec7b9d` |
| Base64io 1.0.3 `LICENSE` from PyPI sdist | `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30` |
| Base64io 1.0.3 `NOTICE` from AWS release commit `87b1982` | `3a71465d3551dc531075e26c85b422f883d48123f5feb1cfedf0d1010e24a9c8` |

## File-level evidence

- Runner's wheel metadata declares Apache 2.0 and lists `LICENSE.md`. The `awx_display.py` header retains the Ansible by Red Hat copyright and applies GPL-3.0-or-later. The callback imports `CallbackBase` and loads Ansible Core's stdout callback class. Runner configures Ansible's callback search path and sets `ANSIBLE_STDOUT_CALLBACK` to `awx_display`. The local Harness calls Runner with an event handler for its file scenarios. Keep the callback source and header, the GPLv3 text, the Runner Apache license and the upstream source archive together. [Runner license](https://github.com/ansible/ansible-runner/blob/2.4.3/LICENSE.md) · [Callback](https://github.com/ansible/ansible-runner/blob/2.4.3/src/ansible_runner/display_callback/callback/awx_display.py#L1-L76) · [Callback selection](https://github.com/ansible/ansible-runner/blob/2.4.3/src/ansible_runner/config/_base.py#L292-L322) · [Ansible Core `COPYING`](https://github.com/ansible/ansible/blob/v2.19.15/COPYING)
- Runner's `utils/base64io.py` carries the Amazon copyright and Apache-2.0 grant. Its source reports version 1.0.3 and differs from the original, including the removal of Python 2 support. The original PyPI sdist (SHA-256 `24f2d0fe765c35339e1b2d33aa95f9137b1b765b594164fad1016c15827a7073`) supplies the Apache license. Its code matches the AWS release tag, which also supplies the AWS `NOTICE`. Preserve the original notice and the exact vendored source. Record the vendoring changes in the distribution review under Apache License section 4. [Runner's vendored source](https://github.com/ansible/ansible-runner/blob/2.4.3/src/ansible_runner/utils/base64io.py) · [Runner's vendoring change](https://github.com/ansible/ansible-runner/commit/581db2fc6d6339af3a28ab76818045db824bb097) · [AWS Base64io 1.0.3](https://pypi.org/project/base64io/1.0.3/#files) · [AWS release notice](https://raw.githubusercontent.com/aws/base64io-python/87b1982/NOTICE) · [Apache License section 4](https://www.apache.org/licenses/LICENSE-2.0)
- The exact Runner sdist contains the `groovy.peanuts` test fixture and its `galaxy.yml` declares GPL-3.0-only. The runtime wheel omits the fixture. Preserve the fixture's metadata and the GPLv3 text with any copy of the complete sdist. [Tagged fixture metadata](https://github.com/ansible/ansible-runner/blob/2.4.3/test/fixtures/projects/collection_role/collections/ansible_collections/groovy/peanuts/galaxy.yml)

## Distribution decision

Red Hat's counsel concluded in upstream issue #1217 that the callback is an aggregate component and relied on its assessment of code-level use. The reporter disputed that premise. Upstream closed #1494 as a duplicate. Debian's 2.4.2 package failed to run playbooks after the callback was removed, and Debian treats its own 2.4.3 packages as a combined GPL-3+ work. The exact 2.4.3 Runner configuration in these images selects the plugin by name, and Ansible Core loads it and supplies its callback API. These observations establish the runtime relationship for review. [Upstream #1217](https://github.com/ansible/ansible-runner/issues/1217) · [Upstream #1494](https://github.com/ansible/ansible-runner/issues/1494) · [Debian #1130233](https://bugs.debian.org/cgi-bin/bugreport.cgi?bug=1130233) · [Debian copyright](https://metadata.ftp-master.debian.org/changelogs/main/a/ansible-runner/ansible-runner_2.4.3-2_copyright)

Apache-2.0 code can be included in a GPLv3 work while retaining applicable Apache notices. The owner can limit a future release to the separately reviewed Harness wheel and sdist, which declare Runner as an external dependency, or include the worker images after qualified review of the actual Runner/Core combination, approved terms for the selected digests, and an available corresponding-source delivery route. The local materials preserve the licenses and file-level grants under either interpretation. [Apache Foundation compatibility guidance](https://www.apache.org/licenses/GPL-compatibility.html) · [GPLv3 sections 1 and 4–6](https://www.gnu.org/licenses/gpl-3.0.en.html) · [Harness distribution inventory](python-distributions.json)

## Reproduce the byte checks

Use the exact image archives and release files identified in the inventories. Verify each OCI object's digest before reading the layer members. The [Python source comparison](python-native-sources.md#reproduce-the-checks) gives the wheel-to-layer procedure. To check the supplemental notice materials from a directory with the verified archives and extracted notice files, run the following commands.

```sh
shasum -a 256 ansible_runner-2.4.3.tar.gz ansible_runner-2.4.3-py3-none-any.whl
tar -xOf ansible_runner-2.4.3.tar.gz ansible_runner-2.4.3/LICENSE.md | shasum -a 256
tar -xOf ansible_runner-2.4.3.tar.gz \
  ansible_runner-2.4.3/src/ansible_runner/display_callback/callback/awx_display.py | shasum -a 256
unzip -p ansible_runner-2.4.3-py3-none-any.whl \
  ansible_runner/display_callback/callback/awx_display.py | shasum -a 256
shasum -a 256 base64io-1.0.3.tar.gz
tar -xOf base64io-1.0.3.tar.gz base64io-1.0.3/LICENSE | shasum -a 256
shasum -a 256 GPL-3.0.txt base64io-NOTICE
```
