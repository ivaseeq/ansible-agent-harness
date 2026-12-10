# Native source and notice bundle review

This review covers the two audited `linux/arm64` images in the [image inventory](README.md). Both Docker archives passed the OCI checks. The recovered `current` archive serializes the same verified OCI objects differently from the original export. The review read the six ELF extensions and four embedded SBOM files from each archive; all 20 members matched the recorded wheel-member hashes. It did not run an image or execute the downloaded source.

## Materials staged for both profiles

| Local bundle path | Verified contents |
|---|---|
| `native/shared/crates/` | 141 distinct registry archives. Each SHA-256 matches the installed Cargo SBOM and an exact Python source distribution's `Cargo.lock`. A crate can belong to more than one wheel. [Cargo registry checksums](https://doc.rust-lang.org/cargo/reference/registry-index.html) |
| `native/shared/rust/` | Rust standard-library source archives for 1.100.1, 1.100.0 and 1.99.0. Each release manifest identifies the compiler commit found in the ELF, the source URL and the matching archive SHA-256. [Rust source component](https://rust-lang.github.io/rustup/concepts/components.html) |
| `native/shared/libraries/` | OpenSSL 4.1.1, both the LibYAML 0.2.6 release and exact Git snapshot, and the libffi 3.4.6 tag snapshot. The corresponding CFFI and PyYAML build recipes, and selected PyCA workflow, requirements and scripts, are in `native/shared/build-inputs/`. [OpenSSL release](https://github.com/openssl/openssl/releases/tag/openssl-4.1.1) · [LibYAML release](https://github.com/yaml/libyaml/releases/tag/0.2.6) · [CFFI wheel build recipe](https://github.com/python-cffi/cffi/blob/fd33e7700f0ebafe6f30bd5053f13327221b77a2/.github/workflows/ci.yaml#L164-L201) |
| `native/shared/notices/` | 510 copied notice, copyright and authorship files and references, including 241 from the Rust standard-library archives and their vendored sources. The full source archives remain present; selecting named notice files does not remove in-file notices or establish that the separate notice directory is exhaustive. |
| `native/{current,compat}/elf-inspection.json` | Per-image extension and wheel-member identities, dynamic dependencies, C symbols, Rust compiler commits and partial Cargo path/namespace evidence. |

The [archive and member catalog](python-native-sources.json) records the expected SHA-256 values. The extra notice index records archive paths, members and their hashes. The supplemental `r-efi` source snapshot comes from the [VCS commit recorded in the crate](https://codeload.github.com/r-efi/r-efi/tar.gz/db87f6c8c6346d66750b5bda6befebafa0dc0c4c) (SHA-256 `6d44e3a63469ca23e3228b53bf2b02adc6bffb12b6a60f62d330da6b1abf598f`); its `README.md` and `AUTHORS` matched the packaged references. The latter includes the MIT permission and copyright notice. The wit-bindgen-rt notice files come from the source commit recorded in that crate. Selected PyCA build files came from its [pinned source snapshot](https://codeload.github.com/pyca/cryptography/tar.gz/0221b028c126b682abadbc37f56f6ca2a2a453f3) (SHA-256 `709dddb7dc579c7d463073e1ce10838cdb4078546bce8a3720a0069276b8ec8c`); the wheel workflow also matched the raw file at that commit.

## What the binary evidence proves

| Extension | Positive evidence |
|---|---|
| cryptography | Defines `OpenSSL_version` and `OSSL_PROVIDER_load`, has no `DT_NEEDED` for `libssl` or `libcrypto`, and contains the OpenSSL 4.1.1 version string. The OpenSSL SBOM records the archive SHA-256 and Linux aarch64 build flags. This is distinct from Debian's shared OpenSSL. |
| PyYAML | Defines `yaml_parser_initialize` and `yaml_emitter_initialize`, has no `DT_NEEDED` for `libyaml`, and contains the `0.2.6` string, consistent with the earlier runtime check and the [static build at the release commit](https://github.com/yaml/pyyaml/blob/575f0e87bcc3b95f4df8da4aaddb0bef4e4553fc/packaging/build/libyaml.sh). |
| CFFI | Defines the recipe's `cffistatic_ffi_call` symbol and has no `DT_NEEDED` for `libffi`. The 3.4.6 identification comes from the pinned source in the release recipe, not a version string in the ELF. |
| Rust-bearing extensions | The Cargo SBOMs list 33, 101 and 17 registry packages for cryptography, pydantic-core and rpds-py, respectively. Each profile's ELF preserves versioned source paths for 9, 28 and 6 of those packages. Defined-symbol names refer to 10 and 7 unique Cargo names for cryptography and rpds-py; pydantic-core has no full symbol table. Each method gives partial positive evidence, not an exhaustive linker map. |

The staged set deliberately preserves all 141 registry archives, not only those with surviving ELF paths or names. The exact `getrandom` 0.3.3 manifest declares `r-efi` for UEFI with the EFI RNG backend and `wasi` for wasm32 WASI p2, where the latter declares `wit-bindgen-rt`. These dependency edges do not select those crates for Linux aarch64. Missing symbols or path strings cannot prove absence: LTO, inlining, symbol stripping and build-time macro code can erase these traces.

## Repeat and interpret the check

1. Verify the two OCI archives with `python3 -I docs/audit/verify-image-inputs.py PROFILE EXPORT`. Read the six ELF and four SBOM members for that profile in `manifest.json` layer order, applying whiteouts. Match the SHA-256 values against the wheel entries in the [catalog](python-native-sources.json).
2. Run `llvm-objdump --private-headers --section-headers ELF` and `llvm-nm --defined-only --demangle ELF`; use `--dynamic` for the stripped pydantic-core ELF. The audit used Apple LLVM 21.0.0. `strings -a ELF` exposes the retained Rust compiler, registry-path and some native version strings.
3. Compare each `registry+` component's SHA-256 with the package's exact sdist `Cargo.lock` and the staged `.crate`. Check each Rust manifest's `pkg.rustc.git_commit_hash` and `pkg.rust-src.target."*".xz_hash` against the ELF commit and source archive. Independently hash the selected notice members from the tar archives using `tar -xOf`.

This is a local receipt for source and notices, not approval to distribute. No upstream wheel was rebuilt. The exact static link map, full generated files and any patches from the original wheel-build containers still need confirmation. The [PyCA wheel workflow](https://github.com/pyca/cryptography/blob/0221b028c126b682abadbc37f56f6ca2a2a453f3/.github/workflows/wheel-builder.yml) refers to a tagged manylinux build image; the exact build-container digest and any changes in that image were not proven by the wheel. Before release, review complete applicable notices, build inputs and corresponding-source delivery for the exact selected image and platform. [Release checklist](../release.md#review-the-worker-images)
