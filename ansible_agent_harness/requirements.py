"""Inspect a Galaxy requirements manifest without loading Ansible."""

import json
import re
import sys
from pathlib import Path

from .playbook import MAX_PLAYBOOK_BYTES, load_playbook

ROLE_FIELDS = {"name", "src", "scm", "version", "include"}
COLLECTION_FIELDS = {"name", "version", "source", "type", "signatures"}
COLLECTION_TYPES = {"galaxy", "git", "url", "file", "dir", "subdirs"}
EXACT_PAIR = {"name", "version"}
COLLECTION_NAME = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
EXACT_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def diagnostic(code, path, message, *, severity="error"):
    return {"severity": severity, "code": code, "path": path, "message": message}


def text(value):
    return isinstance(value, str) and bool(value.strip())


def exact_collection(entry):
    # Mirror requirements_match's entry shape without importing the execution layer.
    return (
        entry.keys() == EXACT_PAIR
        and isinstance(entry["name"], str)
        and COLLECTION_NAME.fullmatch(entry["name"]) is not None
        and isinstance(entry["version"], str)
        and EXACT_VERSION.fullmatch(entry["version"]) is not None
    )


def inspect_entry(kind, entry, path, diagnostics):
    result = {"kind": kind, "path": path, "form": "invalid", "harness_entry_supported": False}
    if text(entry):
        result["form"] = "shorthand"
        if kind == "collection":
            diagnostics.append(diagnostic(
                "harness_exact_pin_required", path,
                "Harness requires a collection name and exact x.y.z version mapping.",
                severity="info",
            ))
        return result
    if not isinstance(entry, dict):
        diagnostics.append(diagnostic(
            "invalid_entry", path, "Expected a non-empty string or a mapping.",
        ))
        return result

    fields = ROLE_FIELDS if kind == "role" else COLLECTION_FIELDS
    result["form"] = "mapping"
    if entry.keys() - fields:
        diagnostics.append(diagnostic(
            "unknown_entry_field", path, "The entry contains an unrecognized field.",
        ))
    for field in sorted(entry.keys() & (fields - {"signatures"})):
        if not text(entry[field]):
            diagnostics.append(diagnostic(
                "expected_string", f"{path}/{field}", "Expected a non-empty string.",
            ))

    if kind == "role":
        if "include" in entry:
            result["form"] = "include"
            diagnostics.append(diagnostic(
                "include_not_expanded", f"{path}/include",
                "Only this manifest was read. Included requirements were left unread.",
                severity="info",
            ))
        elif not ({"name", "src"} & entry.keys()):
            diagnostics.append(diagnostic(
                "missing_role_source", path, "Expected a role name or src field.",
            ))
        return result

    if "name" not in entry:
        diagnostics.append(diagnostic(
            "missing_collection_name", f"{path}/name", "A collection name is required.",
        ))
    if text(entry.get("type")) and entry["type"] not in COLLECTION_TYPES:
        diagnostics.append(diagnostic(
            "unknown_collection_type", f"{path}/type",
            "Expected galaxy, git, url, file, dir or subdirs.",
        ))
    if "signatures" in entry and not (
        isinstance(entry["signatures"], list) and all(map(text, entry["signatures"]))
    ):
        diagnostics.append(diagnostic(
            "invalid_signatures", f"{path}/signatures", "Expected a list of non-empty strings.",
        ))

    result["harness_entry_supported"] = exact_collection(entry)
    if entry.keys() - EXACT_PAIR:
        diagnostics.append(diagnostic(
            "harness_extra_fields", path, "Harness accepts only name and version in a collection.",
            severity="info",
        ))
    if text(entry.get("name")) and not COLLECTION_NAME.fullmatch(entry["name"]):
        diagnostics.append(diagnostic(
            "harness_collection_name_required", f"{path}/name",
            "Harness requires a lowercase namespace.collection name.", severity="info",
        ))
    version = entry.get("version")
    if "version" not in entry or (text(version) and not EXACT_VERSION.fullmatch(version)):
        diagnostics.append(diagnostic(
            "harness_exact_pin_required", f"{path}/version",
            "Harness requires a plain x.y.z version pin.",
            severity="info",
        ))
    return result


def report(form=None, entries=(), diagnostics=(), *, harness_supported=False):
    has_errors = any(item["severity"] == "error" for item in diagnostics)
    return {
        "status": "invalid" if has_errors else "analyzed",
        "format": form,
        "harness_root_manifest_supported": harness_supported,
        "entries": list(entries),
        "diagnostics": list(diagnostics),
    }


def analyze_requirements(source: bytes):
    if len(source) > MAX_PLAYBOOK_BYTES:
        return report(diagnostics=[diagnostic("input_too_large", "", "Input exceeds 2 MiB.")])
    try:
        document = load_playbook(source.decode("utf-8"))
    except UnicodeDecodeError:
        return report(diagnostics=[diagnostic("invalid_encoding", "", "Expected UTF-8 input.")])
    except (ValueError, LookupError, AttributeError, TypeError, OverflowError):
        # Some malformed explicitly tagged scalars raise native constructor errors.
        return report(diagnostics=[diagnostic(
            "invalid_yaml", "",
            "Expected one safe YAML document within the project limits, with unique string keys.",
        )])

    diagnostics = []
    entries = []
    if isinstance(document, list):
        form = "role_list"
        sections = [("role", "", document)]
    elif isinstance(document, dict):
        form = "mapping"
        sections = [
            (kind, f"/{key}", document[key])
            for key, kind in (("roles", "role"), ("collections", "collection"))
            if key in document
        ]
        if not sections or document.keys() - {"roles", "collections"}:
            diagnostics.append(diagnostic(
                "invalid_root_fields", "", "Expected only roles and/or collections at the root.",
            ))
    else:
        return report(diagnostics=[diagnostic(
            "invalid_root", "", "Expected a roles or collections mapping, or a legacy role list.",
        )])

    for kind, path, items in sections:
        if kind == "role":
            diagnostics.append(diagnostic(
                "harness_roles_unsupported", path,
                "The Harness root manifest accepts collections only.", severity="info",
            ))
        if not isinstance(items, list):
            diagnostics.append(diagnostic(
                "expected_list", path, "Expected a list of requirements.",
            ))
            continue
        entries.extend(
            inspect_entry(kind, item, f"{path}/{index}", diagnostics)
            for index, item in enumerate(items)
        )

    harness_supported = (
        isinstance(document, dict)
        and document.keys() == {"collections"}
        and isinstance(document["collections"], list)
        and all(entry["harness_entry_supported"] for entry in entries)
    )
    return report(form, entries, diagnostics, harness_supported=harness_supported)


def main():
    args = sys.argv[1:]
    if args in (["-h"], ["--help"]):
        print("Usage: python -m ansible_agent_harness.requirements FILE|-")
        return 0
    if len(args) != 1:
        result = report(diagnostics=[diagnostic(
            "invalid_arguments", "", "Provide exactly one manifest path or - for standard input.",
        )])
    else:
        try:
            if args[0] == "-":
                source = sys.stdin.buffer.read(MAX_PLAYBOOK_BYTES + 1)
            else:
                with Path(args[0]).open("rb") as stream:
                    source = stream.read(MAX_PLAYBOOK_BYTES + 1)
        except (OSError, ValueError):
            result = report(diagnostics=[diagnostic("read_error", "", "Cannot read the input.")])
        else:
            result = analyze_requirements(source)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "analyzed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
