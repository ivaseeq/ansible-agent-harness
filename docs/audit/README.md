# Local image license evidence

The 2026-12-09 audit covers the Debian 13.8 `linux/arm64` images built before the release documentation was finalized. The inventory records the Docker image IDs, OCI platform manifests, build input SHA-256 digests, and installed versions. Run the same review against each image digest and architecture selected for distribution.

| Profile | Docker image ID | Runtime | SBOM |
|---|---|---|---|
| `current` | `sha256:8f83db4506e3db68118f16ad314f42b912e21505da213fd1a3d959a225842c04` | CPython 3.13.18 and Ansible Core 2.20.12 | [SPDX 2.3 JSON, gzip](current.spdx.json.gz) |
| `compat` | `sha256:fc58216ce7980d50e71e5634944d50948ee281d5a4ca3c7b31bd0995f1bcfeba` | CPython 3.12.16, Ansible Core 2.19.15, and `ansible.posix` 2.1.0 | [SPDX 2.3 JSON, gzip](compat.spdx.json.gz) |

The saved archives inspected by the SBOM generator, layer inspection, and secret scan had these SHA-256 values.

| Profile | Export SHA-256 | Layers | Regular files in layers |
|---|---|---:|---:|
| `current` | `a793bc05a47c9ed44dde8e004242191837a6568b1117783c673f077e4e1080e8` | 10 | 9,556 |
| `compat` | `7f9bc1c5a22716a8f822157ab8aba2273dea29a3162a5ce1447c060023348d6d` | 12 | 9,740 |

[Image license evidence](image-license-evidence.json) records the metadata and file hashes from each image. Each image contained 87 installed Debian packages with readable copyright files and 44 top-level Python distributions, including Harness and pip. All these packages and versions matched the Syft output. Syft produced 160 package records per image, including vendored and duplicate detections, and both documents passed the SPDX 2.3 JSON Schema. The supplemental inventory covers the Galaxy collection, native wheel contents that the scanner missed, and paths to the license materials. [Debian copyright policy](https://www.debian.org/doc/debian-policy/ch-docs.html#copyright-information) · [SPDX 2.3 schema](https://github.com/spdx/spdx-spec/blob/v2.3/schemas/spdx-schema.json)

The source audit records verified archives and their relationship to these images. It covers the Debian and CPython base, exact Python distribution archives, native dependencies and the Galaxy collection. The reports include repeatable retrieval and comparison steps. [Debian and CPython sources](base-image-sources.md) · [Python, native and Galaxy sources](python-native-sources.md)

The local source and notice archive contains the verified payloads, a manifest for each image digest, and an offline verifier. [Bundle contents and verification](source-notice-bundle.md)

## Recover and verify the Harness source

The exported OCI indexes each contain a BuildKit SLSA provenance statement whose subject is the corresponding runtime platform manifest. The statement records the target, pinned base and a local build context. The `compat` statement also records the Galaxy download and its digest. The Git revision in the build metadata identifies the checkout's HEAD, which lacked the uncommitted build inputs. BuildKit marks the dependency list incomplete. The matching source files come from the image layers and have individual hashes in the inventory. The verifier checks the statements' content digests and subjects. The Dockerfile is checked independently against the recorded local file hash. [Docker BuildKit attestations](https://docs.docker.com/build/metadata/attestations/) · [Docker DHI Image Sources](https://docs.docker.com/dhi/explore/security-concepts/attestations/#image-attestations)

Use a preserved Docker save archive or export the same image by ID if it is still available in the local daemon. Run this from the repository root with CPython 3.12 or later and use a new temporary directory for the optional source copy. Repeat with the `compat` ID from the table above.

```sh
profile=current
image_id=sha256:8f83db4506e3db68118f16ad314f42b912e21505da213fd1a3d959a225842c04
work=$(mktemp -d)
docker image save --output "$work/$profile.tar" "$image_id"
python3 -I docs/audit/verify-image-inputs.py "$profile" "$work/$profile.tar" \
  --recover-to "$work/$profile-source"
```

The verifier checks the OCI objects reachable from the recorded image index, including its platform manifest, config, runtime layers and BuildKit statement. It also checks both forms of the SBOM hash. Use the export SHA-256 from the table to identify the original tar file itself. Each recovered copy has the eight Harness modules, the license, README, lockfile and project metadata. The verifier adds the hash-checked local Dockerfile. The installed modules and license match the source files, and the two recovered copies matched byte for byte. An offline build from the recovered files produced a wheel with all eight matching modules and the expected GPL metadata and license. Selecting the wrong image or changing a runtime layer byte each caused verification to fail. For third-party distribution, see the source and notice status. [Third-party notices](../third-party-notices.md)

To repeat the build, keep `work` and `profile` from the preceding example. Use a pre-populated uv cache for CPython 3.13.18 and the locked build dependencies. The archive produced here contains the reconstructed Harness package inputs. The metadata check uses the test script in the checkout.

```sh
source_dir="$work/$profile-source"
uv venv --offline --python 3.13.18 "$work/venv"
UV_DEFAULT_INDEX=https://pypi.org/simple uv pip install --offline \
  --python "$work/venv/bin/python" --require-hashes --only-binary=:all: \
  -r "$source_dir/requirements.lock"
uv build --offline --python "$work/venv/bin/python" --no-build-isolation \
  --out-dir "$work/dist" "$source_dir"
"$work/venv/bin/python" -I tests/check_distribution.py "$work/dist"
"$work/venv/bin/python" -I - "$source_dir" "$work/dist" <<'PY'
import sys
from pathlib import Path
from zipfile import ZipFile

source, dist = map(Path, sys.argv[1:])
wheel, = dist.glob("*.whl")
with ZipFile(wheel) as package:
    expected = {p.relative_to(source).as_posix(): p.read_bytes()
                for p in (source / "harness").glob("*.py")}
    actual = {name: package.read(name) for name in package.namelist()
              if name.startswith("harness/") and name.endswith(".py")}
    if not expected or expected != actual:
        raise SystemExit("Recovered source and wheel modules differ")
    print(f"Verified {len(expected)} recovered Harness modules in the wheel.")
PY
```

## Findings for distribution review

- `compat` contains the Ansible Galaxy archive in layer 8. Its 166,818-byte archive matches the Dockerfile SHA-256, and the layer 9 whiteout removes its path from the running container. The copy installed in `/opt/collections` declares `license_file: COPYING`, includes `PSF-license.txt`, and passed 219 file hash checks against its manifest. Both the archived and installed copies fall within the image review. [Ansible collection license information](https://github.com/ansible-collections/ansible.posix/blob/2.1.0/README.md#license-information)
- Both images include a Runner wheel declaring Apache 2.0 and an `awx_display.py` callback with a GPL-3.0-or-later header that imports Ansible Core's `CallbackBase`. Review the combination and corresponding source using the exact wheel and callback. [Runner discussion](https://github.com/ansible/ansible-runner/issues/1494) · [Debian packaging decision](https://bugs.debian.org/cgi-bin/bugreport.cgi?bug=1130233)
- `lockfile` 0.12.2 is present in both images with an MIT classifier and no installed stand-alone license file. The SHA-256-verified source archive contains `lockfile-0.12.2/LICENSE`. The `compat` pip 25.0.1 installation has pip's own license and 18 entries in its `pip/_vendor/vendor.txt`. A filename search under `_vendor` found no `LICENSE`, `NOTICE`, or `COPYING` files. The tagged pip source carries individual vendor licenses. The `current` pip 26.2.2 distribution includes paths to individual vendor licenses. [Lockfile source license](https://github.com/openstack-archive/pylockfile/blob/0.12.2/LICENSE) · [Example pip vendor license](https://raw.githubusercontent.com/pypa/pip/25.0.1/src/pip/_vendor/requests/LICENSE) · [Pip vendoring policy](https://pip.pypa.io/en/stable/development/vendoring-policy/)
- Both `cryptography` 51.0.1 wheels report OpenSSL 4.1.1 at runtime. CPython's `ssl` reports the separate Debian OpenSSL 3.5.9. Both PyYAML 6.0.4 native extensions report LibYAML 0.2.6. `ldd` showed no shared `libssl` or `libcrypto` for the cryptography extension and no shared `libyaml` for the PyYAML extension. The wheels' license paths identify their Python project licenses. Review the bundled OpenSSL and LibYAML notices and resolve the native dependency provenance and notices for CFFI and the Rust extensions. [Cryptography static wheels](https://cryptography.io/en/stable/installation/#static-wheels) · [OpenSSL 4.1.1 license](https://github.com/openssl/openssl/blob/openssl-4.1.1/LICENSE.txt) · [PyYAML 6.0.4 release](https://github.com/yaml/pyyaml/releases/tag/6.0.4) · [LibYAML license](https://github.com/yaml/libyaml/blob/master/License)
- The Debian entries record binary and source versions and copyright paths. Collect and verify the corresponding source and any required notices for the exact distributed binaries. [Debian source packages](https://www.debian.org/doc/debian-policy/ch-source.html)

## Reproduce the local checks

Use the intended local image ID and a temporary directory. The audit used Syft 1.57.2 for `darwin/arm64` and verified the downloaded scanner archive against the official checksum file and the matching SHA-256 digests published for the immutable release. The recorded verification covers checksums. Anchore also documents signature verification. [Syft 1.57.2 assets](https://github.com/anchore/syft/releases/tag/v1.57.2) · [Anchore verification instructions](https://oss.anchore.com/docs/installation/verification/)

```sh
profile=compat
image_id=sha256:fc58216ce7980d50e71e5634944d50948ee281d5a4ca3c7b31bd0995f1bcfeba
docker image inspect --format '{{.Id}} {{.Created}} {{.Os}}/{{.Architecture}}' "$image_id"
docker image save --output "$profile.tar" "$image_id"
SYFT_CHECK_FOR_APP_UPDATE=false SYFT_FILE_METADATA_SELECTION=none \
  syft scan "docker-archive:$profile.tar" --scope all-layers \
  --source-name "ansible-agent-harness-$profile" --source-version "$image_id" \
  -o "spdx-json=$profile.spdx.json"
```

Read the installed `METADATA` and `RECORD` through Python's `importlib.metadata` and get exact Debian source package identifiers with `dpkg-query`. For example, the following commands reproduce the installed Python and Debian inventory inputs without network access.

```sh
docker run --pull=never --rm --network none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --entrypoint python "$image_id" \
  -B -m pip inspect --disable-pip-version-check --no-cache-dir

docker run --pull=never --rm --network none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --entrypoint dpkg-query "$image_id" \
  -W -f='${db:Status-Status}\t${Package}\t${Architecture}\t${Version}\t${source:Package}\t${source:Version}\n'
```

Read the exported layer tarballs in `manifest.json` order. This command locates and hashes the collection archive and whiteout directly in the saved image.

```sh
python3 - "$profile.tar" <<'PY'
import hashlib
import json
import sys
import tarfile

with tarfile.open(sys.argv[1]) as image:
    [manifest] = json.load(image.extractfile("manifest.json"))
    for number, name in enumerate(manifest["Layers"], 1):
        with tarfile.open(fileobj=image.extractfile(name), mode="r|*") as layer:
            for entry in layer:
                if entry.name.removeprefix("./") in {
                    "tmp/ansible-posix-2.1.0.tar.gz",
                    "tmp/.wh.ansible-posix-2.1.0.tar.gz",
                }:
                    sha256 = hashlib.file_digest(layer.extractfile(entry), "sha256")
                    print(number, name, entry.name, entry.size, sha256.hexdigest())
PY
```
