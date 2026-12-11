"""Check the license carried by each locally built Python distribution."""

import sys
import tarfile
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile


def check_license(archive_name, metadata, license_contents, source_license):
    headers = BytesParser().parsebytes(metadata)
    if headers.get_all("License-Expression") != ["GPL-3.0-or-later"]:
        raise SystemExit(f"{archive_name}: expected License-Expression: GPL-3.0-or-later")
    if "LICENSE" not in (headers.get_all("License-File") or []):
        raise SystemExit(f"{archive_name}: missing License-File: LICENSE")
    if license_contents != source_license:
        raise SystemExit(f"{archive_name}: packaged LICENSE differs from the source LICENSE")


def main(dist):
    source_license = (Path(__file__).resolve().parents[1] / "LICENSE").read_bytes()
    (wheel,) = dist.glob("*.whl")
    (sdist,) = dist.glob("*.tar.gz")
    role = Path(__file__).resolve().parents[1] / "ansible_agent_harness/roles/harness_remote_venv"
    members = [p for p in role.rglob("*") if p.suffix in {".py", ".yml"}]
    with ZipFile(wheel) as archive:
        for p in members:
            name = (
                "ansible_agent_harness/roles/harness_remote_venv/" + p.relative_to(role).as_posix()
            )
            if archive.read(name) != p.read_bytes():
                raise SystemExit(f"Packaged role differs: {name}")
        (metadata,) = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        license_path = metadata.removesuffix("METADATA") + "licenses/LICENSE"
        check_license(
            wheel.name, archive.read(metadata), archive.read(license_path), source_license
        )
    root = sdist.name.removesuffix(".tar.gz")
    with (
        tarfile.open(sdist) as archive,
        archive.extractfile(f"{root}/PKG-INFO") as metadata,
        archive.extractfile(f"{root}/LICENSE") as license_file,
    ):
        for p in members:
            name = f"{root}/ansible_agent_harness/roles/harness_remote_venv/{p.relative_to(role).as_posix()}"
            with archive.extractfile(name) as member:
                if member.read() != p.read_bytes():
                    raise SystemExit(f"Source archive role differs: {name}")
        check_license(sdist.name, metadata.read(), license_file.read(), source_license)
    print(f"GPL-3.0-or-later metadata and LICENSE verified in {wheel.name} and {sdist.name}.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
