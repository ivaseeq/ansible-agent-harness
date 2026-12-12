"""Validate and identify a text-only Harness project snapshot."""

import hashlib
import json

from .playbook import MAX_PLAYBOOK_BYTES


def project_revision(files, entrypoint):
    if not isinstance(files, dict) or not 1 <= len(files) <= 256:
        raise ValueError
    if not isinstance(entrypoint, str) or entrypoint not in files or entrypoint.startswith("-"):
        raise ValueError
    total = 0
    for name, value in files.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise ValueError
        parts = name.split("/")
        if (
            len(name.encode()) > 512
            or len(parts) > 16
            or "\\" in name
            or any(part in {"", ".", ".."} or len(part.encode()) > 255 for part in parts)
            or any(ord(char) < 32 for char in name)
            or any("/".join(parts[:i]) in files for i in range(1, len(parts)))
        ):
            raise ValueError
        total += len(value.encode()) + len(name.encode())
        if total > MAX_PLAYBOOK_BYTES:
            raise ValueError
    content = json.dumps(
        [entrypoint, files], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(content.encode()).hexdigest()
