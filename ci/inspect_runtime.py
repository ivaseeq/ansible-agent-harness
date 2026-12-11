"""Record source and native component evidence in the tested platform image."""

import hashlib
import json
import platform
import subprocess
from importlib import metadata
from pathlib import Path

import yaml
from cryptography.hazmat.backends.openssl.backend import backend


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


packages = {}
native = {}
wheel_tags = {}
licenses = {}
runner = {}
for distribution in metadata.distributions():
    name = distribution.metadata["Name"]
    packages[name] = distribution.version
    for member in distribution.files or ():
        path = Path(distribution.locate_file(member))
        if not path.is_file():
            continue
        if ".so" in path.name:
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    wheel_tags[name] = [
                        line.removeprefix("Tag: ")
                        for line in distribution.read_text("WHEEL").splitlines()
                        if line.startswith("Tag: ")
                    ]
                    native[str(member)] = {"distribution": name, "sha256": checksum(path)}
        if member.name.upper().startswith(("COPYING", "LICENSE", "NOTICE")):
            licenses[str(member)] = checksum(path)
        if name.lower().replace("_", "-") == "ansible-runner" and (
            member.name in ("awx_display.py", "base64io.py", "LICENSE.md")
        ):
            runner[member.name] = checksum(path)

expected = {
    "awx_display.py": "7c185b1c1df389a0e002db7673456890b66f84f6e65fe1d8b9a084408df8a7c3",
    "base64io.py": "7ff736b99a422a13a66289d6b6b081db4f440459bc36c067fffa31d349ec7b9d",
    "LICENSE.md": "3e3f8281fb9edb7500ebed9d9f6fb008a3fce50220a4d318cf94dc9eccfb128a",
}
if runner != expected:
    raise SystemExit("Review Runner source and notices for the changed installed files.")
print(
    json.dumps(
        {
            "architecture": platform.machine(),
            "python": platform.python_version(),
            "distributions": packages,
            "native_python_extensions": native,
            "native_wheel_tags": wheel_tags,
            "installed_python_notice_hashes": licenses,
            "runner": runner,
            "cryptography_openssl": backend.openssl_version_text(),
            "libyaml": yaml._yaml.get_version_string(),
            "debian_sources": subprocess.check_output(
                [
                    "dpkg-query",
                    "-W",
                    "-f=${binary:Package}\t${source:Package}\t${source:Version}\n",
                ],
                text=True,
            ).splitlines(),
        },
        sort_keys=True,
        indent=2,
    )
)
