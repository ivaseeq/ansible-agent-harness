#!/usr/bin/env python3
"""Verify an audited Docker archive and recover its exact Harness source files."""

import argparse
import gzip
import hashlib
import json
import tarfile
from pathlib import Path

AUDIT = Path(__file__).resolve().parent
REPO = AUDIT.parent.parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def blob_path(descriptor):
    algorithm, digest = descriptor["digest"].split(":", 1)
    require(algorithm == "sha256", f"Unsupported digest algorithm {algorithm}")
    return f"blobs/{algorithm}/{digest}"


def verify_blob(archive, descriptor):
    path = blob_path(descriptor)
    member = archive.getmember(path)
    require(member.isfile() and member.size == descriptor["size"], f"Wrong size at {path}")
    with archive.extractfile(member) as content:
        actual = hashlib.file_digest(content, "sha256").hexdigest()
    require(path.endswith(f"/{actual}"), f"Digest mismatch at {path}")
    return path


def read_json(archive, descriptor):
    with archive.extractfile(verify_blob(archive, descriptor)) as content:
        return json.load(content)


def verify_source_files(archive, layers, profile):
    sources = profile["embedded_build_inputs"]
    python = ".".join(profile["python_interpreter"]["version"].split(".")[:2])
    installed = f"usr/local/lib/python{python}/site-packages"
    targets = {f"opt/harness/{name}": digest for name, digest in sources.items()}
    targets.update(
        {
            f"{installed}/{name}": digest
            for name, digest in sources.items()
            if name.startswith("harness/")
        }
    )
    license_path = f"{installed}/ansible_agent_harness-0.1.0.dist-info/licenses/LICENSE"
    targets[license_path] = sources["LICENSE"]
    recovered = {}
    seen = set()
    for descriptor in layers:
        with archive.extractfile(verify_blob(archive, descriptor)) as blob:
            with tarfile.open(fileobj=blob, mode="r|*") as layer:
                for member in layer:
                    name = member.name.removeprefix("./")
                    if name not in targets:
                        continue
                    require(member.isfile() and name not in seen, f"Unexpected member {name}")
                    data = layer.extractfile(member).read()
                    require(sha256(data) == targets[name], f"Source mismatch at {name}")
                    seen.add(name)
                    if name.startswith("opt/harness/"):
                        recovered[name.removeprefix("opt/harness/")] = data
    require(seen == targets.keys(), f"Missing image files: {sorted(targets.keys() - seen)}")
    return recovered


def verify_image(path, name, profile):
    with tarfile.open(path) as archive:
        with archive.extractfile("index.json") as content:
            [root] = json.load(content)["manifests"]
        require(root["digest"] == profile["docker_image_id"], "Wrong audited image ID")
        descriptors = read_json(archive, root)["manifests"]
        (platform,) = [
            d for d in descriptors if d["digest"] == profile["oci_platform_manifest_digest"]
        ]
        system = platform["platform"]
        require(f"{system['os']}/{system['architecture']}" == profile["platform"], "Wrong platform")
        manifest = read_json(archive, platform)
        config = manifest["config"]
        require(config["digest"] == profile["oci_config_digest"], "Wrong config digest")
        require(read_json(archive, config)["config"]["User"] == "65532:65532", "Wrong image user")
        with archive.extractfile("manifest.json") as content:
            [docker_manifest] = json.load(content)
        require(docker_manifest["Config"] == blob_path(config), "Conflicting Docker config")
        require(
            docker_manifest["Layers"] == [blob_path(layer) for layer in manifest["layers"]],
            "Conflicting Docker layers",
        )

        (attestation,) = [d for d in descriptors if d != platform]
        require(
            attestation["digest"] == profile["buildkit_provenance"]["manifest_digest"],
            "Wrong BuildKit attestation manifest",
        )
        require(
            attestation["annotations"]["vnd.docker.reference.digest"] == platform["digest"],
            "Wrong BuildKit attestation reference",
        )
        provenance = read_json(archive, attestation)
        verify_blob(archive, provenance["config"])
        [statement_descriptor] = provenance["layers"]
        require(
            statement_descriptor["digest"] == profile["buildkit_provenance"]["statement_digest"],
            "Wrong BuildKit statement digest",
        )
        statement = read_json(archive, statement_descriptor)
        require(
            statement["predicateType"] == profile["buildkit_provenance"]["predicate_type"],
            "Expected BuildKit SLSA provenance",
        )
        [subject] = statement["subject"]
        require(
            subject["digest"]["sha256"] == platform["digest"].split(":")[1],
            "BuildKit statement covers a different platform image",
        )
        definition = statement["predicate"]["buildDefinition"]
        request = definition["externalParameters"]["request"]
        require(request["args"]["target"] == name, "Wrong BuildKit target")
        require(
            bool(request["locals"]) == profile["buildkit_provenance"]["local_context"],
            "Unexpected BuildKit context type",
        )
        base_digest = profile["base_image_dockerfile_reference"].split("@sha256:")[1]
        dependencies = {item["digest"]["sha256"] for item in definition["resolvedDependencies"]}
        require(base_digest in dependencies, "Pinned base absent from BuildKit dependencies")

        require(len(manifest["layers"]) == profile["archive_layer_count"], "Wrong layer count")
        return verify_source_files(archive, manifest["layers"], profile)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["current", "compat"])
    parser.add_argument("image_archive", type=Path)
    parser.add_argument(
        "--recover-to", type=Path, help="write the verified source to a new directory"
    )
    args = parser.parse_args()
    evidence = json.loads((AUDIT / "image-license-evidence.json").read_text())
    profile = evidence["images"][args.profile]
    try:
        dockerfile = (REPO / "Dockerfile").read_bytes()
        require(
            sha256(dockerfile) == evidence["dockerfile_sha256"], "Dockerfile differs from audit"
        )
        sbom = (AUDIT / profile["spdx"]["file"]).read_bytes()
        require(sha256(sbom) == profile["spdx"]["compressed_sha256"], "Compressed SBOM differs")
        require(
            sha256(gzip.decompress(sbom)) == profile["spdx"]["json_sha256"], "SBOM JSON differs"
        )
        recovered = verify_image(args.image_archive, args.profile, profile)
        if args.recover_to:
            args.recover_to.mkdir()
            for name, data in recovered.items():
                output = args.recover_to / name
                output.parent.mkdir(exist_ok=True, parents=True)
                output.write_bytes(data)
            (args.recover_to / "Dockerfile").write_bytes(dockerfile)
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        parser.exit(1, f"Verification failed: {error}\n")
    print(
        f"{args.profile}: image, layers, provenance, SBOM, and {len(recovered)} source inputs verified"
    )


if __name__ == "__main__":
    main()
