"""Check packaged files, offline documentation links and licensing."""

import argparse
import posixpath
import re
import tarfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parents[1]
PACKAGE = "ansible_agent_harness"
EGG_INFO_FILES = (
    "PKG-INFO",
    "SOURCES.txt",
    "dependency_links.txt",
    "entry_points.txt",
    "requires.txt",
    "top_level.txt",
)


def check_metadata(archive_name, metadata, license_contents, source_license):
    headers = BytesParser().parsebytes(metadata)
    description = headers.get_payload(decode=True).decode("utf-8")
    if description.strip() != (SOURCE / "docs/package.md").read_text(encoding="utf-8").strip():
        raise SystemExit(f"{archive_name}: package description differs from docs/package.md")
    if any(local_links(description)):
        raise SystemExit(f"{archive_name}: relative links cannot resolve in package metadata")
    if headers.get_all("License-Expression") != ["GPL-3.0-or-later"]:
        raise SystemExit(f"{archive_name}: expected License-Expression: GPL-3.0-or-later")
    if "LICENSE" not in (headers.get_all("License-File") or []):
        raise SystemExit(f"{archive_name}: missing License-File: LICENSE")
    if license_contents != source_license:
        raise SystemExit(f"{archive_name}: packaged LICENSE differs from the source LICENSE")


def public_files():
    return {
        path
        for line in (SOURCE / "MANIFEST.in").read_text().splitlines()
        if line.startswith("include ")
        for path in line.removeprefix("include ").split()
    }


def local_links(text):
    for target in re.findall(r"\]\(([^)\s]+)\)|^\[[^\]]+\]:\s+(\S+)", text, re.MULTILINE):
        link = urlsplit(next(part for part in target if part))
        if not link.scheme and not link.netloc:
            yield unquote(link.path), unquote(link.fragment)


def check_doc_links(files, docs):
    count = 0
    for name in sorted(docs):
        for target, anchor in local_links(files[name].decode("utf-8")):
            path = (
                posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
                if target
                else name
            )
            if path not in files:
                raise SystemExit(f"{name}: missing archive link target {target}")
            if anchor:
                lines = files[path].decode("utf-8").splitlines()
                line_anchor = re.fullmatch(r"L(\d+)(?:-L(\d+))?", anchor)
                if line_anchor:
                    start, end = line_anchor.groups()
                    valid = 1 <= int(start) <= int(end or start) <= len(lines)
                else:
                    headings = re.findall(r"^#+ (.+)$", "\n".join(lines), re.MULTILINE)
                    valid = anchor in {
                        re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
                        for title in headings
                    }
                if not valid:
                    raise SystemExit(f"{name}: missing archive link anchor {target}#{anchor}")
            count += 1
    return count


def check_sdist(sdist, package_files, source_license):
    public = public_files()
    tracked = {"LICENSE", "README.md", "MANIFEST.in", "pyproject.toml"} | public | package_files
    generated = {"PKG-INFO", "setup.cfg"} | {
        f"{PACKAGE}.egg-info/{name}" for name in EGG_INFO_FILES
    }
    root = sdist.name.removesuffix(".tar.gz")
    expected = {f"{root}/{name}" for name in tracked | generated}
    dirs = {str(parent) for name in expected for parent in PurePosixPath(name).parents}
    with tarfile.open(sdist) as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        actual = {member.name for member in members if member.isfile()}
        unexpected = sorted((set(names) - expected - dirs) | (actual - expected))
        missing = sorted(expected - actual)
        if (
            missing
            or unexpected
            or len(names) != len(set(names))
            or any(not (member.isfile() or member.isdir()) for member in members)
            or any(part.startswith(".") for name in names for part in name.split("/"))
        ):
            raise SystemExit(
                f"{sdist.name}: invalid contents (missing={missing}, extra={unexpected})"
            )
        files = {name.removeprefix(root + "/"): archive.extractfile(name).read() for name in actual}
    for name in sorted(tracked):
        if files[name] != (SOURCE / name).read_bytes():
            raise SystemExit(f"{sdist.name}: packaged file differs: {name}")
    check_metadata(sdist.name, files["PKG-INFO"], files["LICENSE"], source_license)
    docs = {"README.md"} | {name for name in public if name.endswith(".md")}
    links = check_doc_links(files, docs)
    print(
        f"{sdist.name}: {len(files)} expected files and {links} offline documentation links verified."
    )


def check_wheel(wheel, role_files, source_license):
    with ZipFile(wheel) as archive:
        for name in role_files:
            if archive.read(name) != (SOURCE / name).read_bytes():
                raise SystemExit(f"Packaged role differs: {name}")
        if any(name.startswith(("docs/", "examples/", "tests/")) for name in archive.namelist()):
            raise SystemExit(f"{wheel.name}: unexpected documentation, examples or tests")
        (metadata,) = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        license_path = metadata.removesuffix("METADATA") + "licenses/LICENSE"
        check_metadata(
            wheel.name, archive.read(metadata), archive.read(license_path), source_license
        )
    print(f"GPL-3.0-or-later metadata, LICENSE and role verified in {wheel.name}.")


def main(dist, sdist_only=False):
    source_license = (SOURCE / "LICENSE").read_bytes()
    package = SOURCE / PACKAGE
    role_files = {
        path.relative_to(SOURCE).as_posix()
        for path in (package / "roles").rglob("*")
        if path.is_file() and path.suffix in {".py", ".yml"}
    }
    modules = {path.relative_to(SOURCE).as_posix() for path in package.glob("*.py")}
    (sdist,) = dist.glob("*.tar.gz")
    check_sdist(sdist, modules | role_files, source_license)
    if not sdist_only:
        (wheel,) = dist.glob("*.whl")
        check_wheel(wheel, role_files, source_license)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("--sdist-only", action="store_true")
    args = parser.parse_args()
    main(args.dist, args.sdist_only)
