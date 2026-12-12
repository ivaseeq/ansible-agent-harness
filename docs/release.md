# Release rehearsal and licensing

GitHub Actions builds and tests a private candidate, exports the tested
artifacts and records their digests. A separate manual workflow verifies
the owner's signed decision before promotion. [CI checks](ci.md)

## Rehearse a release

1. Update the version in [`pyproject.toml`](../pyproject.toml). Both MCP modes read their advertised version from the installed Harness distribution. Prepare the version's entries in the [changelog](../CHANGELOG.md). Record any changes to the documented interface or pinned environments.
2. Run the [local CI checks](ci.md) on the candidate revision. GitHub Actions also has a manual dispatch where enabled. Select the candidate ref and enter its `release_version` as `X.Y.Z`, matching the package version without a `v` prefix.
3. Check that both Python jobs pass. The matrix checks installed-wheel stdio and the PEP 639 license metadata and file in the sdist and wheel. The primary job runs the full suite, including fixed-image E2E and catalog tests that prepare both profiles and exercise discovery, preview and trial writes. It also prepares the candidate during a manual rehearsal. Record the source revision, check results, image identities and platforms, and archive SHA-256 checksums. The local CI commands print the archive hashes and `current` identity before cleanup. For a local image rehearsal, also build `compat` with `docker build --target compat --tag ansible-agent-harness:ci-compat-local .` and inspect its identity with the same format as `current`. A GitHub-hosted runner discards its build products when it exits. [GitHub CI workflow](../.github/workflows/ci.yml) · [PEP 639](https://peps.python.org/pep-0639/)
4. Review and [promote](#promoting-a-tested-candidate) the exact artifacts from the successful CI run. Publish only the bytes whose SHA-256 digests match the approved manifest. Treat each new version or rebuild as a separate candidate, even from the same commit. Repeat the full checks and obtain fresh approval before promotion. [PyPA packaging flow](https://packaging.python.org/en/latest/flow/) · [OpenSSF build and release controls](https://baseline.openssf.org/versions/2026-08-28#build-and-release)

## Review the publication inputs

- Confirm which source, branches, tags, assets, and repository features the owner intends to expose. Review GitHub's visibility effects before a change. Check runner availability and plan features separately from the visibility decision. Confirm an operational private reporting route. [Repository visibility](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility) · [GitHub Actions billing and usage](https://docs.github.com/en/actions/concepts/billing-and-usage) · [Security policy](../SECURITY.md)
- Scan all refs and history intended for exposure, including the candidate tree. Review unexpected files and metadata in the exact sdist and wheel, and in the actual image config and distributed layers for each selected platform. Include any SBOM, source bundle, and release attachment in this review. A local scan covers what was inspected. GitHub's scanning features have their own repository and plan requirements. If the review finds a live credential, revoke or rotate it before release and resolve where it appeared. [GitHub secret scanning](https://docs.github.com/en/code-security/concepts/secret-security/secret-scanning) · [Gitleaks](https://github.com/gitleaks/gitleaks/tree/v8.30.1)
- Complete the licensing review for each selected artifact and record the source revision and hashes or digests that the review covers. [Third-party notices and distribution review](third-party-notices.md)

### Check the package and its documentation

Block promotion until all three checks pass for the same candidate revision.

- **Help and examples.** Read the README from the wheel and sdist metadata
  outside the checkout. Verify that recipients can follow each documentation
  link and obtain each referenced example, including the API error guide and
  analyzer examples. Use bundled files or accessible, revision-specific links.
  A link that works only in the checkout or depends on a future tag fails.
- **Version.** Match the intended release version against `pyproject.toml`,
  the changelog, both archives’ metadata and the installed launcher's MCP
  version. Reject a version already published with different contents.
- **Worker compatibility.** Compare the installed wheel's
  [source fingerprint](../ansible_agent_harness/fingerprint.py) with
  `environment_info.source_fingerprint` for every candidate worker image.
  A missing or unequal fingerprint fails even when versions match. Record the
  matching fingerprint alongside the Git revision, archive hashes and image
  digests. If fingerprints differ, reject the candidate and restart at step 2.

### Review the worker images

1. Select the exact profile, OCI platform manifest and digest for each image to be distributed. Inventory all conveyed layers and any attached attestations, including files hidden by later layers. Record the base image and its platform digest. Publish an SBOM for each selected platform as part of an authorized release. [CNCF container image guidance](https://github.com/cncf/foundation/blob/main/policies-guidance/container-image-guidance.md)
2. Record, per component, the verified source and notice files, the evidence connecting those files to the shipped bytes, and any missing materials. Include the build and installation scripts and patches when required by the applicable license. Verify required license and copyright notices, including vendored and native dependencies. The local arm64 bundle carries actual source and notice files and has an offline verifier. [Local audit](audit/README.md) · [Source and notice bundle](audit/source-notice-bundle.md) · [Third-party notices](third-party-notices.md)
3. If distributing GPLv3 object code under section 6(d), verify equivalent access to the matching Corresponding Source at no additional charge. Test the instructions next to the object code from a recipient's perspective. If a separate server provides the source, verify the directions and record who maintains its availability. A source-image reference tied to the platform digest is one way of identifying the source materials. The current profiles use Docker Official Python images. The audit found BuildKit provenance and did not identify a DHI Image Sources attestation in the inspected exports and base indices. [GNU GPLv3 sections 1 and 6](https://www.gnu.org/licenses/gpl-3.0.en.html) · [Docker DHI Image Sources](https://docs.docker.com/dhi/explore/security-concepts/attestations/#image-attestations)

The current audit records local Linux arm64 evidence. The hosted x86-64 job and a usable private security reporting route are pending verification. Review those separately from the arm64 source and notices before release. [CI status](ci.md) · [Private reporting policy](../SECURITY.md)

## Publish a Python package after authorization

If the owner authorizes PyPI distribution, use Trusted Publishing from a dedicated GitHub Actions workflow. For a first release on PyPI, register a pending publisher. For an existing PyPI project, add a publisher in its settings. In either case, specify the exact repository owner, repository, workflow filename, and environment. Where the GitHub plan supports it, protect that environment with a required independent reviewer. Limit `id-token: write` to the publishing job and pass that job only the approved, checksum-verified sdist and wheel. Keep build and test jobs without publishing credentials. Publisher registration and release automation require separate owner authorization. [First PyPI release](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) · [Existing PyPI project](https://docs.pypi.org/trusted-publishers/adding-a-publisher/) · [PyPI Trusted Publishing security model](https://docs.pypi.org/trusted-publishers/security-model/) · [GitHub deployment environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

## Versioning

The public interface includes the documented MCP tools and result fields and codes, the stdio launcher options, and the approval command. While the major version is zero, describe breaking changes in the changelog and include migration steps if needed. After 1.0, use SemVer major releases for incompatible changes, minor releases for backward-compatible additions and deprecations, and patch releases for compatible fixes. Once published, each version identifies a fixed set of release contents. [Semantic Versioning 2.0.0](https://semver.org/)

## Dependency updates

Review the declared bounds and build dependencies in `pyproject.toml` and the Python-specific Ansible Core pins in `requirements-profiles.in`. Update the image digests, collection archive checksum, and expected profile versions in `examples/environments.json` as applicable. Regenerate the Python wheel and source hashes from PyPI, then review the diff and run both profile tests and both advisory checks.

```sh
uv pip compile pyproject.toml --group build --python-version 3.12 --universal \
  --constraint requirements-profiles.in --default-index https://pypi.org/simple \
  --generate-hashes --no-emit-index-url --no-header --output-file requirements.lock
```

## Licensing review before publication

Harness source code is licensed under `GPL-3.0-or-later` as approved by the owner. The root `LICENSE` and package metadata record that choice. The audited sdist and wheel declare external dependencies and contain Harness source or modules and its license. Container images carry the Python base, Ansible, dependencies, and in `compat` a Galaxy collection. Before approving image distribution, complete the notice and corresponding-source review for every platform and digest selected for release. [Project license](../LICENSE) · [Third-party notices and audit evidence](third-party-notices.md)

## Promoting a tested candidate

Dispatch CI on the intended main commit with its package version. The
`release-candidate` artifact carries the tested wheel, sdist, two OCI archives
and a manifest. The artifact also contains per-image inventories of Debian source package versions, installed Python notice hashes, native extension hashes and embedded OpenSSL and LibYAML versions. A separate tar contains the exact Runner and Base64io source distributions, the upstream Base64io notice and GPL text. The native package archive includes the locked sdists and a map from each installed ELF extension to an exact matching upstream wheel member on the candidate platform. CI compares the installed callback, vendored Base64io and Runner license bytes with the reviewed fingerprints. CI extracts the image IDs from the successful catalog tests
and checks the configuration digest in each exported archive. The CI run must
finish successfully in both Python jobs.

Review the filenames, digests, registry destinations and GitHub tag in
`manifest.json`. Review the corresponding-source and notice archive against
these exact platform images. Make the reviewed archive available to recipients
at its approved HTTPS URL. The older arm64 audit documents different images.

Configure the repository variable `RELEASE_OWNER_PUBLIC_KEY` with the owner's
Ed25519 public key (type and base64 key). Configure the PyPI Trusted Publisher
for this repository, `promote.yml` and the `release` environment. Protect the
main branch and the release environment with the organization's deployment
controls. Keep the private signing key with the release owner.

The owner signs the following statement after reviewing the destination and
digest of every artifact. These commands produce the signature input for the
manual promotion workflow.

```sh
printf 'candidate=%s\nmanifest=%s\nsource_url=%s\nsource_sha256=%s\n' \
  "$run_id" "$manifest_sha256" "$source_url" "$source_sha256" > statement
ssh-keygen -Y sign -f "$owner_key" -n ansible-harness-release-v1 statement
base64 < statement.sig | tr -d '\n'
```

Dispatch **Promote verified candidate** on the same main commit with the run ID,
manifest digest, source URL, source digest and signature. Verification happens
in a read-only job. The publication job consumes its checked bytes, preserves
the approved OCI manifests, verifies PyPI's file digests and attaches the
Python packages and signed receipt to the GitHub Release.
