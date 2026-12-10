# Local source and notice bundle

One archive contains the source and notice materials for the two audited Linux arm64 lab worker images. Each profile manifest identifies the Docker index and exact OCI platform manifest. Shared files are stored once. The archive receipt records the original audit inputs and the hashes of the archive and its profile manifests. [Archive receipt](source-bundle-receipt.json) · [Image inventory](README.md)

| Directory | Contents |
| --- | --- |
| `harness` | The twelve verified build inputs recovered from both exports. The Dockerfile hash also matched bytes decoded from the retained local BuildKit history, separately from the embedded exported provenance. |
| `base` | 193 exact Debian source files, signed Debian archive indexes, all 87 installed package copyright mappings, resolved common licenses, the two signed CPython source releases, and Python base recipes and notices. |
| `python` | Exact sdists and separate notices from the sdists and observed installed files. Runner is under its own directory. |
| `runner` | Exact 2.4.3 sdist, the Apache license, GPL text and unchanged callback, and the vendored base64io source and notice evidence. [Runner license review](runner-license-review.md) |
| `native` | Native build recipes where available, the audited source archives, Rust source and notice material for the 141-crate inventory, and evidence from the shipped ELF extensions. The crate inventory includes candidates for other targets. [Native notice review](native-notice-review.md) |
| `collection/compat` | The exact Galaxy archive from the lower image layer, the matching tagged source, `galaxy.yml`, and the collection's GPL and PSF license materials. |
| `evidence` | Frozen audit catalogs, a reference verifier, and the two image SBOMs. |

The `current` export was recovered from local BuildKit history and a retained image with the same platform manifest. The recovered in-toto statement matched the recorded SHA-256. Both exports passed the existing OCI graph and source verification. The Docker tar packing can differ across exports while all content-addressed OCI objects match the audit. The archive contains the source and notice materials. The Docker image exports remain separate.

## Verify a copy offline

Compare the archive's SHA-256 with the receipt from the audit checkout before unpacking. Open the bundle in a new directory. Its included verifier can run with CPython 3.12 or later and only the unpacked files. When the audit checkout is also available, `--reference docs/audit` verifies that the bundle catalogs match it.

```sh
(
  set -eu
  audit_checkout=/path/to/trusted/ansible-agent-harness
  expected=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["archive"]["sha256"])' \
    "$audit_checkout/docs/audit/source-bundle-receipt.json")
  printf '%s  %s\n' "$expected" ansible-harness-arm64-source-notices.tar |
    shasum -a 256 -c -
  work=$(mktemp -d)
  tar -xf ansible-harness-arm64-source-notices.tar -C "$work"
  python3 -I "$work/evidence/shared/verify-source-bundle.py" verify "$work"
  printf 'Verified files in %s\n' "$work"
)
```

The verifier checks every regular file against both profile manifests, checks component membership against the archived audit catalogs and rejects content outside the applicable profile. It requires the supplemental notices at their expected paths, even when another file holds identical license text. The audit checked a relocated copy offline and exercised a changed file, a missing required notice, and a missing Python package. With GnuPG installed, run `TMPDIR=/tmp python3 -I <verified-directory>/base/verify-base.py` to independently check the Debian and CPython signatures and the base source and notice payloads. The short temporary path avoids GnuPG agent socket path limits on macOS.

For another local assembly, use the existing [image input verifier](README.md#recover-and-verify-the-harness-source) and the [base](base-image-sources.md#reproduce-the-checks) and [Python and native](python-native-sources.md#reproduce-the-checks) source catalogs. Stage files under the component directories in the table, using `shared` or the profile name as the second path segment. Stage each SBOM under `evidence/<profile>` and the audit catalogs under `evidence/shared`. Seal with `python3 -I docs/audit/verify-source-bundle.py seal <directory> --reference docs/audit`, then verify the sealed directory and hash the archive. The seal action reads the audit catalogs in the checkout to confirm the bundle uses the same references.

## Distribution decisions

The local archive provides the verified files and identifies the remaining evidence. For a release that conveys an image, complete the Runner licensing review and determine which native build inputs and notices are required for the selected digest. Verify the source and notice delivery to a recipient under each applicable license. The hosted x86-64 workflow and the private reporting route are tracked separately. [Release checklist](../release.md#review-the-worker-images) · [GPLv3 sections 1 and 6](https://www.gnu.org/licenses/gpl-3.0.en.html) · [CNCF container guidance](https://github.com/cncf/foundation/blob/main/policies-guidance/container-image-guidance.md)
