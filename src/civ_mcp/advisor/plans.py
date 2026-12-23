"""按开局与回合保存战略承诺的独立 SQLite 记录层。

设计要点：

* 每个开局以 24 位小写十六进制 ``boot`` 隔离；数据库为
  ``<data_dir>/plans.sqlite3``，不依赖游戏进程或网络。
* 任务变更写入只追加的事件表。查询在指定 ``turn`` 回放事件，因此普通读档
  不会泄露尚未到达回合的内容；命中更早回合的写操作会创建新的分支，旧分支
  的事件保留在库中作为审计历史，但不会重新出现在当前分支。
* ``add`` 以 task_id 幂等：同一创建载荷重试返回原任务；载荷不同则报
  ``add_conflict``。``done`` / ``cancel`` / ``defer`` 必须提供当前
  ``revision`` 和证据/变更原因，成功返回 revision + 1。
* ``list`` 与 ``history`` 只读；数据库不存在时直接返回空结果，不创建目录或
  文件。所有预期错误均返回 ``{"ok": False, "code": ..., "error": ...}``。

摘要中的 ``due_now`` 是 open 且 ``due == turn``，``overdue`` 是 open 且
``due < turn``，``upcoming`` 是 open 且 ``due > turn``。执行率
``execution_rate = done / (done + open)``；取消的任务不计入执行率分母。
所有 due 都是绝对回合，不做相对偏移。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

DB_FILENAME = "plans.sqlite3"

_OPS = frozenset({"list", "add", "done", "cancel", "defer", "history"})
_MUTATING_OPS = frozenset({"add", "done", "cancel", "defer"})
_BOOT_RE = re.compile(r"[0-9a-f]{24}")
_MAX_SQLITE_INT = (1 << 63) - 1


def _is_int(value: Any, minimum: int = 0) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and minimum <= value <= _MAX_SQLITE_INT
    )


def _error(
    op: Any,
    boot: Any,
    turn: Any,
    code: str,
    message: str,
    **extra: Any,
) -> dict:
    result: dict[str, Any] = {
        "ok": False,
        "op": op,
        "boot": boot,
        "turn": turn,
        "code": code,
        "error": message,
    }
    result.update(extra)
    return result


def _public_task(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": task["task_id"],
        "title": task["title"],
        "due": task["due"],
        "condition": task["condition"],
        "evidence": task["evidence"],
        "status": task["status"],
        "revision": task["revision"],
        "created_turn": task["created_turn"],
        "updated_turn": task["updated_turn"],
        "completed_turn": task["completed_turn"],
        "cancelled_turn": task["cancelled_turn"],
        "defer_count": task["defer_count"],
    }


def _public_event(event: Any) -> dict[str, Any]:
    return {
        "seq": event["seq"],
        "turn": event["turn"],
        "op": event["op"],
        "task_id": event["task_id"],
        "revision": event["revision"],
        "prev_revision": event["prev_revision"],
        "status": event["status"],
        "title": event["title"],
        "due": event["due"],
        "previous_due": event["previous_due"] if event["op"] == "defer" else None,
        "condition": event["condition"],
        "evidence": event["evidence"],
    }


def _apply_event(tasks: dict[str, dict[str, Any]], event: Any) -> None:
    task_id = event["task_id"]
    op = event["op"]
    if op == "add":
        tasks[task_id] = {
            "task_id": task_id,
            "title": event["title"],
            "due": event["due"],
            "condition": event["condition"],
            "evidence": event["evidence"],
            "status": "open",
            "revision": event["revision"],
            "created_turn": event["turn"],
            "updated_turn": event["turn"],
            "completed_turn": None,
            "cancelled_turn": None,
            "defer_count": 0,
            # 原始 add 载荷用于判断重试是否幂等，不对外输出。
            "_add_title": event["title"],
            "_add_due": event["due"],
            "_add_condition": event["condition"],
            "_add_evidence": event["evidence"],
        }
        return

    task = tasks.get(task_id)
    if task is None:
        return
    task["revision"] = event["revision"]
    task["updated_turn"] = event["turn"]
    task["evidence"] = event["evidence"]
    task["status"] = event["status"]
    if op == "defer":
        task["due"] = event["due"]
        task["defer_count"] += 1
    elif op == "done":
        task["completed_turn"] = event["turn"]
    elif op == "cancel":
        task["cancelled_turn"] = event["turn"]


def _state_from_events(events: list[sqlite3.Row]) -> dict[str, dict[str, Any]]:
    tasks: dict[str, dict[str, Any]] = {}
    for event in events:
        _apply_event(tasks, event)
    return tasks


def _summary(tasks: list[dict[str, Any]], turn: int) -> dict[str, Any]:
    total = len(tasks)
    open_tasks = [task for task in tasks if task["status"] == "open"]
    done_tasks = [task for task in tasks if task["status"] == "done"]
    overdue_tasks = [task for task in open_tasks if task["due"] < turn]
    due_now_tasks = [task for task in open_tasks if task["due"] == turn]
    upcoming = sum(1 for task in open_tasks if task["due"] > turn)
    done_on_time = sum(
        1
        for task in done_tasks
        if task["completed_turn"] is not None and task["completed_turn"] <= task["due"]
    )
    done_late = len(done_tasks) - done_on_time
    execution_denominator = len(done_tasks) + len(open_tasks)
    execution_rate = (
        round(len(done_tasks) / execution_denominator, 4)
        if execution_denominator
        else 0.0
    )
    completion_rate = round(len(done_tasks) / total, 4) if total else 0.0
    on_time_rate = round(done_on_time / len(done_tasks), 4) if done_tasks else 0.0
    return {
        "total": total,
        "open": len(open_tasks),
        "done": len(done_tasks),
        "cancelled": sum(1 for task in tasks if task["status"] == "cancelled"),
        "overdue": len(overdue_tasks),
        "due_now": len(due_now_tasks),
        "due_total": len(overdue_tasks) + len(due_now_tasks),
        "upcoming": upcoming,
        "overdue_task_ids": [task["task_id"] for task in overdue_tasks],
        "due_now_task_ids": [task["task_id"] for task in due_now_tasks],
        "done_on_time": done_on_time,
        "done_late": done_late,
        "execution_rate": execution_rate,
        "execution_rate_percent": round(execution_rate * 100, 2),
        "completion_rate": completion_rate,
        "on_time_rate": on_time_rate,
    }


def _tables_ready(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name IN ('boots', 'branches', 'events')"
    ).fetchall()
    return {row["name"] for row in rows} == {"boots", "branches", "events"}


def _init_schema(conn: sqlite3.Connection) -> None:
    # 逐条 execute，避免 executescript 隐式提交当前事务。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS boots (
            boot TEXT PRIMARY KEY,
            current_branch INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS branches (
            branch_id INTEGER PRIMARY KEY AUTOINCREMENT,
            boot TEXT NOT NULL,
            parent_branch INTEGER,
            base_turn INTEGER,
            created_turn INTEGER NOT NULL,
            FOREIGN KEY (boot) REFERENCES boots(boot),
            FOREIGN KEY (parent_branch) REFERENCES branches(branch_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            boot TEXT NOT NULL,
            branch_id INTEGER NOT NULL,
            turn INTEGER NOT NULL,
            task_id TEXT NOT NULL,
            op TEXT NOT NULL CHECK (op IN ('add', 'done', 'cancel', 'defer')),
            revision INTEGER NOT NULL CHECK (revision >= 1),
            prev_revision INTEGER,
            status TEXT NOT NULL CHECK (status IN ('open', 'done', 'cancelled')),
            title TEXT NOT NULL,
            due INTEGER NOT NULL,
            previous_due INTEGER,
            condition TEXT NOT NULL,
            evidence TEXT NOT NULL,
            FOREIGN KEY (boot) REFERENCES boots(boot),
            FOREIGN KEY (branch_id) REFERENCES branches(branch_id),
            UNIQUE (branch_id, task_id, revision)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_branch_turn "
        "ON events(branch_id, turn, seq)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_boot_task "
        "ON events(boot, task_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_branches_boot ON branches(boot)"
    )


def _fetch_events(
    conn: sqlite3.Connection,
    boot: str,
    branch_id: int,
    upto: int | None,
) -> list[sqlite3.Row]:
    """回放当前分支及其祖先在各自截断回合内的可见事件。"""
    sql = """
        WITH RECURSIVE lineage(branch_id, cutoff) AS (
            SELECT ?, ?
            UNION ALL
            SELECT b.parent_branch, MIN(lineage.cutoff, b.base_turn)
            FROM lineage
            JOIN branches AS b ON b.branch_id = lineage.branch_id
            WHERE b.parent_branch IS NOT NULL
        )
        SELECT e.seq, e.branch_id, e.turn, e.task_id, e.op, e.revision,
               e.prev_revision, e.status, e.title, e.due, e.previous_due,
               e.condition, e.evidence
        FROM events AS e
        JOIN lineage AS l ON e.branch_id = l.branch_id
        WHERE e.boot = ? AND e.turn <= l.cutoff
    """
    params: list[Any] = [branch_id, _MAX_SQLITE_INT, boot]
    if upto is not None:
        sql += " AND e.turn <= ?"
        params.append(upto)
    sql += " ORDER BY e.turn ASC, e.seq ASC"
    return conn.execute(sql, params).fetchall()


def _prepare_branch(
    conn: sqlite3.Connection,
    boot: str,
    turn: int,
    boot_row: sqlite3.Row | None,
) -> int:
    if boot_row is None:
        conn.execute(
            "INSERT INTO boots(boot, current_branch) VALUES (?, 0)",
            (boot,),
        )
        branch_id = conn.execute(
            "INSERT INTO branches(boot, parent_branch, base_turn, created_turn) "
            "VALUES (?, NULL, NULL, ?)",
            (boot, turn),
        ).lastrowid
        conn.execute(
            "UPDATE boots SET current_branch = ? WHERE boot = ?",
            (branch_id, boot),
        )
        return int(branch_id)

    branch_id = int(boot_row["current_branch"])
    visible = _fetch_events(conn, boot, branch_id, upto=None)
    max_turn = max((event["turn"] for event in visible), default=None)
    if max_turn is not None and turn < max_turn:
        new_branch_id = conn.execute(
            "INSERT INTO branches(boot, parent_branch, base_turn, created_turn) "
            "VALUES (?, ?, ?, ?)",
            (boot, branch_id, turn, turn),
        ).lastrowid
        new_branch_id = int(new_branch_id)
        conn.execute(
            "UPDATE boots SET current_branch = ? WHERE boot = ?",
            (new_branch_id, boot),
        )
        return new_branch_id
    return branch_id


def _insert_event(
    conn: sqlite3.Connection,
    *,
    boot: str,
    branch_id: int,
    turn: int,
    task_id: str,
    op: str,
    revision: int,
    prev_revision: int | None,
    status: str,
    title: str,
    due: int,
    previous_due: int | None,
    condition: str,
    evidence: str,
) -> dict[str, Any]:
    cursor = conn.execute(
        """
        INSERT INTO events(
            boot, branch_id, turn, task_id, op, revision, prev_revision,
            status, title, due, previous_due, condition, evidence
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            boot,
            branch_id,
            turn,
            task_id,
            op,
            revision,
            prev_revision,
            status,
            title,
            due,
            previous_due,
            condition,
            evidence,
        ),
    )
    return {
        "seq": cursor.lastrowid,
        "branch_id": branch_id,
        "turn": turn,
        "task_id": task_id,
        "op": op,
        "revision": revision,
        "prev_revision": prev_revision,
        "status": status,
        "title": title,
        "due": due,
        "previous_due": previous_due,
        "condition": condition,
        "evidence": evidence,
    }


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _empty_read(op: str, boot: str, turn: int, task_id: str) -> dict:
    result: dict[str, Any] = {
        "ok": True,
        "op": op,
        "boot": boot,
        "turn": turn,
    }
    if op == "list":
        result["tasks"] = []
        result["summary"] = _summary([], turn)
    else:
        result["task_id"] = task_id
        result["events"] = []
        result["count"] = 0
        result["task"] = None
    return result


def _read_operation(
    db_path: Path,
    boot: str,
    turn: int,
    op: str,
    task_id: str,
) -> dict:
    if not db_path.exists():
        return _empty_read(op, boot, turn, task_id)
    if db_path.is_dir():
        return _error(op, boot, turn, "storage_error", f"{db_path} 不是数据库文件")

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_readonly(db_path)
        if not _tables_ready(conn):
            return _empty_read(op, boot, turn, task_id)
        boot_row = conn.execute(
            "SELECT current_branch FROM boots WHERE boot = ?",
            (boot,),
        ).fetchone()
        if boot_row is None:
            return _empty_read(op, boot, turn, task_id)

        events = _fetch_events(
            conn,
            boot,
            int(boot_row["current_branch"]),
            upto=turn,
        )
        tasks = _state_from_events(events)

        if op == "list":
            ordered = sorted(
                tasks.values(),
                key=lambda task: (task["due"], task["task_id"]),
            )
            return {
                "ok": True,
                "op": "list",
                "boot": boot,
                "turn": turn,
                "tasks": [_public_task(task) for task in ordered],
                "summary": _summary(ordered, turn),
            }

        selected = [
            _public_event(event)
            for event in events
            if not task_id or event["task_id"] == task_id
        ]
        current = tasks.get(task_id) if task_id else None
        return {
            "ok": True,
            "op": "history",
            "boot": boot,
            "turn": turn,
            "task_id": task_id,
            "events": selected,
            "count": len(selected),
            "task": _public_task(current) if current is not None else None,
        }
    except sqlite3.Error as exc:
        return _error(op, boot, turn, "storage_error", str(exc))
    finally:
        if conn is not None:
            conn.close()


def _write_operation(
    root: Path,
    boot: str,
    turn: int,
    op: str,
    task_id: str,
    title: str,
    due: int | None,
    condition: str,
    evidence: str,
    revision: int | None,
) -> dict:
    db_path = root / DB_FILENAME

    if db_path.exists() and db_path.is_dir():
        return _error(op, boot, turn, "storage_error", f"{db_path} 不是数据库文件")
    if not db_path.exists() and op != "add":
        return _error(op, boot, turn, "not_found", f"任务 {task_id!r} 不存在")
    if not root.exists():
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return _error(op, boot, turn, "storage_error", str(exc))

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("BEGIN IMMEDIATE")

        if not _tables_ready(conn):
            if op != "add":
                conn.execute("ROLLBACK")
                return _error(op, boot, turn, "not_found", f"任务 {task_id!r} 不存在")
            _init_schema(conn)

        boot_row = conn.execute(
            "SELECT current_branch FROM boots WHERE boot = ?",
            (boot,),
        ).fetchone()
        if boot_row is None and op != "add":
            conn.execute("ROLLBACK")
            return _error(op, boot, turn, "not_found", f"任务 {task_id!r} 不存在")

        branch_id = _prepare_branch(conn, boot, turn, boot_row)
        events = _fetch_events(conn, boot, branch_id, upto=turn)
        tasks = _state_from_events(events)

        result: dict
        wrote_event = False

        if op == "add":
            existing = tasks.get(task_id)
            if existing is not None:
                same_payload = (
                    existing["_add_title"] == title
                    and existing["_add_due"] == due
                    and existing["_add_condition"] == condition
                    and existing["_add_evidence"] == evidence
                )
                if not same_payload:
                    result = _error(
                        op,
                        boot,
                        turn,
                        "add_conflict",
                        f"任务 {task_id!r} 已存在且创建载荷不同；变更请走 CAS 操作",
                        current_revision=existing["revision"],
                        task=_public_task(existing),
                    )
                else:
                    result = {
                        "ok": True,
                        "op": "add",
                        "boot": boot,
                        "turn": turn,
                        "task_id": task_id,
                        "revision": existing["revision"],
                        "created": False,
                        "idempotent": True,
                        "task": _public_task(existing),
                    }
            else:
                event = _insert_event(
                    conn,
                    boot=boot,
                    branch_id=branch_id,
                    turn=turn,
                    task_id=task_id,
                    op="add",
                    revision=1,
                    prev_revision=None,
                    status="open",
                    title=title,
                    due=int(due),  # 已由 manage 校验
                    previous_due=None,
                    condition=condition,
                    evidence=evidence,
                )
                _apply_event(tasks, event)
                wrote_event = True
                result = {
                    "ok": True,
                    "op": "add",
                    "boot": boot,
                    "turn": turn,
                    "task_id": task_id,
                    "revision": 1,
                    "created": True,
                    "idempotent": False,
                    "task": _public_task(tasks[task_id]),
                }
        else:
            current = tasks.get(task_id)
            if current is None:
                result = _error(
                    op,
                    boot,
                    turn,
                    "not_found",
                    f"任务 {task_id!r} 在该回合视图中不存在",
                )
            elif revision != current["revision"]:
                result = _error(
                    op,
                    boot,
                    turn,
                    "revision_conflict",
                    f"revision 不匹配：需要 {current['revision']}，收到 {revision!r}",
                    current_revision=current["revision"],
                    task=_public_task(current),
                )
            elif current["status"] != "open":
                result = _error(
                    op,
                    boot,
                    turn,
                    "already_closed",
                    f"任务 {task_id!r} 已是 {current['status']} 状态",
                    current_revision=current["revision"],
                    task=_public_task(current),
                )
            else:
                new_revision = current["revision"] + 1
                if op == "defer":
                    new_due = int(due)  # 已由 manage 校验
                    previous_due: int | None = current["due"]
                    new_status = "open"
                else:
                    new_due = current["due"]
                    previous_due = None
                    new_status = "done" if op == "done" else "cancelled"
                event = _insert_event(
                    conn,
                    boot=boot,
                    branch_id=branch_id,
                    turn=turn,
                    task_id=task_id,
                    op=op,
                    revision=new_revision,
                    prev_revision=current["revision"],
                    status=new_status,
                    title=current["title"],
                    due=new_due,
                    previous_due=previous_due,
                    condition=current["condition"],
                    evidence=evidence,
                )
                _apply_event(tasks, event)
                wrote_event = True
                task = tasks[task_id]
                result = {
                    "ok": True,
                    "op": op,
                    "boot": boot,
                    "turn": turn,
                    "task_id": task_id,
                    "revision": new_revision,
                    "changed": True,
                    "previous_due": previous_due,
                    "task": _public_task(task),
                }

        if result["ok"] and wrote_event:
            conn.execute("COMMIT")
        elif conn.in_transaction:
            conn.execute("ROLLBACK")
        return result
    except (sqlite3.Error, OSError) as exc:
        if conn is not None and conn.in_transaction:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        return _error(op, boot, turn, "storage_error", str(exc))
    finally:
        if conn is not None:
            conn.close()


def manage(
    data_dir: Path,
    boot: str,
    turn: int,
    op: str = "list",
    task_id: str = "",
    title: str = "",
    due: int | None = None,
    condition: str = "",
    evidence: str = "",
    revision: int | None = None,
) -> dict:
    """读取或变更某局在指定绝对回合的战略任务视图。

    op:
      * ``list``：返回该回合可见任务与摘要，只读。
      * ``add``：创建任务；task_id、title、due 必填，add 幂等。
      * ``done``：凭 revision CAS 完成，evidence 必填。
      * ``cancel``：凭 revision CAS 取消，evidence 必填（变更原因）。
      * ``defer``：凭 revision CAS 推迟，due（新的绝对回合）与 evidence 必填。
      * ``history``：返回可见事件；task_id 为空时返回全部任务。
    """
    if not isinstance(op, str) or op not in _OPS:
        return _error(
            op,
            boot,
            turn,
            "invalid_op",
            f"op 必须是 {sorted(_OPS)} 之一",
        )
    if not isinstance(boot, str) or _BOOT_RE.fullmatch(boot) is None:
        return _error(
            op,
            boot,
            turn,
            "invalid_boot",
            "boot 必须恰为 24 位小写十六进制字符串",
        )
    if not _is_int(turn, minimum=0):
        return _error(
            op,
            boot,
            turn,
            "invalid_turn",
            "turn 必须是非负整数",
        )

    try:
        root = Path(data_dir)
    except (TypeError, ValueError):
        return _error(op, boot, turn, "invalid_data_dir", "data_dir 不是有效路径")
    if root.exists() and not root.is_dir():
        return _error(op, boot, turn, "invalid_data_dir", "data_dir 必须是目录")

    if op == "list":
        return _read_operation(root / DB_FILENAME, boot, turn, op, "")
    if op == "history":
        if not isinstance(task_id, str):
            return _error(op, boot, turn, "invalid_task_id", "task_id 必须是字符串")
        return _read_operation(root / DB_FILENAME, boot, turn, op, task_id)

    if not isinstance(task_id, str) or not task_id.strip():
        return _error(op, boot, turn, "invalid_task_id", "task_id 必须是非空字符串")

    if op == "add":
        if not isinstance(title, str) or not title.strip():
            return _error(op, boot, turn, "invalid_title", "title 必须是非空字符串")
        if not _is_int(due, minimum=0):
            return _error(op, boot, turn, "invalid_due", "due 必须是非负整数（绝对回合）")
        if not isinstance(condition, str):
            return _error(op, boot, turn, "invalid_condition", "condition 必须是字符串")
        if not isinstance(evidence, str):
            return _error(op, boot, turn, "invalid_evidence", "evidence 必须是字符串")
    else:
        if not isinstance(evidence, str) or not evidence.strip():
            return _error(
                op,
                boot,
                turn,
                "evidence_required",
                "done / cancel / defer 必须提供非空 evidence（证据或变更原因）",
            )
        if revision is not None and not _is_int(revision, minimum=1):
            return _error(op, boot, turn, "invalid_revision", "revision 必须是正整数")
        if op == "defer" and not _is_int(due, minimum=0):
            return _error(
                op,
                boot,
                turn,
                "invalid_due",
                "defer 必须提供非负整数 due（新的绝对回合）",
            )

    assert op in _MUTATING_OPS
    return _write_operation(
        root,
        boot,
        turn,
        op,
        task_id,
        title,
        due,
        condition,
        evidence,
        revision,
    )
