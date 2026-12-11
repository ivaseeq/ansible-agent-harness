"""Identify the Python source shared by the launcher and its lab image."""

import hashlib
from pathlib import Path


def source_fingerprint(pkg_dir=None):
    root = Path(pkg_dir) if pkg_dir is not None else Path(__file__).resolve().parent
    digest = hashlib.sha256()
    sources = [*root.rglob("*.py"), *(root / "roles").rglob("*.yml")]
    for path in sorted(sources, key=lambda path: path.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def verify_source(info, expected):
    actual = info.get("source_fingerprint")
    if actual != expected:
        reason = "missing" if actual is None else "mismatched"
        raise ValueError(
            f"Lab image has a {reason} source fingerprint. "
            "Rebuild the image and install the launcher wheel from the same revision."
        )
