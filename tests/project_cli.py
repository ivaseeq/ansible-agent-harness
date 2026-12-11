"""Run the same fixture with the native CLI in an independent clean controller."""

import json
import re
import subprocess
import sys
from pathlib import Path

request = json.load(sys.stdin)
root = Path("/tmp/project-cli")
root.mkdir()
for name, value in request["files"].items():
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value.encode())
inventory = root.parent / "fixture.json"
inventory.write_text(
    json.dumps(
        {
            "all": {
                "hosts": {
                    "lab": {
                        "ansible_connection": "local",
                        "ansible_python_interpreter": sys.executable,
                    }
                }
            }
        }
    )
)
counts = []
for flags in (["--check", "--diff"], [], []):
    result = subprocess.run(
        ["ansible-playbook", "-i", str(inventory), *flags, *request["args"], request["entrypoint"]],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=45,
    )
    recap = re.search(r"^lab\s+: (.+)$", result.stdout, re.MULTILINE)
    row = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", recap[1])}
    counts.append(
        {
            "ok": row["ok"],
            "changed": row["changed"],
            "failures": row["failed"],
            "dark": row["unreachable"],
            "skipped": row["skipped"],
        }
    )
assert Path("/tmp/harness-notified.txt").read_bytes() == b"updated\n"
assert "price=$5" in Path("/tmp/harness-message.txt").read_text()
print(json.dumps(counts))
