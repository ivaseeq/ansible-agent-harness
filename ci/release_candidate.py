"""Describe exactly which tested files and destinations the release owner approves."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(directory, version, commit, repo):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(
        r"[0-9a-f]{40}", commit
    ):
        raise ValueError("Invalid release version or commit")
    if repo != "ivaseeq/ansible-agent-harness":
        raise ValueError("Unknown release destination")
    wheel = f"ansible_agent_harness-{version}-py3-none-any.whl"
    source = f"ansible_agent_harness-{version}.tar.gz"
    result = {
        "commit": commit,
        "version": version,
        "pypi": "https://pypi.org/project/ansible-agent-harness/",
        "release": f"https://github.com/{repo}/releases/tag/v{version}",
        "files": {},
        "images": {},
    }
    names = {
        wheel,
        source,
        "current.oci.tar",
        "compat.oci.tar",
        "current-runtime.json",
        "compat-runtime.json",
        "runner-source-notices.tar",
        "native-package-sources.tar",
    }
    if {p.name for p in directory.iterdir()} - {"manifest.json"} != names:
        raise ValueError("Candidate files differ from the release manifest")
    for name in sorted(names):
        if (directory / name).is_symlink() or not (directory / name).is_file():
            raise ValueError("Candidate artifact must be a regular file")
        result["files"][name] = file_digest(directory / name)
    for profile in ("current", "compat"):
        archive = "oci-archive:" + str(directory / f"{profile}.oci.tar")
        raw = subprocess.check_output(["skopeo", "inspect", "--raw", archive])
        result["images"][profile] = {
            "destination": f"ghcr.io/{repo}:{version}-{profile}",
            "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
            "configuration": json.loads(raw)["config"]["digest"],
        }
    return (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("version")
    parser.add_argument("commit")
    parser.add_argument("repository")
    args = parser.parse_args()
    print(manifest(args.directory, args.version, args.commit, args.repository).decode(), end="")
