"""Describe exactly which tested files and destinations the release owner approves."""

import argparse
import hashlib
import json
import posixpath
import re
import stat
import subprocess
import tarfile
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path

MAX_METADATA = 1024 * 1024


def check_version(stream, size, version):
    if not 0 < size <= MAX_METADATA:
        raise ValueError("Invalid release metadata size")
    data = stream.read(MAX_METADATA + 1)
    headers = BytesHeaderParser().parsebytes(data)
    if len(data) != size or headers.defects or headers.get_all("Version") != [version]:
        raise ValueError("Expected exactly one Version matching the release manifest")


def check_distributions(wheel, source, version):
    root = f"ansible_agent_harness-{version}"
    with zipfile.ZipFile(wheel) as archive:
        entries = [i for i in archive.infolist() if i.filename.endswith(".dist-info/METADATA")]
        if len(entries) != 1 or entries[0].filename != f"{root}.dist-info/METADATA":
            raise ValueError("Expected one canonical wheel METADATA")
        if stat.S_IFMT(entries[0].external_attr >> 16) not in (0, stat.S_IFREG):
            raise ValueError("Expected regular wheel METADATA")
        with archive.open(entries[0]) as stream:
            check_version(stream, entries[0].file_size, version)

    # Setuptools also writes a nested .egg-info/PKG-INFO. Only the root is authoritative.
    with tarfile.open(source, "r|gz") as archive:
        found = False
        for member in archive:
            if not re.fullmatch(r"[^/]+/PKG-INFO", posixpath.normpath(member.name)):
                continue
            if found or member.name != f"{root}/PKG-INFO" or not member.isfile():
                raise ValueError("Expected one regular sdist PKG-INFO")
            with archive.extractfile(member) as stream:
                check_version(stream, member.size, version)
            found = True
        if not found:
            raise ValueError("Missing sdist PKG-INFO")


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
    check_distributions(directory / wheel, directory / source, version)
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
