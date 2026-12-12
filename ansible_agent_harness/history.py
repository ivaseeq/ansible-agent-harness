"""Local execution state and bounded, redacted reports."""

import asyncio
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from mcp import types

from .execution import operation_fields, public_report

TOOLS = {
    "list_runs": ("List recent executions in this launcher scope.", {"limit": {"type": "integer"}}),
    "get_run": ("Read the saved state and report for one run.", {"run_id": {"type": "string"}}),
    "get_run_events": (
        "Read the bounded task outcomes saved for one run.",
        {"run_id": {"type": "string"}},
    ),
    "cancel_run": ("Request cancellation of an active run.", {"run_id": {"type": "string"}}),
    "reconcile_run": (
        "Acknowledge that an unknown run and its target state have been reconciled.",
        {"run_id": {"type": "string"}},
    ),
}


def history_tools():
    return [
        types.Tool(
            name=name,
            description=description,
            inputSchema={
                "type": "object",
                "properties": fields,
                "additionalProperties": False,
                "required": [] if name == "list_runs" else ["run_id"],
            },
        )
        for name, (description, fields) in TOOLS.items()
    ]


def failure(code, *, status="error"):
    return {"status": status, "errors": [{"code": code}]}


def tool_result(report):
    return types.CallToolResult(
        isError=report["status"] not in {"ok", "valid", "passed"},
        structuredContent=report,
        content=[types.TextContent(type="text", text=json.dumps(report))],
    )


class RunHistory:
    def __init__(self, scope, path=None):
        if path is None:
            base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
            key = hashlib.sha256(scope.encode()).hexdigest()
            path = base / "ansible-agent-harness" / key / "runs.sqlite3"
        self.path = Path(path).absolute()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        for path in (self.path, self.lock_path):
            with closing_file(path):
                pass
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, operation TEXT NOT NULL, state TEXT NOT NULL,
                wait_state TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
                report TEXT NOT NULL, reconciled_at REAL
            )""")
        self.recover()

    @property
    def lock_path(self):
        return self.path.with_name(self.path.name + ".lock")

    def db(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return closing(db)

    def lease(self):
        file = closing_file(self.lock_path)
        try:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file.close()
            return None
        return file

    @staticmethod
    def recover_rows(db):
        now = time.time()
        db.execute(
            "UPDATE runs SET state='unknown', wait_state='disconnected', updated_at=? "
            "WHERE state IN ('running','cancel_requested')",
            (now,),
        )
        db.execute(
            "UPDATE runs SET state='canceled', wait_state='disconnected', updated_at=? "
            "WHERE state='queued'",
            (now,),
        )

    def recover(self):
        # Normal history reads must not contend with execution admission.
        with self.db() as db:
            pending = db.execute(
                "SELECT 1 FROM runs WHERE state IN ('queued','running','cancel_requested') LIMIT 1"
            ).fetchone()
        if pending is None:
            return
        lease = self.lease()
        if lease is not None:
            with lease, self.db() as db:
                self.recover_rows(db)

    def save_progress(self, run_id, report):
        safe = json.dumps(public_report(report))
        with self.db() as db:
            db.execute(
                "UPDATE runs SET report=?, updated_at=? WHERE id=?",
                (safe, time.time(), run_id),
            )

    def request_cancel(self, run_id, detached=False):
        with self.db() as db:
            db.execute(
                """UPDATE runs SET
                   state=CASE state WHEN 'queued' THEN 'canceled' WHEN 'running' THEN 'cancel_requested'
                              ELSE state END,
                   wait_state=CASE WHEN ? THEN 'canceled' ELSE wait_state END, updated_at=?
                   WHERE id=? AND (? OR state IN ('queued','running','cancel_requested'))""",
                (detached, time.time(), run_id, detached),
            )

    def cancelled(self, run_id):
        with self.db() as db:
            row = db.execute("SELECT state FROM runs WHERE id=?", (run_id,)).fetchone()
        return row["state"] in ("canceled", "cancel_requested")

    async def run(self, operation, execute, *, busy_code="runner_busy"):
        lease = self.lease()
        if lease is None:
            return failure(busy_code)
        run_id = uuid4().hex
        fields = operation_fields(operation, [])
        now = time.time()
        try:
            with self.db() as db:
                self.recover_rows(db)
                blocked = db.execute(
                    "SELECT id FROM runs WHERE state='unknown' AND reconciled_at IS NULL "
                    "ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
                if blocked:
                    lease.close()
                    return {**failure("reconciliation_required"), "run_id": blocked["id"]}
                db.execute(
                    "INSERT INTO runs VALUES (?,?,'queued','waiting',?,?,?,NULL)",
                    (run_id, operation, now, now, json.dumps(fields)),
                )
        except BaseException:
            lease.close()
            raise

        def invoke():
            report = fields

            def progress(update):
                nonlocal report
                report = {**fields, **update}
                self.save_progress(run_id, report)

            with lease:
                with self.db() as db:
                    started = db.execute(
                        "UPDATE runs SET state='running', updated_at=? WHERE id=? AND state='queued'",
                        (time.time(), run_id),
                    ).rowcount
                if started:
                    try:
                        report = {
                            **fields,
                            **execute(run_id, lambda: self.cancelled(run_id), progress),
                        }
                    except Exception:
                        report = {**report, **failure("worker_result_unknown", status="unknown")}
                else:
                    report = {**fields, **failure("canceled_before_start", status="canceled")}
                state = report["status"]
                receipt_id = report.get("run_id") if report.get("delivery") == "existing" else None
                with self.db() as db:
                    safe = json.dumps(public_report(report))
                    if receipt_id:
                        db.execute("BEGIN IMMEDIATE")
                        if db.execute("SELECT 1 FROM runs WHERE id=?", (receipt_id,)).fetchone():
                            db.execute(
                                "UPDATE runs SET report=?, state=?, updated_at=? WHERE id=?",
                                (safe, state, time.time(), receipt_id),
                            )
                            db.execute("DELETE FROM runs WHERE id=?", (run_id,))
                            db.commit()
                            return report
                    db.execute(
                        """UPDATE runs SET report=?, state=?, updated_at=?,
                           wait_state=CASE wait_state WHEN 'waiting' THEN 'returned' ELSE wait_state END,
                           id=? WHERE id=?""",
                        (safe, state, time.time(), receipt_id or run_id, run_id),
                    )
                    if receipt_id:
                        db.commit()
                return {**report, "run_id": receipt_id or run_id, "execution_state": state}

        job = asyncio.create_task(asyncio.to_thread(invoke))
        try:
            return await asyncio.shield(job)
        except asyncio.CancelledError:
            self.request_cancel(run_id, detached=True)
            raise

    def signed_preview(self, execution_id):
        with self.db() as db:
            row = db.execute(
                """SELECT report FROM runs WHERE state='passed' AND operation='preview'
                   AND json_extract(report, '$.execution_id')=?
                   AND json_extract(report, '$.requires_approval')=1 LIMIT 1""",
                (execution_id,),
            ).fetchone()
        return json.loads(row["report"]) if row else None

    def query(self, name, args):
        self.recover()
        if name == "list_runs":
            limit = args.get("limit", 20)
            if set(args) - {"limit"} or type(limit) is not int or not 1 <= limit <= 100:
                return failure("invalid_tool_arguments")
            with self.db() as db:
                rows = db.execute(
                    "SELECT id,operation,state,wait_state,created_at,updated_at,reconciled_at,report "
                    "FROM runs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return {"status": "ok", "runs": [self.summary(row) for row in rows]}
        run_id = args.get("run_id")
        if (
            set(args) != {"run_id"}
            or not isinstance(run_id, str)
            or not re.fullmatch("[a-f0-9]{32}", run_id)
        ):
            return failure("invalid_tool_arguments")
        if name == "cancel_run":
            self.request_cancel(run_id)
        with self.db() as db:
            if name == "reconcile_run":
                lease = self.lease()
                if lease is None:
                    return failure("runner_busy")
                with lease:
                    db.execute(
                        "UPDATE runs SET reconciled_at=? WHERE id=? AND state='unknown'",
                        (time.time(), run_id),
                    )
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return failure("unknown_run")
        report = json.loads(row["report"])
        summary = self.summary(row)
        if name == "get_run":
            if row["state"] == "unknown" and row["wait_state"] == "disconnected":
                report.update(status="unknown", errors=[{"code": "worker_result_unknown"}])
            summary["report"] = report
        elif name == "get_run_events":
            summary["tasks"] = report.get("tasks", [])
            summary["tasks_truncated"] = report.get("tasks_truncated", False)
            if "phases" in report:
                summary["phases"] = [
                    {k: v for k, v in phase.items() if k in {"phase", "tasks", "tasks_truncated"}}
                    for phase in report["phases"]
                ]
        return {"status": "ok", **summary}

    @staticmethod
    def summary(row):
        return {
            "run_id": row["id"],
            "requested_operation": row["operation"],
            "effective_mode": json.loads(row["report"]).get("effective_mode", "unknown"),
            "execution_state": row["state"],
            "wait_state": row["wait_state"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "requires_reconciliation": row["state"] == "unknown" and row["reconciled_at"] is None,
        }


def closing_file(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    return os.fdopen(fd, "rb+")
