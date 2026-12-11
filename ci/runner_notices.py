"""Collect exact upstream Runner and Base64io source and notices for a candidate."""

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen

SOURCES = {
    "ansible_runner-2.4.3.tar.gz": (
        "ansible-runner",
        "2.4.3",
        "5f3025529bb968fdc3b627457dd8d418dbf9d53bc73735d50e69c28544d53031",
    ),
    "base64io-1.0.3.tar.gz": (
        "base64io",
        "1.0.3",
        "24f2d0fe765c35339e1b2d33aa95f9137b1b765b594164fad1016c15827a7073",
    ),
}


def fetch(url, expected):
    with urlopen(url, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Upstream source or notice digest mismatch")
    return data


def collect(target):
    files = {}
    for name, (package, version, expected) in SOURCES.items():
        with urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as response:
            records = json.load(response)["urls"]
        (url,) = [record["url"] for record in records if record["filename"] == name]
        files[name] = fetch(url, expected)
    files["base64io-NOTICE"] = fetch(
        "https://raw.githubusercontent.com/aws/base64io-python/87b1982/NOTICE",
        "3a71465d3551dc531075e26c85b422f883d48123f5feb1cfedf0d1010e24a9c8",
    )
    files["GPL-3.0.txt"] = Path("LICENSE").read_bytes()
    files["runner-license-review.md"] = Path("docs/audit/runner-license-review.md").read_bytes()
    with tarfile.open(target, "w") as archive:
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))


if __name__ == "__main__":
    collect(sys.argv[1])
