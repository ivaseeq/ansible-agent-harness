import json
import os
import re
import subprocess
import sys
from copy import deepcopy
from difflib import get_close_matches
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory

from .playbook import load_playbook

COPY_MODULE = "ansible.builtin.copy"
COMMAND_MODULE = "ansible.builtin.command"
FILE_MODULE = "ansible.builtin.file"
STAT_MODULE = "ansible.builtin.stat"
EXECUTABLE_MODULES = frozenset({COPY_MODULE, COMMAND_MODULE, FILE_MODULE, STAT_MODULE})
MODULES_REQUIRING_DEST = frozenset({COPY_MODULE, FILE_MODULE})
# Modules that must never be executed, even if discovered.
BLOCKED_MODULES = frozenset(
    {"ansible.builtin.shell", "ansible.builtin.raw", "ansible.builtin.script"}
)
COPY_ARGUMENTS = {"dest": "path", "content": "str", "mode": "raw"}


def _validate_copy(path, args, destinations, total_bytes, source_is_yaml):
    # Lab policy: only dest, content, mode (src comes with 2.2 file bundle).
    for key in args:
        if key not in COPY_ARGUMENTS:
            return _invalid(
                path,
                "unsupported_argument",
                "The lab supports dest, content and mode.",
            )
    for key in COPY_ARGUMENTS:
        if key not in args:
            return _invalid(f"{path}.{key}", "missing_argument", f"Provide the {key} argument.")
    dest, content, mode = args["dest"], args["content"], args["mode"]
    if not isinstance(dest, str) or len(dest) > MAX_DEST_LENGTH or not DEST_PATTERN.fullmatch(dest):
        return _invalid(
            f"{path}.dest",
            "invalid_destination",
            "Use one filename with ASCII letters, digits, periods, underscores and hyphens. "
            "Start with a letter or digit and omit consecutive periods.",
        )
    comparable_dest = dest.lower()
    if comparable_dest in RESERVED_DESTINATIONS:
        return _invalid(
            f"{path}.dest",
            "reserved_destination",
            "Choose a filename outside the lab's reserved names.",
        )
    if comparable_dest in destinations:
        return _invalid(
            f"{path}.dest", "duplicate_destination", "Filenames must be unique regardless of case."
        )
    if not isinstance(content, str):
        return _invalid(
            f"{path}.content", "invalid_content", "Provide the literal file contents as a string."
        )
    if source_is_yaml and any(marker in content for marker in ("{{", "{%", "{#")):
        return _invalid(
            f"{path}.content",
            "unsupported_template",
            "YAML file content must be free of template expressions.",
        )
    try:
        content_bytes = (
            len(content.encode("utf-8")) if len(content) <= MAX_CONTENT_BYTES else len(content)
        )
    except UnicodeEncodeError:
        return _invalid(
            f"{path}.content", "invalid_utf8", "The content must be encodable as UTF-8."
        )
    if content_bytes > MAX_CONTENT_BYTES:
        return _invalid(
            f"{path}.content",
            "content_too_large",
            f"Each file may contain up to {MAX_CONTENT_BYTES} UTF-8 bytes.",
        )
    new_total = total_bytes + content_bytes
    if new_total > MAX_TOTAL_CONTENT_BYTES:
        return _invalid(
            "$[0].tasks",
            "total_content_too_large",
            f"Total content may contain up to {MAX_TOTAL_CONTENT_BYTES} UTF-8 bytes.",
        )
    if mode not in MODES:
        return _invalid(
            f"{path}.mode", "invalid_mode", f"Allowed mode strings: {' / '.join(MODES)}."
        )
    return {"type": "copy", "dest": dest, "content": content, "mode": mode}, new_total


def _validate_command(path, args):
    if "argv" not in args:
        return _invalid(f"{path}.argv", "missing_argument", "Provide the argv argument.")
    argv = args["argv"]
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        return _invalid(f"{path}.argv", "invalid_argument_type", "argv must be a list of strings.")
    if not argv:
        return _invalid(f"{path}.argv", "missing_argument", "argv must not be empty.")
    # No shell/raw/script — security via module rejection, not content scanning.
    # expand_argument_vars is enforced as false in the lab runner.
    if "chdir" in args:
        chdir = args["chdir"]
        if not isinstance(chdir, str) or len(chdir) > 256:
            return _invalid(
                f"{path}.chdir", "invalid_argument_value", "chdir must be a short string path."
            )
    for key in ("creates", "removes"):
        if key in args:
            val = args[key]
            if (
                not isinstance(val, str)
                or len(val) > MAX_DEST_LENGTH
                or not DEST_PATTERN.fullmatch(val)
            ):
                return _invalid(
                    f"{path}.{key}", "invalid_argument_value", f"{key} must be a valid filename."
                )
    return {
        "type": "command",
        "argv": argv,
        "chdir": args.get("chdir"),
        "creates": args.get("creates"),
        "removes": args.get("removes"),
    }


def _validate_file(path, args, destinations):
    if "path" not in args:
        return _invalid(f"{path}.path", "missing_argument", "Provide the path argument.")
    filepath = args["path"]
    if (
        not isinstance(filepath, str)
        or len(filepath) > MAX_DEST_LENGTH
        or not DEST_PATTERN.fullmatch(filepath)
    ):
        return _invalid(
            f"{path}.path",
            "invalid_destination",
            "Use one filename with ASCII letters, digits, periods, underscores and hyphens.",
        )
    comparable = filepath.lower()
    if comparable in RESERVED_DESTINATIONS:
        return _invalid(
            f"{path}.path",
            "reserved_destination",
            "Choose a filename outside the lab's reserved names.",
        )
    if comparable in destinations:
        return _invalid(
            f"{path}.path", "duplicate_destination", "Filenames must be unique regardless of case."
        )
    state = args.get("state", "file")
    if state not in ("absent", "touch", "file"):
        return _invalid(
            f"{path}.state", "invalid_argument_value", "Allowed state values: absent, touch, file."
        )
    if "recurse" in args:
        return _invalid(
            f"{path}.recurse",
            "unsupported_argument",
            "The recurse option is not supported in this lab.",
        )
    if "mode" in args:
        mode = args["mode"]
        if mode not in MODES:
            return _invalid(
                f"{path}.mode", "invalid_mode", f"Allowed mode strings: {' / '.join(MODES)}."
            )
    return {"type": "file", "path": filepath, "state": state, "mode": args.get("mode")}


def _validate_stat(path, args, destinations):
    if "path" not in args:
        return _invalid(f"{path}.path", "missing_argument", "Provide the path argument.")
    statpath = args["path"]
    if (
        not isinstance(statpath, str)
        or len(statpath) > MAX_DEST_LENGTH
        or not DEST_PATTERN.fullmatch(statpath)
    ):
        return _invalid(
            f"{path}.path",
            "invalid_destination",
            "Use one filename with ASCII letters, digits, periods, underscores and hyphens.",
        )
    comparable = statpath.lower()
    if comparable in RESERVED_DESTINATIONS:
        return _invalid(
            f"{path}.path",
            "reserved_destination",
            "Choose a filename outside the lab's reserved names.",
        )
    # stat is read-only: path may overlap with write destinations.
    return {"type": "stat", "path": statpath}


PLAY_FIELDS = {"name", "hosts", "gather_facts", "tasks"}
MODES = ("0600", "0640", "0644")
MAX_TASKS = 16
MAX_CONTENT_BYTES = 64 * 1024
MAX_TOTAL_CONTENT_BYTES = 256 * 1024
MAX_DEST_LENGTH = 128
DEST_PATTERN = re.compile(r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
RESERVED_DESTINATIONS = (".", "..", "ansible.cfg")
DOCUMENTATION_ERROR = {
    "path": "$.module",
    "code": "module_documentation_unavailable",
    "message": "Compatible ansible.builtin.copy documentation is unavailable.",
}


def ansible_doc(*args):
    with TemporaryDirectory(prefix="harness-doc-") as home:
        config = Path(home) / "ansible.cfg"
        config.touch()
        env = {"HOME": home, "ANSIBLE_CONFIG": str(config), "ANSIBLE_NOCOLOR": "1"}
        if "ANSIBLE_COLLECTIONS_PATH" in os.environ:
            env["ANSIBLE_COLLECTIONS_PATH"] = os.environ["ANSIBLE_COLLECTIONS_PATH"]
        report = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-m", "ansible.cli.doc", "-j", *args],
            cwd=home,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=15,
        )
    return json.loads(report.stdout)


def installed_doc(module):
    return ansible_doc(module)[module]["doc"]


@lru_cache(maxsize=1)
def installed_module_index():
    return ansible_doc("-l")


@lru_cache(maxsize=1)
def _installed_copy() -> tuple[str, dict]:
    try:
        installed_version = version("ansible-core")
        options = installed_doc(COPY_MODULE)["options"]
        if (
            not isinstance(options, dict)
            or any(options[arg].get("type") != kind for arg, kind in COPY_ARGUMENTS.items())
            or options["dest"].get("required") is not True
        ):
            raise ValueError
    except (
        OSError,
        subprocess.SubprocessError,
        PackageNotFoundError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        raise RuntimeError(DOCUMENTATION_ERROR["message"]) from None
    return installed_version, options


def describe_copy() -> dict:
    try:
        installed_version, options = _installed_copy()
    except RuntimeError:
        return {"status": "error", "module": COPY_MODULE, "errors": [DOCUMENTATION_ERROR.copy()]}
    return {
        "status": "ok",
        "module": COPY_MODULE,
        "ansible_core": installed_version,
        "options": deepcopy(options),
        "allowed_arguments": list(COPY_ARGUMENTS),
        "playbook_constraints": {
            "hosts": "lab",
            "gather_facts": False,
            "dest_pattern": DEST_PATTERN.pattern,
            "reserved_destinations": list(RESERVED_DESTINATIONS),
            "case_sensitive_uniqueness": False,
            "allowed_modes": list(MODES),
            "max_tasks": MAX_TASKS,
            "max_content_bytes": MAX_CONTENT_BYTES,
            "max_total_content_bytes": MAX_TOTAL_CONTENT_BYTES,
        },
    }


def _invalid(path: str, code: str, message: str, *, suggestion: str | None = None) -> dict:
    error = {"path": path, "code": code, "message": message}
    if suggestion is not None:
        error["suggestion"] = suggestion
    return {"status": "invalid", "errors": [error]}


def validate_playbook(playbook: object) -> dict:
    source_is_yaml = isinstance(playbook, str)
    if source_is_yaml:
        try:
            playbook = load_playbook(playbook)
        except ValueError:
            return _invalid(
                "$",
                "invalid_yaml",
                "Provide one valid YAML playbook within the lab limits.",
            )
    if not isinstance(playbook, list) or len(playbook) != 1 or not isinstance(playbook[0], dict):
        return _invalid("$", "invalid_playbook", "Provide an array containing one play object.")
    play = playbook[0]
    if any(field not in PLAY_FIELDS for field in play):
        return _invalid(
            "$[0]",
            "unsupported_play_field",
            "Allowed play fields are name, hosts, gather_facts and tasks.",
        )
    if "name" in play and not isinstance(play["name"], str):
        return _invalid("$[0].name", "invalid_name", "The play name must be a string.")
    if play.get("hosts") != "lab":
        return _invalid("$[0].hosts", "invalid_hosts", "Set hosts to the string lab.")
    if play.get("gather_facts", None if source_is_yaml else False) is not False:
        return _invalid("$[0].gather_facts", "invalid_gather_facts", "Set gather_facts to false.")
    tasks = play.get("tasks")
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= MAX_TASKS:
        return _invalid(
            "$[0].tasks", "invalid_tasks", f"Provide an array of 1 to {MAX_TASKS} tasks."
        )

    destinations = set()
    validated_tasks = []
    total_bytes = 0
    for index, task in enumerate(tasks):
        task_path = f"$[0].tasks[{index}]"
        if not isinstance(task, dict):
            return _invalid(task_path, "invalid_task", "A task must be an object.")
        action_keys = task.keys() - {"name"}
        if len(action_keys) != 1:
            return _invalid(
                task_path,
                "invalid_task",
                "A task must declare exactly one module action and may include name.",
            )
        module = next(iter(action_keys))
        if not isinstance(module, str) or not re.fullmatch(
            r"[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+", module
        ):
            return _invalid(task_path, "invalid_task", "Use a fully qualified module name.")
        if "name" in task and not isinstance(task["name"], str):
            return _invalid(f"{task_path}.name", "invalid_name", "The task name must be a string.")
        path = f'{task_path}["{module}"]'
        args = task[module]
        if not isinstance(args, dict):
            return _invalid(path, "invalid_arguments", "Provide an object of module arguments.")

        # Policy gate: blocked modules
        if module in BLOCKED_MODULES:
            return _invalid(
                path,
                "module_not_executable_in_lab",
                f"The module {module} is documented but not executable in this lab.",
            )
        # Policy gate: documented but not executable
        if module not in EXECUTABLE_MODULES:
            try:
                installed_doc(module)  # verify it exists
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                return _invalid(
                    path,
                    "module_documentation_unavailable",
                    f"No installed documentation found for {module}.",
                )
            return _invalid(
                path,
                "module_not_executable_in_lab",
                f"The module {module} is documented but not currently executable in this lab.",
            )

        # Validate arguments against installed documentation
        try:
            doc_options = installed_doc(module)["options"]
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return _invalid(
                path,
                "module_documentation_unavailable",
                f"Compatible {module} documentation is unavailable.",
            )
        documented_args = set(doc_options) | {
            alias for opt in doc_options.values() for alias in opt.get("aliases", [])
        }
        for key in args:
            if key not in documented_args:
                suggestions = (
                    get_close_matches(key, doc_options, n=1)
                    if isinstance(key, str) and len(key) <= 16
                    else []
                )
                return _invalid(
                    path,
                    "unknown_argument",
                    "The installed module documentation does not list this argument.",
                    suggestion=next(iter(suggestions), None),
                )

        # Per-module lab policy
        if module == COPY_MODULE:
            result = _validate_copy(path, args, destinations, total_bytes, source_is_yaml)
            if isinstance(result, dict) and "status" in result:
                return result
            entry, total_bytes = result
            destinations.add(entry["dest"].lower())
            validated_tasks.append(entry)
        elif module == COMMAND_MODULE:
            result = _validate_command(path, args)
            if isinstance(result, dict) and "status" in result:
                return result
            validated_tasks.append(result)
        elif module == FILE_MODULE:
            result = _validate_file(path, args, destinations)
            if isinstance(result, dict) and "status" in result:
                return result
            destinations.add(result["path"].lower())
            validated_tasks.append(result)
        elif module == STAT_MODULE:
            result = _validate_stat(path, args, destinations)
            if isinstance(result, dict) and "status" in result:
                return result
            destinations.add(result["path"].lower())
            validated_tasks.append(result)

    canonical = json.dumps(
        validated_tasks, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return {"status": "valid", "tasks": validated_tasks, "revision": sha256(canonical).hexdigest()}
