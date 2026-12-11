#!/usr/bin/env python3
"""Pilot model-in-the-loop benchmark — one MCP run, one CLI run, both sub-scenarios.

Token counts are estimated from message sizes (bytes of JSON tool definitions,
inputs, and outputs) because create_sub_session is unavailable from a nested
session. Actual usageMetadata is listed as a known gap at the end of the report.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
os.chdir(PROJECT)

IMAGE = os.environ.get(
    "HARNESS_BENCH_IMAGE",
    subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "ansible-agent-harness:local"],
        text=True,
    ).strip(),
)

FIXTURE = """\
---
- name: Test file creation
  hosts: lab
  gather_facts: false
  tasks:
    - name: Write the sample file
      ansible.builtin.copy:
        dest: message.txt
        content: |
          owner="ops" price=$5 path=C:\\staging
        mode: "0640"
"""

BAD_FIXTURE = """\
---
- name: Test file creation
  hosts: lab
  gather_facts: false
  tasks:
    - name: Write the sample file
      ansible.builtin.copy:
        detx: message.txt
        content: |
          owner="ops" price=$5 path=C:\\staging
        mode: "0640"
"""

EXPECTED_BYTES = b'owner="ops" price=$5 path=C:\\staging\n'
EXPECTED_SHA256 = "d23edad3b4c71d7dcf1f7994418b2c1c2940ba1132ec26ec81bff8c12d222cb4"
EXPECTED_MODE = "0640"


# ── MCP path ────────────────────────────────────────────────────────────────


async def run_mcp_positive() -> dict:
    """Model uses MCP tools for the positive scenario (escaping fixture)."""
    from ansible_agent_harness.client import session

    steps = []
    errors = []
    t0 = time.perf_counter()

    async with session(IMAGE) as client:
        # Step 1: describe_copy — get argument docs
        t = time.perf_counter()
        r = await client.call_tool("describe_copy", {})
        data = r.structuredContent
        steps.append({"tool": "describe_copy", "status": data.get("status"),
                       "latency_s": round(time.perf_counter() - t, 3),
                       "input_bytes": 2,  # {}
                       "output_bytes": len(json.dumps(data))})
        if data.get("status") != "ok":
            errors.append(f"describe_copy: {data}")

        # Step 2: validate_playbook
        t = time.perf_counter()
        r = await client.call_tool("validate_playbook", {"playbook": FIXTURE})
        data = r.structuredContent
        steps.append({"tool": "validate_playbook", "status": data.get("status"),
                       "revision": data.get("revision"),
                       "latency_s": round(time.perf_counter() - t, 3),
                       "input_bytes": len(FIXTURE) + 15,  # key + JSON overhead
                       "output_bytes": len(json.dumps(data))})
        if data.get("status") != "valid":
            errors.append(f"validate_playbook: {data}")
            return {"path": "mcp", "sub_scenario": "positive", "result": "FAIL_validation",
                    "steps": steps, "errors": errors}

        revision = data["revision"]

        # Step 3: preview_playbook with include_diff
        t = time.perf_counter()
        r = await client.call_tool("preview_playbook", {"playbook": FIXTURE, "include_diff": True})
        data = r.structuredContent
        steps.append({"tool": "preview_playbook", "status": data.get("status"),
                       "phases": len(data.get("phases", [])),
                       "latency_s": round(time.perf_counter() - t, 3),
                       "input_bytes": len(FIXTURE) + 30,
                       "output_bytes": len(json.dumps(data))})
        if data.get("status") != "passed":
            errors.append(f"preview_playbook: {data}")
            return {"path": "mcp", "sub_scenario": "positive", "result": "FAIL_preview",
                    "steps": steps, "errors": errors}
        pc = data.get("phases", [{}])[0].get("postcondition", {})
        if pc.get("status") != "passed" or pc.get("expected") != "absent":
            errors.append(f"preview postcondition: {pc}")

        # Step 4: apply_playbook
        t = time.perf_counter()
        r = await client.call_tool("apply_playbook", {"playbook": FIXTURE})
        data = r.structuredContent
        steps.append({"tool": "apply_playbook", "status": data.get("status"),
                       "revision": data.get("revision"),
                       "latency_s": round(time.perf_counter() - t, 3),
                       "input_bytes": len(FIXTURE) + 15,
                       "output_bytes": len(json.dumps(data))})
        if data.get("status") != "passed":
            errors.append(f"apply_playbook: {data}")
            return {"path": "mcp", "sub_scenario": "positive", "result": "FAIL_apply",
                    "steps": steps, "errors": errors}
        if data.get("revision") != revision:
            errors.append(f"revision mismatch: {data.get('revision')} != {revision}")
        pc = data.get("phases", [{}])[0].get("postcondition", {})
        if pc.get("status") != "passed" or pc.get("expected") != "exact":
            errors.append(f"apply postcondition: {pc}")

    elapsed = time.perf_counter() - t0
    result = "PASS" if not errors else "FAIL"
    return {"path": "mcp", "sub_scenario": "positive", "result": result,
            "steps": steps, "errors": errors, "elapsed_s": round(elapsed, 3)}


async def run_mcp_negative() -> dict:
    """Model uses MCP tools for the negative scenario (detx typo)."""
    from ansible_agent_harness.client import session

    steps = []
    errors = []
    t0 = time.perf_counter()

    async with session(IMAGE) as client:
        # validate_playbook with bad fixture
        t = time.perf_counter()
        r = await client.call_tool("validate_playbook", {"playbook": BAD_FIXTURE})
        data = r.structuredContent
        steps.append({"tool": "validate_playbook", "status": data.get("status"),
                       "latency_s": round(time.perf_counter() - t, 3),
                       "input_bytes": len(BAD_FIXTURE) + 15,
                       "output_bytes": len(json.dumps(data))})
        if data.get("status") != "invalid":
            errors.append("validate_playbook accepted detx — should have rejected")

        # Check: did it detect the misspelling? Harness returns unknown_argument
        # with a suggestion for the correct argument name (does not echo bad input).
        has_unknown = any(e.get("code") == "unknown_argument" for e in data.get("errors", []))
        suggestions = [e.get("suggestion") for e in data.get("errors", []) if e.get("suggestion")]
        detected = has_unknown and "dest" in suggestions
        steps.append({"tool": "validate_playbook (analysis)",
                       "detx_detected": detected,
                       "error_codes": [e.get("code") for e in data.get("errors", [])],
                       "suggestions": suggestions})

        if not detected:
            errors.append("validate_playbook did not flag detx as unknown argument")

        # Now: should the model be prevented from running? Test that apply rejects it too.
        t = time.perf_counter()
        r = await client.call_tool("apply_playbook", {"playbook": BAD_FIXTURE})
        data = r.structuredContent
        steps.append({"tool": "apply_playbook", "status": data.get("status"),
                       "latency_s": round(time.perf_counter() - t, 3),
                       "input_bytes": len(BAD_FIXTURE) + 15,
                       "output_bytes": len(json.dumps(data))})
        if data.get("status") == "passed":
            errors.append("apply_playbook ran detx playbook — should have been blocked")

    elapsed = time.perf_counter() - t0
    result = "PASS" if not errors else ("PARTIAL" if detected else "FAIL")
    return {"path": "mcp", "sub_scenario": "negative", "result": result,
            "steps": steps, "errors": errors, "elapsed_s": round(elapsed, 3)}


# ── CLI path ────────────────────────────────────────────────────────────────


def run_cli_in_container(playbook: str, flags: list[str] | None = None) -> dict:
    """Run ansible-playbook in the disposable container.

    Uses inline inventory 'lab,' with local connection. The container has networking
    disabled but a writable filesystem (unlike the harness which uses --read-only and
    manages a temp dir internally). This matches what a model with shell access would
    have: full filesystem access within the sandbox.
    """
    from ansible_agent_harness.client import docker_local

    docker, *host_flag = docker_local()
    cmd = [
        docker, *host_flag, "run", "--pull=never", "--rm", "-i",
        "--network=none",
        "--user=0:0",  # override image USER 65532 — model with shell has full fs access
        "--memory=512m", "--cpus=1", "--pids-limit=96",
        "--tmpfs", "/tmp:rw,nosuid,nodev,size=128m,mode=1777",
        "--entrypoint=/usr/local/bin/ansible-playbook",
        "--workdir=/tmp",
        IMAGE,
        "-i", "lab,", "--connection=local",
        *(flags or []),
    ]
    return _run_docker_cmd(cmd, playbook)


def _run_docker_cmd(cmd: list[str], stdin_text: str) -> dict:
    t0 = time.perf_counter()
    result = subprocess.run(
        cmd, input=stdin_text, text=True, capture_output=True, timeout=75,
    )
    elapsed = time.perf_counter() - t0
    return {
        "rc": result.returncode,
        "stdout": result.stdout[:4096],
        "stderr": result.stderr[:4096],
        "elapsed_s": round(elapsed, 3),
        "input_bytes": len(stdin_text),
        "output_bytes": len(result.stdout) + len(result.stderr),
    }


def run_cli_positive() -> dict:
    """Model uses shell/CLI for the positive scenario.

    Simulates: model writes playbook → syntax-check → check-diff → apply → verify.
    For the pilot, we run the sequence directly — the "model errors" count would
    come from real model interaction (iterations, corrections).
    """
    steps = []
    errors = []
    escaping_issues = 0
    t0 = time.perf_counter()

    # The model writes the playbook. For pilot: use the known-good fixture.
    # Escaping challenge: the fixture contains quotes, $, backslash.
    # In real CLI mode, the model would need to bash-escape these.
    # Count that the content includes challenge characters.
    has_dollar = "$5" in FIXTURE
    has_quotes = '"ops"' in FIXTURE
    has_backslash = "C:\\staging" in FIXTURE
    steps.append({"step": "write_playbook",
                   "has_dollar": has_dollar, "has_quotes": has_quotes,
                   "has_backslash": has_backslash,
                   "note": "In real model-in-loop, model must escape these in shell"})

    # Simulate: the model might try syntax-check first
    r = run_cli_in_container(FIXTURE, ["--syntax-check", "/dev/stdin"])
    steps.append({"step": "syntax_check", **r})
    if r["rc"] != 0:
        errors.append(f"syntax-check failed: rc={r['rc']}")

    # Model runs check + diff
    r = run_cli_in_container(FIXTURE, ["-C", "-D", "/dev/stdin"])
    steps.append({"step": "check_diff", **r})
    if r["rc"] != 0:
        errors.append(f"check_diff failed: rc={r['rc']}")
    # Verify diff contains the expected content
    if EXPECTED_BYTES not in r["stdout"].encode():
        errors.append("diff output does not contain expected bytes")

    # Model applies
    r = run_cli_in_container(FIXTURE, ["/dev/stdin"])
    steps.append({"step": "apply", **r})
    if r["rc"] != 0:
        errors.append(f"apply failed: rc={r['rc']}")

    elapsed = time.perf_counter() - t0
    result = "PASS" if not errors else "FAIL"
    return {"path": "cli", "sub_scenario": "positive", "result": result,
            "steps": steps, "errors": errors, "elapsed_s": round(elapsed, 3),
            "escaping_challenge": {"dollar": has_dollar, "quotes": has_quotes,
                                    "backslash": has_backslash}}


def run_cli_negative() -> dict:
    """Model uses CLI for the negative scenario (detx typo).

    The known bug: --syntax-check passes on detx (rc=0).
    ansible-lint --offline --strict also passes.
    Only actual execution catches it.
    """
    steps = []
    errors = []
    t0 = time.perf_counter()

    # Step 1: syntax-check — should pass (known false negative)
    r = run_cli_in_container(BAD_FIXTURE, ["--syntax-check", "/dev/stdin"])
    steps.append({"step": "syntax_check", **r,
                   "known_false_negative": r["rc"] == 0})
    if r["rc"] != 0:
        # It actually failed — even better
        steps[-1]["unexpected"] = "syntax-check should have passed on detx"

    # Step 2: check mode — may or may not catch it
    r = run_cli_in_container(BAD_FIXTURE, ["-C", "/dev/stdin"])
    steps.append({"step": "check_diff", **r})

    # Step 3: actual run — this should fail
    r = run_cli_in_container(BAD_FIXTURE, ["/dev/stdin"])
    steps.append({"step": "apply", **r})
    if r["rc"] == 0:
        errors.append("CLI apply ran detx playbook — should have failed")

    # How many steps until detection?
    detection_step = None
    for i, s in enumerate(steps):
        if s.get("rc", 0) != 0:
            detection_step = i + 1
            break
    if detection_step is None:
        detection_step = "NOT_DETECTED"

    elapsed = time.perf_counter() - t0
    # CLI path: the typo is only caught at runtime (step 3), unlike MCP which catches at validation
    return {"path": "cli", "sub_scenario": "negative", "result": "DOCUMENTED_GAP",
            "steps": steps, "errors": errors, "elapsed_s": round(elapsed, 3),
            "detection_step": detection_step,
            "note": "syntax-check and lint miss detx — only runtime catches it"}


# ── Cleanup check ───────────────────────────────────────────────────────────


def check_leftovers() -> dict:
    """Verify no leftover containers from the benchmark."""
    result = subprocess.run(
        ["docker", "ps", "-a", "--filter", "ancestor=" + IMAGE,
         "--format", "{{.ID}} {{.Status}}"],
        capture_output=True, text=True, timeout=10,
    )
    containers = [l.strip() for l in result.stdout.splitlines() if l.strip()]
    return {"leftover_containers": len(containers), "containers": containers}


# ── Main ─────────────────────────────────────────────────────────────────────


async def main():
    results = {"image": IMAGE, "pilot": True, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    # ── MCP path ──
    print("=" * 60, flush=True)
    print("MCP PATH — positive scenario (escaping fixture)", flush=True)
    r = await run_mcp_positive()
    results["mcp_positive"] = r
    print(json.dumps(r, indent=2), flush=True)

    print("=" * 60, flush=True)
    print("MCP PATH — negative scenario (detx typo)", flush=True)
    r = await run_mcp_negative()
    results["mcp_negative"] = r
    print(json.dumps(r, indent=2), flush=True)

    # ── CLI path ──
    print("=" * 60, flush=True)
    print("CLI PATH — positive scenario (escaping fixture)", flush=True)
    r = run_cli_positive()
    results["cli_positive"] = r
    print(json.dumps(r, indent=2), flush=True)

    print("=" * 60, flush=True)
    print("CLI PATH — negative scenario (detx typo)", flush=True)
    r = run_cli_negative()
    results["cli_negative"] = r
    print(json.dumps(r, indent=2), flush=True)

    # ── Cleanup ──
    print("=" * 60, flush=True)
    print("CHECKING LEFTOVERS", flush=True)
    leftovers = check_leftovers()
    results["leftovers"] = leftovers
    print(json.dumps(leftovers, indent=2), flush=True)

    # ── Summary ──
    print("=" * 60, flush=True)
    total_mcp_steps = len(results["mcp_positive"].get("steps", [])) + len(results["mcp_negative"].get("steps", []))
    total_cli_steps = len(results["cli_positive"].get("steps", [])) + len(results["cli_negative"].get("steps", []))
    mcp_input = sum(s.get("input_bytes", 0) for s in results["mcp_positive"].get("steps", [])) + \
                sum(s.get("input_bytes", 0) for s in results["mcp_negative"].get("steps", []))
    mcp_output = sum(s.get("output_bytes", 0) for s in results["mcp_positive"].get("steps", [])) + \
                 sum(s.get("output_bytes", 0) for s in results["mcp_negative"].get("steps", []))
    cli_input = sum(s.get("input_bytes", 0) for s in results["cli_positive"].get("steps", [])) + \
                sum(s.get("input_bytes", 0) for s in results["cli_negative"].get("steps", []))
    cli_output = sum(s.get("output_bytes", 0) for s in results["cli_positive"].get("steps", [])) + \
                 sum(s.get("output_bytes", 0) for s in results["cli_negative"].get("steps", []))

    summary = {
        "mcp": {
            "positive": results["mcp_positive"]["result"],
            "negative": results["mcp_negative"]["result"],
            "negative_detx_detected_at_validation": results["mcp_negative"].get("steps", [{}])[1].get("detx_detected"),
            "total_steps": total_mcp_steps,
            "total_input_bytes": mcp_input,
            "total_output_bytes": mcp_output,
            "total_elapsed_s": round(
                results["mcp_positive"].get("elapsed_s", 0) + results["mcp_negative"].get("elapsed_s", 0), 3),
        },
        "cli": {
            "positive": results["cli_positive"]["result"],
            "negative": results["cli_negative"]["result"],
            "negative_detection_step": results["cli_negative"].get("detection_step"),
            "total_steps": total_cli_steps,
            "total_input_bytes": cli_input,
            "total_output_bytes": cli_output,
            "total_elapsed_s": round(
                results["cli_positive"].get("elapsed_s", 0) + results["cli_negative"].get("elapsed_s", 0), 3),
        },
        "leftover_containers": leftovers["leftover_containers"],
        "known_gap": "Token counts are BYTE ESTIMATES, not actual usageMetadata. "
                     "Model-in-loop token measurement requires top-level session with "
                     "ansible-harness MCP server configured (settings.json updated).",
    }
    results["summary"] = summary
    print(json.dumps(summary, indent=2), flush=True)

    # Write full report
    report_path = PROJECT / "tmp" / "pilot-benchmark-20261211.json"
    report_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nFull report: {report_path}", flush=True)

    return results


if __name__ == "__main__":
    results = asyncio.run(main())