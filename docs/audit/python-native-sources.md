# Python, native libraries and collection source evidence

The 2026-12-09 audit used the same two Linux arm64 exports identified by the [image inventory](README.md). The [machine-readable evidence](python-native-sources.json) records the image IDs, OCI manifests, export hashes, archive URLs and SHA-256 values, and the wheel contents compared against the exported files. The audit downloaded the archives into a temporary directory and read their contents as data.

## Python releases and notices

Each image contains 43 third-party top-level Python distributions, including its base-image pip. Together they account for 45 versioned releases and 50 distinct wheels. All 43 distinct non-pip release sdists and 48 non-pip wheels were downloaded. Their SHA-256 values match both the image's embedded `requirements.lock` and the PyPI release records. The two pip sdists and wheels were downloaded and checked against PyPI. The Dockerfile obtains pip through the pinned Python base image. [Hash-checking mode](https://pip.pypa.io/en/stable/topics/secure-installs/) · [PyPI release API](https://docs.pypi.org/api/json/)

The audit matched 3,027 hashed wheel members in `current` and 2,989 in `compat` against their image files and installed `RECORD`, including all 12 ELF extension instances. The two exceptions were vendored certifi tests present in the published pip 26.2.2 wheel and in the identical bootstrap wheel under `ensurepip` in the `current` export. Their installed `site-packages` paths are absent. Both embedded bootstrap wheels match the exact PyPI archive bytes. The wheel's own `RECORD` file is regenerated during installation. Installer-added scripts and bytecode are outside the wheel-member total. [PyPA wheel format](https://packaging.python.org/en/latest/specifications/binary-distribution-format/) · [Recording installed projects](https://packaging.python.org/en/latest/specifications/recording-installed-packages/)

| Component | Source and notice evidence |
|---|---|
| Ansible Core | For 2.20.12 and 2.19.15, respectively, 988 and 987 installed Ansible source and data files in the audited code and text formats matched the sdists byte-for-byte, including `CallbackBase` and the `copy` module. The exact wheels and sdists contain GPL, Apache, BSD, MIT and PSF materials. |
| Ansible Runner | All 27 audited packaged source and data files matched 2.4.3's sdist in both images. `awx_display.py` has the same SHA-256 (`7c185b1c1df389a0e002db7673456890b66f84f6e65fe1d8b9a084408df8a7c3`) in the wheels, exports and sdist. The callback has a GPL-3.0-or-later header and imports Core's `CallbackBase`. Runner's wheel carries its Apache-2.0 material. Debian describes its own combination as GPL-3+, while the upstream issue asks for project-level clarification. Keep both sets of notices in the redistribution review. [Tagged upstream callback](https://github.com/ansible/ansible-runner/blob/2.4.3/src/ansible_runner/display_callback/callback/awx_display.py) · [Upstream issue](https://github.com/ansible/ansible-runner/issues/1494) · [Debian packaging decision](https://bugs.debian.org/cgi-bin/bugreport.cgi?bug=1130233) |
| `lockfile` 0.12.2 | The exact wheel and both images lack a separate notice file. The lock-verified sdist contains `lockfile-0.12.2/LICENSE`, the MIT copyright and permission notice. [Upstream license](https://github.com/openstack-archive/pylockfile/blob/0.12.2/LICENSE) |
| pip | Both installed `vendor.txt` files match their exact release sdists and identify 18 vendored projects each. The local bundle extracts 21 vendor license or notice files from the `compat` 25.0.1 sdist, including `typing_extensions.LICENSE` and setuptools' `pkg_resources` materials. The `compat` wheel and image carry pip's own license. The `current` 26.2.2 wheel and image carry the vendor materials. [pip vendoring policy](https://pip.pypa.io/en/stable/development/vendoring-policy/) |
| setuptools | The top-level 84.1.0 wheel and both images match across 342 hashed members, including files under `setuptools/_vendor`. Its top-level metadata SHA-256 is `adc9c90a8475c9efce59d6dbe2bfdfc3a68a9806a83b7771245ac6e9bb0e8649`. The top-level license and vendored notice paths are recorded separately. |

## Embedded native code

| Wheel | What the exact image bytes establish |
|---|---|
| `cryptography` 51.0.1 | Both images contain the same ARM64 extension and two byte-matched CycloneDX members. One records OpenSSL 4.1.1's source archive SHA-256 and the Linux aarch64 build flags. The release archive was downloaded and matches the SBOM and upstream release SHA-256. Its `LICENSE.txt` has a distinct hash from cryptography's own Apache notice. This is separate from the images' Debian OpenSSL. [Cryptography release notes](https://cryptography.io/en/51.0.1/changelog/) · [Exact wheel build workflow](https://github.com/pyca/cryptography/blob/0221b028c126b682abadbc37f56f6ca2a2a453f3/.github/workflows/wheel-builder.yml) · [OpenSSL release](https://github.com/openssl/openssl/releases/tag/openssl-4.1.1) |
| PyYAML 6.0.4 | Both exact native extensions report LibYAML 0.2.6. The release's CI uses that Git tag and a static build. The audit downloaded the source archive for the resolved Git commit and the upstream release archive. They carry the same LibYAML notice. The supporting evidence is the upstream build recipe and runtime version. [PyYAML release](https://github.com/yaml/pyyaml/releases/tag/6.0.4) · [Exact wheel build workflow](https://github.com/yaml/pyyaml/blob/575f0e87bcc3b95f4df8da4aaddb0bef4e4553fc/.github/workflows/ci.yaml) · [LibYAML release](https://github.com/yaml/libyaml/releases/tag/0.2.6) |
| CFFI 2.1.1 | Both native extensions contain the `cffistatic_ffi_call` symbol. The release's Linux wheel recipe injects that symbol and builds libffi 3.4.6 statically. The audit downloaded and hashed the recipe's tag archive and recorded the libffi license. [Exact CFFI workflow](https://github.com/python-cffi/cffi/blob/fd33e7700f0ebafe6f30bd5053f13327221b77a2/.github/workflows/ci.yaml#L164-L201) · [libffi license](https://github.com/libffi/libffi/blob/v3.4.6/LICENSE) |
| `cryptography`, `pydantic-core`, `rpds-py` | Their wheel-installed Cargo SBOMs list 33, 101 and 17 registry entries respectively, plus seven cryptography workspace crates. All 141 distinct registry crate archives were downloaded and checked against both the SBOM and the exact sdist's `Cargo.lock`. The ELF files carry rustc commit and version strings for 1.100.1, 1.100.0 and 1.99.0 respectively. The corresponding Rust standard-library source archives match those versions' official release manifests. [Cargo registry checksums](https://doc.rust-lang.org/cargo/reference/registry-index.html) · [Rust source component](https://rust-lang.github.io/rustup/concepts/components.html) |
| MarkupSafe 3.0.4 | Both images' native `_speedups` extensions match their wheel member bytes. The exact sdist is recorded and hash-checked. |

PyPI returned publish attestations whose decoded subject matched the locked cryptography and both rpds-py wheels. The evidence records the publisher identity and predicate. Signature verification and full build provenance were outside the completed checks. The Cargo SBOMs include dependencies for other targets. For example, the `getrandom` source declares `r-efi` for UEFI and `wasi` for wasm32 WASI p2, which in turn declares `wit-bindgen-rt`. Those two crates lack standalone license files in their registry archives. The audit located r-efi's README and AUTHORS and the license files at wit-bindgen-rt's packaged source commit. The precise Linux link set, generated files, build patches and complete notices for the linked code still need review for distribution. [PyPI attestation predicates](https://docs.pypi.org/attestations/#supported-attestations)

## `ansible.posix` 2.1.0

The Galaxy archive from `compat` layer 8 matches both the Dockerfile and a fresh download. Layer 9 removes the archive from the merged filesystem. The installed collection has the same 211 regular files and 10 symlinks as the layer archive. All 219 manifest entries checked against their SHA-256 values, including the resolved link contents. The upstream tag resolves to `e54b8bf68f583f2324861a8cb113d4f1bb20f3de`. The 209 regular payload files and all 10 symlinks match that tag. The tag also contains the collection build input `galaxy.yml`, and the Galaxy build generates `MANIFEST.json` and `FILES.json`. Preserve the exact build input, the GPL and PSF notices, the source snapshot and its mapping to the lower-layer archive. [Collection license information](https://github.com/ansible-collections/ansible.posix/blob/2.1.0/README.md#license-information) · [Tagged collection build metadata](https://github.com/ansible-collections/ansible.posix/blob/e54b8bf68f583f2324861a8cb113d4f1bb20f3de/galaxy.yml)

## Reproduce the checks

Use the saved exports with the `export_sha256` values from [the evidence](python-native-sources.json). Fresh Docker exports can serialize equivalent images differently. Verify the SHA-256 first when working from the recorded exports. Use the same image IDs and check the same file bytes if regenerating an export. Keep the downloaded archives in a temporary directory while comparing hashes and bytes.

```sh
shasum -a 256 "$current_export" "$compat_export"
jq -r '.python_releases[] | .name as $name | .version as $version |
  .source, (.wheels | .[]) | [$name, $version, .sha256, .url, .filename] | @tsv' \
  docs/audit/python-native-sources.json
```

For each listed Python archive, download the URL and run `shasum -a 256` on the file. Check the SHA-256 against the version's `pypi_release_json` and the same project and version in [the lock](../../requirements.lock) for the application dependencies. With `tar -xOf` and `unzip -p`, hash the listed source, notice, binary and SBOM members. Compare the wheel's hashed members against the installed `RECORD` and actual bytes from the profile's export. Use `manifest.json` to open each inner layer tar in order as in [the collection archive check](README.md#reproduce-the-local-checks), and apply layer whiteouts to reconstruct the installed path. Wheel `RECORD` encodes file digests as URL-safe base64 without padding.

The selected Runner check below verifies the sdist and wheel members with the recorded source and installed hashes after the archive SHA-256 checks. To verify the original image, read the same callback path and its installed distribution's `RECORD` from the saved layer tar, rooted at `usr/local/lib/python3.13/site-packages/` or `usr/local/lib/python3.12/site-packages/`.

```sh
tar -xOf "$archives/ansible_runner-2.4.3.tar.gz" \
  ansible_runner-2.4.3/src/ansible_runner/display_callback/callback/awx_display.py |
  shasum -a 256
unzip -p "$archives/ansible_runner-2.4.3-py3-none-any.whl" \
  ansible_runner/display_callback/callback/awx_display.py |
  shasum -a 256
```

For Rust, use each `crate_sources` name and version with `crate_archive_url_template`. Compare the archive SHA-256 with that wheel's embedded SBOM and the matching package in the source tar's `Cargo.lock`. Use `strings -a` on the extracted native extensions to compare the Rust compiler commit strings and the CFFI symbol. For the collection, compare the Galaxy and source archives with `tar -tvf` for link targets and `tar -xOf` for regular file contents. In the actual image, compare the layer 8 archive, the layer 9 whiteout and the collection installed under `opt/collections`.

The exact archive and file hashes can identify the inputs to a distribution bundle. Before distributing an image, have the final notice bundle and the provision of corresponding source reviewed for the selected digest and platform, including applicable build inputs and the Runner licensing question. [GPLv3 sections 1 and 4–6](https://www.gnu.org/licenses/gpl-3.0.en.html) · [Apache License 2.0 section 4](https://www.apache.org/licenses/LICENSE-2.0)
