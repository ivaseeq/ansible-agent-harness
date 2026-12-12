"""Inspect an in-memory project snapshot and explain stock configuration selection."""

import configparser
import json
import sys

from .playbook import MAX_PLAYBOOK_BYTES
from .snapshot import project_revision

# A JSON escape can use six bytes for a one-byte snapshot character.
MAX_SNAPSHOT_JSON_BYTES = 6 * MAX_PLAYBOOK_BYTES + 4096
MAX_CONFIG_BYTES = 64 * 1024
MAX_CONFIG_LINE_LENGTH = 1024
STOCK_PROFILES = ("compat", "current")
STOCK_CONFIG = "/etc/ansible/ansible.cfg"
STOCK_COLLECTIONS = "/opt/collections"
PATH_SETTINGS = {
    "roles_path": (":", "ANSIBLE_ROLES_PATH"),
    "collections_path": (":", "ANSIBLE_COLLECTIONS_PATH"),
    "inventory": (",", "ANSIBLE_INVENTORY"),
}
REQUIRED_FIELDS = {"files", "entrypoint"}
INPUT_FIELDS = REQUIRED_FIELDS | {"stock_profile"}
LAYOUT_DIRECTORIES = {
    "roles": "roles/",
    "collections": "collections/ansible_collections/",
    "group_vars": "group_vars/",
    "host_vars": "host_vars/",
}


def path_form(value):
    if not value:
        return "empty"
    if value.startswith("/"):
        return "absolute"
    if "{{CWD}}" in value:
        return "cwd_relative"
    if value.startswith("~") or "$" in value or "%(" in value or "{{" in value:
        return "unexpanded_reference"
    return "relative"


def inspect_config(source):
    if source is None:
        return None
    if len(source.encode()) > MAX_CONFIG_BYTES or any(
        len(line) > MAX_CONFIG_LINE_LENGTH for line in source.splitlines()
    ):
        return {"status": "inspection_limit", "path_settings": {}}
    # Use the upstream INI comment convention and leave all interpolation disabled.
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";",))
    try:
        parser.read_string(source)
    except configparser.Error:
        return {"status": "invalid_ini", "path_settings": {}}

    settings = {}
    for name, (separator, env_var) in PATH_SETTINGS.items():
        value = parser.get("defaults", name, fallback=None)
        if value is None:
            continue
        parts = [part.strip() for part in value.split(separator)]
        settings[name] = {
            "forms": sorted({path_form(part) for part in parts}),
            "contains_parent_component": any(".." in part.split("/") for part in parts),
            "environment_override": env_var,
        }
    return {"status": "parsed", "path_settings": settings}


def inspect_directory(files, prefix):
    return {
        name: any(path.startswith(prefix + directory) for path in files)
        for name, directory in LAYOUT_DIRECTORIES.items()
    }


def invalid(code, message):
    return {"status": "invalid", "diagnostics": [{"code": code, "message": message}]}


def analyze_snapshot(snapshot):
    if (
        not isinstance(snapshot, dict)
        or not REQUIRED_FIELDS <= snapshot.keys() <= INPUT_FIELDS
        or ("stock_profile" in snapshot and not isinstance(snapshot["stock_profile"], str))
    ):
        return invalid(
            "invalid_input", "Provide files and entrypoint, with optional stock_profile.",
        )
    files, entrypoint = snapshot["files"], snapshot["entrypoint"]
    try:
        project_revision(files, entrypoint)
    except ValueError:
        return invalid("invalid_snapshot", "The project fails the Harness snapshot contract.")

    entry_directory = entrypoint.rpartition("/")[0]
    config_paths = {"ansible.cfg"}
    entry_config = None
    entry_layout = None
    if entry_directory:
        entry_config_path = f"{entry_directory}/ansible.cfg"
        config_paths.add(entry_config_path)
        entry_config = inspect_config(files.get(entry_config_path))
        entry_layout = inspect_directory(files, f"{entry_directory}/")
    root_config = inspect_config(files.get("ansible.cfg"))

    profile = snapshot.get("stock_profile")
    if profile in STOCK_PROFILES:
        selection = {
            "status": "stock_default",
            "profile": profile,
            "source": "ANSIBLE_CONFIG",
            "selected_config": STOCK_CONFIG,
            "project_config_selected": False,
            "collections_path": STOCK_COLLECTIONS,
            "reason": "The stock image supplies a readable explicit config ahead of discovery.",
        }
    else:
        selection = {
            "status": "unknown",
            "reason": "Configuration selection requires a known stock profile or runtime evidence.",
        }

    return {
        "status": "analyzed",
        "layout": {
            "entrypoint_at_root": not entry_directory,
            "project_root": inspect_directory(files, ""),
            "entrypoint_directory": entry_layout,
        },
        "snapshot_configs": {
            "project_root": root_config,
            "entrypoint_directory": entry_config,
            "other_count": sum(
                name not in config_paths and name.endswith("/ansible.cfg") for name in files
            ),
        },
        "selection": selection,
    }


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON fields.")
    return fields


def main():
    if sys.argv[1:] in (["-h"], ["--help"]):
        print("Usage: python -m ansible_agent_harness.project_layout < snapshot.json")
        return 0
    if len(sys.argv) != 1:
        result = invalid("invalid_arguments", "Pass one JSON snapshot on standard input.")
    else:
        try:
            data = sys.stdin.buffer.read(MAX_SNAPSHOT_JSON_BYTES + 1)
        except OSError:
            result = invalid("read_error", "Cannot read the snapshot.")
        else:
            if len(data) > MAX_SNAPSHOT_JSON_BYTES:
                result = invalid("input_too_large", "JSON input exceeds the snapshot input limit.")
            else:
                try:
                    snapshot = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
                except (ValueError, RecursionError):
                    result = invalid(
                        "invalid_json", "Expected a UTF-8 JSON snapshot with unique keys.",
                    )
                else:
                    result = analyze_snapshot(snapshot)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "analyzed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
