# Local benchmark of MCP and the Ansible CLI

On December 9, 2026, seven paired runs alternated which path ran first. Both paths used the same unchanged [file fixture](../examples/copy.yml) and the same local image, `sha256:522ec5e3dc9bc39f05f0388395a799be6370a2a350e7896052b84c1e5f9ff839`. The image used Linux arm64, Python 3.13.18, Ansible Core 2.20.12, Runner 2.4.3, MCP SDK 1.26.0, and the built-in collection. The test host ran Darwin arm64 and Docker Engine 29.8.2.

| Metric per attempt | MCP over stdio | Native Ansible CLI |
|---|---:|---:|
| Operation calls | 2 `tools/call` requests | 2 `ansible-playbook` commands |
| `ansible-playbook` invocations | 2 via Runner | 2 directly |
| File state checks after Ansible | 2 inside the lab | 2 in the benchmark driver |
| Disposable containers | 1 | 1 |
| Successful attempts | 7 of 7 | 7 of 7 |
| Total time, median and range | 1.860 s (1.776–1.900) | 1.212 s (1.131–1.272) |

The MCP SDK client initialized a new stdio session, called `preview_playbook` with `include_diff: true`, then called `apply_playbook`. The CLI driver ran `ansible-playbook -C -D` and one apply command. The operation count excludes container startup, protocol initialization, and file checks. MCP also checked the inputs against module documentation loaded by `ansible-doc` once per session. The CLI received known-valid YAML.

Success required one processed host, `rc=0` and `changed=1` in both phases, the expected diff, and an absent `message.txt` after preview. After apply, a check independent of Ansible confirmed the exact bytes, the regular file type, and mode `0640`. The MCP worker ran that check before removing the target. Its client verified the structured postcondition. The CLI driver checked the temporary directory directly. Its relative destination was resolved next to the temporary copy of the playbook. The driver checked that the directory contained only the source YAML and, after apply, the expected `message.txt`.

Total time includes disposable container startup and exit, file preparation, both operations, and verification. It also includes stdio initialization for MCP. Version verification was performed separately before timing. Each container ran by exact local image ID without a pull, with networking disabled, no host directory mounts, a read-only filesystem, a temporary `/tmp`, and UID 65532.

The benchmark measures latency for one local scenario with a ready-made playbook and image. Module discovery, environment preparation, and authoring are outside the measurement. No model was involved, so model tokens and model interaction time were unmeasured. A [model-in-the-loop protocol](benchmark-protocol.md) was designed but not conducted — the owner cancelled the model-in-the-loop measurement on 2026-12-11, deciding the interface choice on criteria of authority boundaries and security rather than token counts.

## Reproduce the measurement procedure

From the repository root, [install the launcher](quickstart.md#install-the-stdio-launcher) and [build the fixed image](quickstart.md#connect-with-a-fixed-image), then run the block below with the quickstart's local tag. It prints the image and selected versions, timings, and success counts to stdout. The table above records the observed timings for the stated image and host. A fresh quickstart build measures the currently pinned dependencies.

```sh
HARNESS_BENCH_IMAGE="$(docker image inspect --format '{{.Id}}' ansible-agent-harness:local)" \
  .venv/bin/python -I - <<'PY'
import asyncio
import json
import os
import statistics
import subprocess
from pathlib import Path
from time import perf_counter

from harness.client import docker_command, session

IMAGE = os.environ["HARNESS_BENCH_IMAGE"]
PLAYBOOK = Path("examples/copy.yml").read_text(encoding="utf-8")
EXPECTED = b'owner="ops" price=$5 path=C:\\staging\n'

NATIVE = r'''
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

expected = b'owner="ops" price=$5 path=C:\\staging\n'
with TemporaryDirectory(dir="/tmp", prefix="cli-benchmark-") as work:
    root = Path(work)
    target = root / "target"
    target.mkdir()
    play = target / "copy.yml"
    source = sys.stdin.buffer.read()
    play.write_bytes(source)
    inventory = root / "inventory"
    inventory.write_text(
        f"lab ansible_connection=local ansible_python_interpreter={sys.executable}\n",
        encoding="utf-8",
    )
    elapsed = {}
    for phase, flags in (("check", ["-C", "-D"]), ("apply", [])):
        env = os.environ.copy()
        env["ANSIBLE_LOCAL_TEMP"] = str(root / phase / "local")
        env["ANSIBLE_REMOTE_TEMP"] = str(root / phase / "remote")
        start = perf_counter()
        result = subprocess.run(
            ["ansible-playbook", "-i", str(inventory), str(play), *flags],
            cwd=target, env=env, capture_output=True, timeout=30, check=True,
        )
        recap = re.search(rb"^lab\s*:\s*(.*)$", result.stdout, re.MULTILINE)
        assert recap, result.stdout
        counts = dict(re.findall(rb"(\w+)=(\d+)", recap[1]))
        assert counts == {
            b"ok": b"1", b"changed": b"1", b"unreachable": b"0", b"failed": b"0",
            b"skipped": b"0", b"rescued": b"0", b"ignored": b"0",
        }, counts
        file_path = target / "message.txt"
        if phase == "check":
            assert set(target.iterdir()) == {play}
            assert b"+" + expected in result.stdout, result.stdout
        else:
            assert set(target.iterdir()) == {play, file_path}
            mode = file_path.lstat().st_mode
            assert stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o640
            assert file_path.read_bytes() == expected
        assert play.read_bytes() == source
        elapsed[phase] = perf_counter() - start
    print(json.dumps(elapsed))
'''


async def mcp():
    start = perf_counter()
    elapsed = {}
    async with session(IMAGE) as client:
        for phase, name, extra, postcondition in (
            ("check", "preview_playbook", {"include_diff": True}, "absent"),
            ("apply", "apply_playbook", {}, "exact"),
        ):
            phase_start = perf_counter()
            result = await client.call_tool(name, {"playbook": PLAYBOOK, **extra})
            data = result.structuredContent
            assert not result.isError and data["status"] == "passed", result
            assert data["environment_id"] == IMAGE
            (actual,) = data["phases"]
            assert actual["phase"] == phase and actual["status"] == "passed" and actual["rc"] == 0
            counts = actual["hosts"]["lab"]
            assert counts["processed"] == counts["ok"] == counts["changed"] == 1
            assert all(counts[key] == 0 for key in ("failed", "unreachable", "skipped", "rescued", "ignored"))
            assert actual["postcondition"] == {"expected": postcondition, "status": "passed", "errors": []}
            if phase == "check":
                assert any(item.get("after", "").encode() == EXPECTED for item in actual["diff"]["copy-1"])
                revision = data["revision"]
            else:
                assert data["revision"] == revision
            elapsed[phase] = perf_counter() - phase_start
    elapsed["total"] = perf_counter() - start
    return elapsed


def cli():
    start = perf_counter()
    *options, image = docker_command(IMAGE)
    result = subprocess.run(
        [*options, "--entrypoint=/usr/local/bin/python", image, "-c", NATIVE],
        input=PLAYBOOK, text=True, encoding="utf-8", capture_output=True, timeout=75,
    )
    if result.returncode:
        raise RuntimeError(f"Native CLI failed ({result.returncode}): {result.stdout}\n{result.stderr}")
    elapsed = json.loads(result.stdout)
    elapsed["total"] = perf_counter() - start
    return elapsed


async def versions():
    async with session(IMAGE) as client:
        result = await client.call_tool("environment_info", {})
        assert not result.isError and result.structuredContent["environment_id"] == IMAGE
        return {key: result.structuredContent[key] for key in ("python", "ansible_core", "ansible_runner", "collections")}


print(json.dumps({"image": IMAGE, **asyncio.run(versions())}), flush=True)
samples = {"mcp": [], "cli": []}
run = {"mcp": lambda: asyncio.run(mcp()), "cli": cli}
for pair in range(int(os.environ.get("HARNESS_BENCH_PAIRS", "7"))):
    order = ("mcp", "cli") if pair % 2 == 0 else ("cli", "mcp")
    for route in order:
        elapsed = run[route]()
        samples[route].append(elapsed)
        print(json.dumps({"pair": pair + 1, "route": route, **elapsed}), flush=True)

for route, results in samples.items():
    summary = {}
    for stage in ("check", "apply", "total"):
        times = [entry[stage] for entry in results]
        summary[stage] = {"median": statistics.median(times), "min": min(times), "max": max(times)}
    print(json.dumps({"route": route, "passes": len(results), **summary}))
PY
```
