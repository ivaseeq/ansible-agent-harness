#!/usr/bin/env python3
"""Seal or independently verify the local Harness arm64 source and notice bundle."""

import argparse
import hashlib
import json
import re
from pathlib import Path

PROFILES = ("current", "compat")
COMPONENTS = {"base", "collection", "evidence", "harness", "native", "python", "runner"}
SCOPES = {"shared", *PROFILES}
BASE_METADATA = {"README.md", "base-image-sources.json", "source-downloads.json", "verify-base.py"}
CATALOGS = (
    "image-license-evidence.json",
    "base-image-sources.json",
    "python-native-sources.json",
    "source-bundle-extras.json",
)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def select_files(root):
    files = {}
    for item in sorted(root.rglob("*")):
        path = item.relative_to(root)
        require(not item.is_symlink(), f"Unexpected symlink: {path}")
        if item.is_dir():
            continue
        if path.parts in {(f"{profile}.json",) for profile in PROFILES}:
            continue
        scoped = len(path.parts) >= 3 and path.parts[0] in COMPONENTS and path.parts[1] in SCOPES
        base_metadata = (
            len(path.parts) == 2 and path.parts[0] == "base" and path.name in BASE_METADATA
        )
        require(item.is_file() and (scoped or base_metadata), f"Unexpected bundle member: {path}")
        files[path.as_posix()] = {"bytes": item.stat().st_size, "sha256": digest(item)}
    return files


def recorded_digests(records):
    return {record["sha256"] for record in records}


def matched(required, actual, label):
    missing = set(required) - actual
    require(
        not missing, f"{label} missing {len(missing)} required digest(s): {sorted(missing)[:4]}"
    )


def part_digests(files, component, package=None):
    return {
        record["sha256"]
        for name, record in files.items()
        if (parts := name.split("/"))[0] == component and (package is None or parts[2] == package)
    }


def verify_membership(files, profile, image, base, native):
    harness = part_digests(files, "harness")
    matched(image["embedded_build_inputs"].values(), harness, f"{profile} Harness source")
    expected_base = {
        artifact["sha256"]
        for package in base["debian_source_packages"]
        for artifact in package["files"]
    }
    expected_base.update(package["copyright"]["sha256"] for package in image["debian_packages"])
    expected_base.update(
        notice["sha256"] for notice in image["common_license_files"] if notice["sha256"]
    )
    interpreter = base["python_bases"][profile]
    cpython = interpreter["cpython"]
    expected_base.update(
        [
            cpython["source_sha256"],
            cpython["signature_sha256"],
            cpython["license_sha256"],
            interpreter["recipe_sha256"],
            base["debian_signing_keyring"]["sha256"],
        ]
    )
    expected_base.update(
        notice["member_sha256"] for notice in cpython["bundled_native_notice_sources"].values()
    )
    stable = base["debian_indices"]["stable"]
    expected_base.update([stable["inrelease_sha256"], stable["sources_xz"]["sha256"]])
    matched(expected_base, part_digests(files, "base"), f"{profile} base image material")

    publications = {
        (package_name(entry["name"]), entry["version"]): entry
        for entry in native["python_releases"]
        if profile in entry["wheels"]
    }
    checked = set()
    for package in image["python_distributions"]:
        name = package_name(package["name"])
        if name == "ansible-agent-harness":
            continue
        key = (name, package["version"])
        publication = publications[key]
        expected = {publication["source"]["sha256"]}
        expected.update(recorded_digests(package["license_or_notice_files"]))
        if name == "ansible-runner":
            expected.add(image["runner_awx_display"]["sha256"])
            actual = part_digests(files, "runner")
        else:
            actual = part_digests(files, "python", "-".join(key))
        if name in {"lockfile", "pip"}:
            expected.update(publication["source"]["selected_member_sha256"].values())
        matched(expected, actual, f"{profile} {name} source and notices")
        checked.add(key)
    require(
        checked == publications.keys(), f"{profile} Python inventory differs from source catalog"
    )

    expected_native = set()
    for entry in native["crate_sources"].values():
        expected_native.add(entry["sha256"])
        expected_native.update(entry["archive_notice_members"].values())
    for entry in native["rust_source_archives"]:
        expected_native.update([entry["source_sha256"], entry["release_manifest_sha256"]])
        expected_native.update(entry["notice_member_sha256"].values())
    for component in native["native_dependency_sources"].values():
        for entry in component.values():
            if isinstance(entry, dict) and "sha256" in entry:
                expected_native.add(entry["sha256"])
                expected_native.update(entry.get("notice_member_sha256", {}).values())
    matched(expected_native, part_digests(files, "native"), f"{profile} native source material")

    collection = native["collection"]
    collection_files = part_digests(files, "collection")
    if profile == "compat":
        matched(
            [
                collection["galaxy_archive"]["sha256"],
                collection["preferred_source_tag"]["sha256"],
                *collection["notice_and_build_file_sha256"].values(),
            ],
            collection_files,
            "compat Galaxy collection",
        )
    else:
        require(not collection_files, "current unexpectedly includes the Galaxy collection")
    matched(
        [image["spdx"]["compressed_sha256"]], part_digests(files, "evidence"), f"{profile} SBOM"
    )
    return len(checked)


def run(root, seal, reference):
    evidence = root / "evidence" / "shared"
    if reference is not None:
        for name in CATALOGS:
            require(
                digest(reference / name) == digest(evidence / name),
                f"Audit catalog differs: {name}",
            )
    inventory, base, native, extras = (read_json(evidence / name) for name in CATALOGS)
    files = select_files(root)
    for path, expected in extras.items():
        require(
            files.get(path, {}).get("sha256") == expected, f"Supplemental material differs: {path}"
        )
    manifests = {}
    summary = []
    for profile in PROFILES:
        selected = {
            name: record
            for name, record in files.items()
            if name.count("/") == 1 or name.split("/")[1] in {"shared", profile}
        }
        data = inventory["images"][profile]
        matched(
            [inventory["dockerfile_sha256"]],
            part_digests(selected, "harness"),
            f"{profile} Dockerfile",
        )
        packages = verify_membership(selected, profile, data, base, native)
        identity_keys = ("docker_image_id", "oci_platform_manifest_digest", "platform")
        identity = {key: data[key] for key in identity_keys}
        require(
            identity == {key: native["images"][profile][key] for key in identity_keys}
            and identity["docker_image_id"] == base["python_bases"][profile]["worker_id"],
            f"{profile} source inventories disagree on image identity",
        )
        manifests[profile] = {
            "format": 1,
            "profile": profile,
            **identity,
            "files": selected,
        }
        summary.append(
            f"{profile}: {len(selected)} files, {packages} third-party Python releases, "
            f"platform manifest {identity['oci_platform_manifest_digest']}"
        )

    for profile, manifest in manifests.items():
        path = root / f"{profile}.json"
        if seal:
            with path.open("x", encoding="utf-8") as stream:
                json.dump(manifest, stream, indent=2)
                stream.write("\n")
        else:
            require(read_json(path) == manifest, f"{profile} file manifest differs")
    print("\n".join(summary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seal", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--reference", type=Path, help="trusted checkout audit catalog directory")
    args = parser.parse_args()
    if args.action == "seal" and args.reference is None:
        parser.error("seal requires --reference to a trusted audit catalog")
    try:
        run(args.directory, args.action == "seal", args.reference)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Bundle verification failed: {error}\n")


if __name__ == "__main__":
    main()
