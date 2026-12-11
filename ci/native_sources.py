"""Match native extensions from tested images to locked wheels and collect their sdists."""

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from packaging.tags import parse_tag
from packaging.utils import parse_wheel_filename


def download(record, lock):
    expected = record["digests"]["sha256"]
    if "--hash=sha256:" + expected not in lock:
        raise ValueError("Selected PyPI archive is absent from the project's hash lock.")
    with urlopen(record["url"], timeout=90) as stream:
        data = stream.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Native package download differs from its locked digest.")
    return data


def add(archive, name, data):
    entry = tarfile.TarInfo(name)
    entry.size = len(data)
    archive.addfile(entry, io.BytesIO(data))


def collect(directory):
    lock = Path("requirements.lock").read_text()
    saved = set()
    evidence = {}
    releases = {}
    with tarfile.open(directory / "native-package-sources.tar", "w") as archive:
        for profile in ("current", "compat"):
            info = json.loads((directory / f"{profile}-runtime.json").read_bytes())
            by_dist = {}
            for path, member in info["native_python_extensions"].items():
                by_dist.setdefault(member["distribution"], {})[path] = member["sha256"]
            evidence[profile] = {}
            for name, members in sorted(by_dist.items()):
                version = info["distributions"][name]
                if (name, version) not in releases:
                    with urlopen(
                        f"https://pypi.org/pypi/{name}/{version}/json", timeout=30
                    ) as response:
                        releases[name, version] = json.load(response)["urls"]
                records = releases[name, version]
                tags = set().union(*(parse_tag(tag) for tag in info["native_wheel_tags"][name]))
                wheels = [
                    r
                    for r in records
                    if r["packagetype"] == "bdist_wheel"
                    and parse_wheel_filename(r["filename"])[3] == tags
                ]
                for wheel in wheels:
                    contents = download(wheel, lock)
                    with ZipFile(io.BytesIO(contents)) as binary:
                        if all(
                            p in binary.namelist()
                            and hashlib.sha256(binary.read(p)).hexdigest() == h
                            for p, h in members.items()
                        ):
                            break
                else:
                    raise ValueError(f"No locked wheel matches {profile} {name} native bytes.")
                (source,) = [r for r in records if r["packagetype"] == "sdist"]
                if source["filename"] not in saved:
                    add(archive, "sdists/" + source["filename"], download(source, lock))
                    saved.add(source["filename"])
                evidence[profile][name] = {
                    "version": version,
                    "native_files": members,
                    "wheel": {
                        "filename": wheel["filename"],
                        "url": wheel["url"],
                        "sha256": wheel["digests"]["sha256"],
                    },
                    "sdist": {
                        "filename": source["filename"],
                        "url": source["url"],
                        "sha256": source["digests"]["sha256"],
                    },
                }
        add(
            archive,
            "verified-native-inputs.json",
            json.dumps(evidence, sort_keys=True, indent=2).encode(),
        )


if __name__ == "__main__":
    collect(Path(sys.argv[1]))
