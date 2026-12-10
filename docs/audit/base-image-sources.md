# Source evidence for the audited Linux arm64 base images

The 2026-12-09 audit ties both local Harness workers to exact Docker Official Images bases and the same Debian 13.8 root filesystem. Each worker contains 87 Debian binary package records covering the same 61 Debian source package versions. All 193 files for those versions, totaling 313,414,265 bytes, were fetched from the Debian archive and matched the size and SHA-256 in authenticated Debian `Sources.xz` indices. The 193 files include 61 `.dsc` descriptors. Each descriptor's source name, version and child file checksums matched its index entry. [Worker inventory](image-license-evidence.json) · [Digests, verified origins and file list](base-image-sources.json) · [Debian source package format](https://www.debian.org/doc/debian-policy/ch-source.html)

## Base image identity

| Worker | CPython | Docker Official Images `linux/arm64/v8` manifest | Recipe |
|---|---|---|---|
| `current` | 3.13.18 | `sha256:23b1477718ab33f0a4ce93553ba085a09ac7ea65171c7f4af028a9aca223ab5d` | [Pinned slim-trixie Dockerfile](https://github.com/docker-library/python/blob/152874b138f0b1c4699fbdcb52b174608cfbfff5/3.13/slim-trixie/Dockerfile) |
| `compat` | 3.12.16 | `sha256:d85015f061f0c189e6cc615135bf107d344b9eedcfaaf9d13c45aca0377c6a35` | [Pinned slim-trixie Dockerfile](https://github.com/docker-library/python/blob/3d7e95597e56a415d9e4abc0f15877e005d2cb2e/3.12/slim-trixie/Dockerfile) |

The `FROM` digests in the Harness Dockerfile identify image indices. The arm64 manifests selected from those indices, their configuration blobs and their four compressed layer digests were verified by SHA-256. For each profile the first four exported worker layer blobs matched those digests, and the worker's first four uncompressed `diff_ids` matched the upstream Python config. The repeat `compat` Docker export had a different outer tar SHA-256 from the earlier SBOM input. Its OCI platform manifest, config and all 12 layer digests matched the audited image. Both profiles trace to the same Debian arm64 base layer. The Debian manifest `sha256:65d15c0ac2dd6639a130a05ffaf36b9d60697ef8d07125d79aecaaa9871bc97b` also matched the embedded manifest bytes in debuerreotype's published `trixie/slim` OCI index. Its build history records debuerreotype 0.17 and a rootfs snapshot epoch of `1795392000` (2026-11-23 00:00 UTC). The artifact commit identifies the published rootfs input. The publisher notes that the generator can use a newer `debian.sh` than the release tag. [Harness Dockerfile](../../Dockerfile) · [Debian arm64 artifact OCI index](https://github.com/debuerreotype/docker-debian-artifacts/blob/657d5664bd8e7d6833fa48225b8110774cc17666/trixie/slim/oci/index.json) · [Debian image checksums and build instructions](https://docker.debian.net/)

The two Docker Official Images arm64 attestation manifests carry an SPDX SBOM and a SLSA v0.2 provenance statement. Their manifest and payload digests were checked, their subjects match the audited platform manifests, and each provenance statement names the recorded Python recipe revision and shared Debian parent. Docker documents DHI Image Sources as a separate attestation that can point to recipient source material. The reviewed Official Images indices were checked for their embedded SBOM and provenance. Their attestation bytes were verified through the pinned index and manifest digests, and no independent signing identity was authenticated for these OCI attestations. [Docker Official Images source definitions](https://github.com/docker-library/official-images/blob/master/library/python) · [BuildKit attestation storage](https://docs.docker.com/build/metadata/attestations/attestation-storage/) · [DHI source attestations](https://docs.docker.com/dhi/explore/security-concepts/attestations/)

## Debian sources and notices

The signed stable, updates and security indices agreed on the source-file hashes for the eight audited versions appearing in multiple suites. The exact stable `InRelease` and `Sources.xz` bytes also matched the official 2026-11-23 Debian snapshot. Stable contains all 61 versions. The signed stable `binary-arm64/Packages.xz` contains all 87 exact binary package, architecture, binary version, source package and source version tuples. The source audit verifies the archive bytes and the Debian packaging patches and build rules that the descriptors index. It does not independently verify each maintainer `.dsc` signature, rebuild `.deb` files, or establish that a local rebuild reproduces the distributed binaries. [Debian archive signing key fingerprints](https://ftp-master.debian.org/keys.html) · [Debian snapshot service](https://snapshot.debian.org/) · [Debian archive authentication](https://www.debian.org/doc/manuals/debian-reference/ch02.en.html#_the_debian_package_management_internals)

Reading `var/lib/dpkg/status` in layer order found 78 installed package records in the Debian layer, 81 after the initial Python base runtime dependency layer and 87 after the Python build layer. Those layer snapshots contained no installed package version absent from the final inventory. Re-reading both archived worker filesystems matched all 87 copyright SHA-256 hashes and resolved paths per worker, including three symlinked package copyright paths. Fourteen of 15 referenced common-license paths resolve. The `gzip` notice names GFDL 1.3 or later and points to an absent `GFDL-3` filename. The actual GFDL 1.3 text is present at `/usr/share/common-licenses/GFDL-1.3`, also reachable through the `GFDL` symlink. Include the actual path in recipient notices. [Package copyright policy](https://www.debian.org/doc/debian-policy/ch-docs.html#copyright-information) · [Exact copyright inventory](image-license-evidence.json)

## CPython sources and notices

The Python recipe version, `PYTHON_SHA256` and release signer agree with the corresponding Python.org tarball, and both `.tar.xz` files passed independent detached OpenPGP verification by the published release manager key. The image's standard library `LICENSE.txt` and the `ensurepip` bootstrap wheel in layer 3 match their respective source archive members byte for byte. The embedded pip wheels are 26.2.2 (`current`) and 25.0.1 (`compat`). The separately installed pip and its vendor notices are covered by the worker dependency audit. [Python 3.13.18 release](https://www.python.org/downloads/release/python-31318/) · [Python 3.12.16 release](https://www.python.org/downloads/release/python-31216/) · [Python release verification keys](https://www.python.org/downloads/metadata/pgp/) · [Worker dependency notices](../third-party-notices.md)

Both local Python bases report Expat 2.9.0 from `pyexpat` and libmpdec 2.5.1 from `_decimal`. In both profiles `ldd` showed no separate Expat or libmpdec shared library for those extensions. The verified source tarballs carry the Expat MIT notice in `Modules/expat/COPYING` and the libmpdec BSD notice at the top of `Modules/_decimal/libmpdec/mpdecimal.h`. Preserve both notices in the recipient materials for the compiled extensions. OpenSSL and SQLite are separate Debian packages in this audit. [Expat notice](https://github.com/python/cpython/blob/v3.13.18/Modules/expat/COPYING) · [libmpdec notice](https://github.com/python/cpython/blob/v3.13.18/Modules/_decimal/libmpdec/mpdecimal.h)

This evidence supports preparing a per-image source bundle and notices for these two arm64 artifacts. Before any image is conveyed, choose and verify the corresponding-source delivery method for the relevant component licenses, make the required source and build scripts available to recipients and include the actual notices. The source retrieval check does not create a recipient-facing offer or complete the worker dependency review. Audit any additional platform or selected release digest separately. [GPLv2 section 3](https://www.gnu.org/licenses/old-licenses/gpl-2.0.en.html) · [GPLv3 sections 1 and 6](https://www.gnu.org/licenses/gpl-3.0.en.html) · [CNCF container image guidance](https://github.com/cncf/foundation/blob/main/policies-guidance/container-image-guidance.md)

## Reproduce the checks

Use `docker image save` as shown in the [worker audit](README.md) to extract the exact workers without pulling or running them. Compare the first four `Layers` blobs in the saved `manifest.json` to the `[profile].registry_compressed_layer_digests_matched_worker_prefix` entries under `python_bases`, and the saved config's `rootfs.diff_ids` prefix to `registry_config_diff_ids_matched_worker_prefix`. For the registry metadata use `skopeo inspect --raw docker://docker.io/library/python@sha256:<digest>` first with `registry_index`, then with `platform_manifest`, and hash the raw response bytes. The OCI config and attestation blob contents are available from the registry `blobs/<digest>` endpoint under the same repository with anonymous pull authorization. For Debian use `docker.io/library/debian` and the recorded Debian manifest digest. To repeat the local copyright check, read the saved `/usr/share/doc` and `/usr/share/common-licenses` entries in layer order, applying OCI whiteouts, resolve links and hash their target files. [OCI layer whiteouts](https://github.com/opencontainers/image-spec/blob/v1.1.1/layer.md#whiteouts)

From the repository root, copy the stable signature and index data to a scratch directory. Obtain the Debian archive keyring from a trusted local Debian installation or verify the listed signers against Debian's published fingerprints. The audit used the `debian-archive-keyring` 2025.1 keyring copied from the exact base image and matched the verified primary signers to Debian's published key information. The snapshot is archival, so verify its signature and the recorded checksum for the selected date. Full source-payload verification transfers about 314 MB.

```sh
snapshot=https://snapshot.debian.org/archive/debian/20261123T000000Z
base_audit=$(mktemp -d)
keyring=/usr/share/keyrings/debian-archive-keyring.gpg
curl -fsSL "$snapshot/dists/trixie/InRelease" -o "$base_audit/InRelease"
curl -fsSL "$snapshot/dists/trixie/main/source/Sources.xz" -o "$base_audit/Sources.xz"
gpgv --keyring "$keyring" "$base_audit/InRelease"
```

Compare the catalog to the authenticated index, verify each upstream file with the catalog's bytes and SHA-256, and confirm the `.dsc` references. This reads each file in chunks and leaves the archives upstream. The Debian rolling mirror serves the same audited file bytes as long as it retains those versions. The recorded snapshot is available as a fallback.

```sh
python3 -I - "$base_audit" <<'PY'
import hashlib
import json
import lzma
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

work = Path(sys.argv[1])
audit = json.loads(Path('docs/audit/base-image-sources.json').read_text())
stable = audit['debian_indices']['stable']
release = (work / 'InRelease').read_bytes()
assert hashlib.sha256(release).hexdigest() == stable['inrelease_sha256']
index = (work / 'Sources.xz').read_bytes()
signed_hash, signed_size = re.search(
    rb'^\s*([0-9a-f]{64})\s+(\d+)\s+main/source/Sources.xz$',
    release.split(b'\nSHA256:\n', 1)[1], re.M,
).groups()
assert len(index) == int(signed_size)
assert hashlib.sha256(index).hexdigest() == signed_hash.decode()

def field(record, name):
    return re.search(rf'^{re.escape(name)}:[ \t]*(.*)$', record, re.M)[1]

def hashes(record):
    block = re.search(r'^Checksums-Sha256:\n((?: [^\n]+\n?)+)', record, re.M)[1]
    return {name: (int(size), sha) for sha, size, name in map(str.split, block.splitlines())}

records = {}
for record in lzma.decompress(index).decode().split('\n\n'):
    if record:
        records[field(record, 'Package'), field(record, 'Version')] = record

for pkg in audit['debian_source_packages']:
    record = records[pkg['package'], pkg['version']]
    dist = field(record, 'Directory')
    expected = {f['name']: (f['bytes'], f['sha256']) for f in pkg['files']}
    assert dist == pkg['origins']['stable'] and hashes(record) == expected
    for name, (size, signed_sha) in expected.items():
        path = urllib.parse.quote(f'{dist}/{name}')
        try:
            data = urllib.request.urlopen(f"{stable['archive']}/{path}", timeout=60)
        except urllib.error.HTTPError as error:
            if error.code not in {404, 410}:
                raise
            data = urllib.request.urlopen(f"{audit['debian_base']['snapshot']}/{path}", timeout=60)
        with data:
            if name.endswith('.dsc'):
                dsc = data.read(size + 1)
                assert len(dsc) == size and hashlib.sha256(dsc).hexdigest() == signed_sha
                descriptor = dsc.decode()
                assert field(descriptor, 'Source') == pkg['package']
                assert field(descriptor, 'Version') == pkg['version']
                assert hashes(descriptor) == {n: v for n, v in expected.items() if n != name}
            else:
                sha = hashlib.sha256()
                received = 0
                while chunk := data.read(1024 * 1024):
                    received += len(chunk)
                    assert received <= size
                    sha.update(chunk)
                assert (received, sha.hexdigest()) == (size, signed_sha)
print('Verified all catalog source payloads')
PY
```

For CPython, use the `source`, `source_sha256` and `signature_sha256` entries for each profile. Fetch the `source` URL and its `.asc` companion, check both SHA-256 hashes and verify the detached signature using `gpgv --keyring <verified-release-manager-keyring> <archive>.asc <archive>`. Use the fingerprint stored in the audit and corroborate it with Python.org's published release manager key. Compare the embedded notice and bootstrap wheel files to the recorded tar members with `tar -xOf <archive> <member>` piped to `shasum -a 256`. The tar member paths start with `Python-<version>/`. [Python OpenPGP verification](https://www.python.org/downloads/metadata/pgp/)
