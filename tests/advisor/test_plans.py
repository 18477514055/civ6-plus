from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from civ_mcp.advisor.plans import DB_FILENAME, manage


BOOT_A = "000000000000000000000001"
BOOT_B = "00000000000000000000000a"
BOOT_C = "0000000000000000000000ff"


def _by_id(result: dict) -> dict[str, dict]:
    return {task["task_id"]: task for task in result["tasks"]}


def _db(root: Path) -> Path:
    return root / DB_FILENAME


def _readonly_counts(db: Path) -> tuple[int, int, int]:
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        boots = conn.execute("SELECT COUNT(*) FROM boots").fetchone()[0]
        branches = conn.execute("SELECT COUNT(*) FROM branches").fetchone()[0]
        events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        return boots, branches, events
    finally:
        conn.close()


def test_list_and_history_before_creation_are_write_free(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    listed = manage(missing, BOOT_A, 1)
    assert listed["ok"] is True
    assert listed["tasks"] == []
    assert listed["summary"]["total"] == 0
    assert listed["summary"]["execution_rate"] == 0.0
    assert not missing.exists()

    empty = tmp_path / "empty"
    empty.mkdir()
    for op in ("list", "history"):
        result = manage(empty, BOOT_A, 1, op=op)
        assert result["ok"] is True
        if op == "history":
            assert result["events"] == []
        else:
            assert result["tasks"] == []
        assert list(empty.iterdir()) == []


def test_validation_does_not_create_storage(tmp_path: Path) -> None:
    root = tmp_path / "not-created"
    cases = [
        (dict(boot="A" * 24), "invalid_boot"),
        (dict(boot="0" * 23), "invalid_boot"),
        (dict(boot="g" * 24), "invalid_boot"),
        (dict(turn=-1), "invalid_turn"),
        (dict(turn=True), "invalid_turn"),
        (dict(op="bogus"), "invalid_op"),
        (dict(op="add", task_id=" ", title="t", due=2), "invalid_task_id"),
        (dict(op="add", task_id="t", title="", due=2), "invalid_title"),
        (dict(op="add", task_id="t", title="t"), "invalid_due"),
        (dict(op="add", task_id="t", title="t", due=-1), "invalid_due"),
        (
            dict(op="defer", task_id="t", due=2, evidence="x", revision="1"),
            "invalid_revision",
        ),
        (
            dict(op="done", task_id="t", revision=1),
            "evidence_required",
        ),
        (
            dict(op="defer", task_id="t", evidence="x", revision=1),
            "invalid_due",
        ),
        (
            dict(op="done", task_id="t", evidence="x", revision=1),
            "not_found",
        ),
    ]
    for overrides, code in cases:
        kwargs = dict(
            data_dir=root,
            boot=BOOT_A,
            turn=1,
            op="list",
            task_id="",
            title="",
            due=None,
            condition="",
            evidence="",
            revision=None,
        )
        kwargs.update(overrides)
        result = manage(**kwargs)
        assert result["ok"] is False
        assert result["code"] == code
        assert not root.exists()


def test_add_is_idempotent_and_changed_payload_conflicts(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    first = manage(
        root,
        BOOT_A,
        5,
        op="add",
        task_id="build-campus",
        title="建学院",
        due=12,
        condition="三座学院落地",
        evidence="初始登记",
    )
    assert first["ok"] is True
    assert first["created"] is True
    assert first["idempotent"] is False
    task = first["task"]
    assert task["revision"] == 1
    assert task["due"] == 12
    assert task["created_turn"] == 5
    assert task["status"] == "open"

    retry = manage(
        root,
        BOOT_A,
        8,
        op="add",
        task_id="build-campus",
        title="建学院",
        due=12,
        condition="三座学院落地",
        evidence="初始登记",
    )
    assert retry["ok"] is True
    assert retry["created"] is False
    assert retry["idempotent"] is True
    assert retry["task"] == task
    assert manage(root, BOOT_A, 8, op="history", task_id="build-campus")["count"] == 1

    conflict = manage(
        root,
        BOOT_A,
        8,
        op="add",
        task_id="build-campus",
        title="建学院",
        due=13,
        condition="三座学院落地",
        evidence="初始登记",
    )
    assert conflict["ok"] is False
    assert conflict["code"] == "add_conflict"
    assert conflict["current_revision"] == 1
    assert conflict["task"] == task
    assert manage(root, BOOT_A, 8, op="history", task_id="build-campus")["count"] == 1

    deferred = manage(
        root,
        BOOT_A,
        8,
        op="defer",
        task_id="build-campus",
        due=15,
        evidence="等生产力",
        revision=1,
    )
    assert deferred["ok"] is True
    assert deferred["task"]["due"] == 15
    assert deferred["task"]["revision"] == 2

    old_add_retry = manage(
        root,
        BOOT_A,
        9,
        op="add",
        task_id="build-campus",
        title="建学院",
        due=12,
        condition="三座学院落地",
        evidence="初始登记",
    )
    assert old_add_retry["ok"] is True
    assert old_add_retry["idempotent"] is True
    assert old_add_retry["task"] == deferred["task"]
    assert manage(root, BOOT_A, 9, op="history", task_id="build-campus")["count"] == 2


def test_cas_evidence_and_lifecycle_summary(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    for task_id, title, due in [
        ("alpha", "A任务", 10),
        ("beta", "B任务", 7),
        ("gamma", "C任务", 8),
    ]:
        assert manage(
            root, BOOT_A, 5, op="add", task_id=task_id, title=title, due=due
        )["ok"]

    missing_evidence = manage(
        root, BOOT_A, 6, op="defer", task_id="beta", due=9, evidence="  ", revision=1
    )
    assert missing_evidence["code"] == "evidence_required"
    missing_revision = manage(
        root, BOOT_A, 6, op="defer", task_id="beta", due=9, evidence="等人口"
    )
    assert missing_revision["code"] == "revision_conflict"
    assert missing_revision["current_revision"] == 1
    stale = manage(
        root, BOOT_A, 6, op="defer", task_id="beta", due=9, evidence="等人口", revision=99
    )
    assert stale["code"] == "revision_conflict"
    missing_due = manage(
        root, BOOT_A, 6, op="defer", task_id="beta", evidence="等人口", revision=1
    )
    assert missing_due["code"] == "invalid_due"
    missing_done_evidence = manage(
        root, BOOT_A, 6, op="done", task_id="beta", revision=1
    )
    assert missing_done_evidence["code"] == "evidence_required"
    beta_history = manage(root, BOOT_A, 6, op="history", task_id="beta")
    assert beta_history["count"] == 1
    assert beta_history["task"]["revision"] == 1

    moved = manage(
        root,
        BOOT_A,
        6,
        op="defer",
        task_id="beta",
        due=9,
        evidence="等人口到 9 回合",
        revision=1,
    )
    assert moved["ok"] is True
    assert moved["previous_due"] == 7
    assert moved["task"]["due"] == 9
    assert moved["task"]["revision"] == 2
    assert moved["task"]["status"] == "open"

    cancelled = manage(
        root, BOOT_A, 7, op="cancel", task_id="gamma", evidence="放弃该支线", revision=1
    )
    assert cancelled["ok"] is True
    assert cancelled["task"]["status"] == "cancelled"
    assert cancelled["task"]["cancelled_turn"] == 7
    assert cancelled["task"]["revision"] == 2

    at_seven = manage(root, BOOT_A, 7)
    assert at_seven["summary"] == {
        "total": 3,
        "open": 2,
        "done": 0,
        "cancelled": 1,
        "overdue": 0,
        "due_now": 0,
        "due_total": 0,
        "upcoming": 2,
        "overdue_task_ids": [],
        "due_now_task_ids": [],
        "done_on_time": 0,
        "done_late": 0,
        "execution_rate": 0.0,
        "execution_rate_percent": 0.0,
        "completion_rate": 0.0,
        "on_time_rate": 0.0,
    }

    at_nine = manage(root, BOOT_A, 9)
    assert at_nine["summary"]["due_now"] == 1
    assert at_nine["summary"]["due_now_task_ids"] == ["beta"]
    assert at_nine["summary"]["overdue"] == 0

    done_a = manage(
        root,
        BOOT_A,
        9,
        op="done",
        task_id="alpha",
        evidence="三座学院已落成",
        revision=1,
    )
    assert done_a["ok"] is True
    assert done_a["task"]["status"] == "done"
    assert done_a["task"]["completed_turn"] == 9
    assert done_a["task"]["revision"] == 2

    at_ten = manage(root, BOOT_A, 10)
    assert at_ten["summary"]["overdue"] == 1
    assert at_ten["summary"]["overdue_task_ids"] == ["beta"]
    assert at_ten["summary"]["done_on_time"] == 1

    done_b = manage(
        root, BOOT_A, 10, op="done", task_id="beta", evidence="第10回合完成", revision=2
    )
    assert done_b["ok"] is True
    assert done_b["task"]["completed_turn"] == 10
    assert done_b["task"]["revision"] == 3

    final = manage(root, BOOT_A, 10)
    assert final["summary"]["total"] == 3
    assert final["summary"]["open"] == 0
    assert final["summary"]["done"] == 2
    assert final["summary"]["cancelled"] == 1
    assert final["summary"]["overdue"] == 0
    assert final["summary"]["due_now"] == 0
    assert final["summary"]["done_on_time"] == 1
    assert final["summary"]["done_late"] == 1
    assert final["summary"]["execution_rate"] == 1.0
    assert final["summary"]["completion_rate"] == 0.6667
    assert final["summary"]["on_time_rate"] == 0.5

    stale_done = manage(
        root, BOOT_A, 10, op="done", task_id="alpha", evidence="重复回执", revision=1
    )
    assert stale_done["code"] == "revision_conflict"
    assert stale_done["current_revision"] == 2
    assert stale_done["task"]["status"] == "done"
    assert manage(root, BOOT_A, 10, op="history", task_id="alpha")["count"] == 2

    closed = manage(
        root, BOOT_A, 10, op="done", task_id="alpha", evidence="再次完成", revision=2
    )
    assert closed["code"] == "already_closed"
    assert manage(root, BOOT_A, 10, op="history", task_id="alpha")["count"] == 2

    no_revision = manage(
        root, BOOT_A, 10, op="cancel", task_id="alpha", evidence="无 revision"
    )
    assert no_revision["code"] == "revision_conflict"
    assert no_revision["current_revision"] == 2

    missing_task = manage(
        root, BOOT_A, 10, op="done", task_id="ghost", evidence="x", revision=1
    )
    assert missing_task["code"] == "not_found"


def test_due_is_absolute_across_defer_and_summary(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    assert manage(
        root, BOOT_A, 5, op="add", task_id="due-test", title="绝对回合", due=10
    )["ok"]
    assert manage(
        root,
        BOOT_A,
        6,
        op="defer",
        task_id="due-test",
        due=12,
        evidence="改到绝对回合 12",
        revision=1,
    )["ok"]

    at_ten = manage(root, BOOT_A, 10)
    assert at_ten["tasks"][0]["due"] == 12
    assert at_ten["summary"]["due_now"] == 0
    assert at_ten["summary"]["overdue"] == 0
    assert at_ten["summary"]["upcoming"] == 1

    at_twelve = manage(root, BOOT_A, 12)
    assert at_twelve["summary"]["due_now"] == 1
    assert at_twelve["summary"]["overdue"] == 0

    at_thirteen = manage(root, BOOT_A, 13)
    assert at_thirteen["summary"]["due_now"] == 0
    assert at_thirteen["summary"]["overdue"] == 1
    assert at_thirteen["summary"]["overdue_task_ids"] == ["due-test"]


def test_rollback_hides_future_and_preserves_old_events(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    assert manage(
        root,
        BOOT_A,
        10,
        op="add",
        task_id="task-A",
        title="A",
        due=20,
        condition="条件A",
        evidence="初始A",
    )["ok"]
    assert manage(
        root, BOOT_A, 11, op="add", task_id="task-B", title="B", due=12
    )["ok"]
    assert manage(
        root, BOOT_A, 12, op="done", task_id="task-A", evidence="A完成", revision=1
    )["ok"]
    assert manage(
        root,
        BOOT_A,
        13,
        op="defer",
        task_id="task-B",
        due=15,
        evidence="B推后",
        revision=1,
    )["ok"]

    at_ten = manage(root, BOOT_A, 10)
    assert set(_by_id(at_ten)) == {"task-A"}
    assert at_ten["tasks"][0]["revision"] == 1
    assert at_ten["summary"]["done"] == 0

    at_twelve = manage(root, BOOT_A, 12)
    twelve_tasks = _by_id(at_twelve)
    assert twelve_tasks["task-A"]["status"] == "done"
    assert twelve_tasks["task-B"]["due"] == 12
    assert twelve_tasks["task-B"]["revision"] == 1
    assert at_twelve["summary"]["due_now_task_ids"] == ["task-B"]

    prefix_history = manage(root, BOOT_A, 11, op="history", task_id="task-A")
    assert [event["op"] for event in prefix_history["events"]] == ["add"]
    assert _readonly_counts(_db(root)) == (1, 1, 4)

    # 回到第 11 回合后做一次真实变更：应切到新分支，而不是覆盖旧时间线。
    rolled = manage(
        root,
        BOOT_A,
        11,
        op="defer",
        task_id="task-A",
        due=25,
        evidence="回档后改期",
        revision=1,
    )
    assert rolled["ok"] is True
    assert rolled["revision"] == 2
    assert rolled["previous_due"] == 20
    assert rolled["task"]["due"] == 25
    assert rolled["task"]["updated_turn"] == 11

    assert _readonly_counts(_db(root)) == (1, 2, 5)
    raw = sqlite3.connect(_db(root).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        ops = [row[0] for row in raw.execute("SELECT op FROM events ORDER BY seq")]
    finally:
        raw.close()
    assert ops == ["add", "add", "done", "defer", "defer"]

    rolled_ten = manage(root, BOOT_A, 10)
    assert set(_by_id(rolled_ten)) == {"task-A"}
    assert rolled_ten["tasks"][0]["due"] == 20
    assert rolled_ten["tasks"][0]["revision"] == 1

    rolled_eleven = _by_id(manage(root, BOOT_A, 11))
    assert rolled_eleven["task-A"]["status"] == "open"
    assert rolled_eleven["task-A"]["revision"] == 2
    assert rolled_eleven["task-A"]["due"] == 25
    assert rolled_eleven["task-B"]["revision"] == 1
    assert rolled_eleven["task-B"]["due"] == 12

    rolled_twelve = manage(root, BOOT_A, 12)
    assert _by_id(rolled_twelve)["task-A"]["status"] == "open"
    assert rolled_twelve["summary"]["done"] == 0
    assert rolled_twelve["summary"]["due_now"] == 1
    assert rolled_twelve["summary"]["overdue"] == 0

    rolled_fifteen = manage(root, BOOT_A, 15)
    assert rolled_fifteen["summary"]["overdue"] == 1
    assert rolled_fifteen["summary"]["overdue_task_ids"] == ["task-B"]

    history_a = manage(root, BOOT_A, 12, op="history", task_id="task-A")
    assert [event["op"] for event in history_a["events"]] == ["add", "defer"]
    assert history_a["events"][-1]["evidence"] == "回档后改期"
    history_b = manage(root, BOOT_A, 15, op="history", task_id="task-B")
    assert [event["op"] for event in history_b["events"]] == ["add"]
    assert manage(root, BOOT_A, 15, op="history")["count"] == 3

    # 回退回合上的失败 CAS 不得留下新分支或改变当前视图。
    failed_rollback_write = manage(
        root,
        BOOT_A,
        10,
        op="defer",
        task_id="task-A",
        due=30,
        evidence="stale",
        revision=99,
    )
    assert failed_rollback_write["code"] == "revision_conflict"
    assert failed_rollback_write["current_revision"] == 1
    assert _readonly_counts(_db(root)) == (1, 2, 5)
    assert _by_id(manage(root, BOOT_A, 12))["task-A"]["due"] == 25

    # 再回退到所有事件之前，形成嵌套分支；更早的旧历史仍保留在库中。
    earlier = manage(
        root, BOOT_A, 9, op="add", task_id="task-C", title="C", due=11
    )
    assert earlier["ok"] is True
    assert _readonly_counts(_db(root)) == (1, 3, 6)

    newest = manage(root, BOOT_A, 12)
    assert set(_by_id(newest)) == {"task-C"}
    assert newest["summary"]["overdue"] == 1
    assert newest["summary"]["overdue_task_ids"] == ["task-C"]
    assert manage(root, BOOT_A, 12, op="history")["count"] == 1
    hidden_a = manage(root, BOOT_A, 12, op="history", task_id="task-A")
    assert hidden_a["events"] == []
    assert hidden_a["task"] is None


def test_cross_boot_isolation(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    assert manage(
        root, BOOT_A, 5, op="add", task_id="shared", title="A局", due=8
    )["ok"]
    assert manage(
        root, BOOT_B, 5, op="add", task_id="shared", title="B局", due=12
    )["ok"]

    a_list = manage(root, BOOT_A, 5)
    b_list = manage(root, BOOT_B, 5)
    assert a_list["tasks"][0]["title"] == "A局"
    assert b_list["tasks"][0]["title"] == "B局"
    assert a_list["summary"]["upcoming"] == 1
    assert b_list["summary"]["upcoming"] == 1

    assert manage(
        root,
        BOOT_A,
        6,
        op="defer",
        task_id="shared",
        due=9,
        evidence="A局改期",
        revision=1,
    )["ok"]
    b_after_a = manage(root, BOOT_B, 6, op="history", task_id="shared")
    assert b_after_a["task"]["revision"] == 1
    assert b_after_a["task"]["due"] == 12

    assert manage(
        root, BOOT_B, 7, op="done", task_id="shared", evidence="B局完成", revision=1
    )["ok"]
    a_after_b = manage(root, BOOT_A, 7)
    assert a_after_b["tasks"][0]["status"] == "open"
    assert a_after_b["tasks"][0]["due"] == 9
    assert a_after_b["tasks"][0]["revision"] == 2

    stale_a = manage(
        root, BOOT_A, 7, op="done", task_id="shared", evidence="迟到回执", revision=1
    )
    assert stale_a["code"] == "revision_conflict"
    assert stale_a["current_revision"] == 2

    empty_c = manage(root, BOOT_C, 7)
    assert empty_c["ok"] is True
    assert empty_c["tasks"] == []
    assert _readonly_counts(_db(root)) == (2, 2, 4)


def test_read_operations_do_not_modify_existing_database(tmp_path: Path) -> None:
    root = tmp_path / "ledger"
    assert manage(
        root, BOOT_A, 5, op="add", task_id="readonly", title="只读验证", due=10
    )["ok"]
    db_path = _db(root)
    before = db_path.read_bytes()
    entries_before = sorted(path.name for path in root.iterdir())

    calls = [
        manage(root, BOOT_A, 5),
        manage(root, BOOT_A, 4),
        manage(root, BOOT_A, 10, op="history"),
        manage(root, BOOT_B, 5),
        manage(root, BOOT_B, 5, op="history"),
        manage(root, BOOT_C, 99, op="history", task_id="readonly"),
    ]
    assert all(result["ok"] is True for result in calls)
    assert db_path.read_bytes() == before
    assert sorted(path.name for path in root.iterdir()) == entries_before
    assert _readonly_counts(db_path) == (1, 1, 1)


def test_concurrent_add_idempotency_and_cas_retry(tmp_path: Path) -> None:
    root = tmp_path / "concurrent"
    add_barrier = threading.Barrier(2)
    add_results: list[dict] = []

    def add_worker() -> None:
        add_barrier.wait(timeout=5)
        add_results.append(
            manage(
                root,
                BOOT_A,
                5,
                op="add",
                task_id="race",
                title="并发任务",
                due=10,
                condition="并发登记",
                evidence="初始",
            )
        )

    threads = [threading.Thread(target=add_worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert all(not thread.is_alive() for thread in threads)
    assert len(add_results) == 2
    assert all(result["ok"] for result in add_results)
    assert sorted(result["created"] for result in add_results) == [False, True]
    assert all(result["task"]["revision"] == 1 for result in add_results)
    assert manage(root, BOOT_A, 5, op="history", task_id="race")["count"] == 1

    defer_barrier = threading.Barrier(2)
    defer_results: list[dict] = []

    def defer_worker(worker: int) -> None:
        defer_barrier.wait(timeout=5)
        defer_results.append(
            manage(
                root,
                BOOT_A,
                6,
                op="defer",
                task_id="race",
                due=20 + worker,
                evidence=f"worker-{worker} 改期",
                revision=1,
            )
        )

    threads = [
        threading.Thread(target=defer_worker, args=(worker,)) for worker in (0, 1)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert all(not thread.is_alive() for thread in threads)
    assert len(defer_results) == 2

    winners = [result for result in defer_results if result["ok"]]
    conflicts = [result for result in defer_results if not result["ok"]]
    assert len(winners) == 1
    assert len(conflicts) == 1
    winner = winners[0]
    conflict = conflicts[0]
    assert winner["revision"] == 2
    assert conflict["code"] == "revision_conflict"
    assert conflict["current_revision"] == 2
    assert conflict["task"]["revision"] == 2
    assert conflict["task"]["due"] == winner["task"]["due"]
    history = manage(root, BOOT_A, 6, op="history", task_id="race")
    assert history["count"] == 2
    assert [event["op"] for event in history["events"]] == ["add", "defer"]

    winning_evidence = winner["task"]["evidence"]
    losing_due = 20 if winning_evidence.startswith("worker-1") else 21
    losing_evidence = (
        "worker-1 改期" if winning_evidence.startswith("worker-0") else "worker-0 改期"
    )
    retried = manage(
        root,
        BOOT_A,
        6,
        op="defer",
        task_id="race",
        due=losing_due,
        evidence=losing_evidence,
        revision=1,
    )
    assert retried["code"] == "revision_conflict"
    assert manage(root, BOOT_A, 6, op="history", task_id="race")["count"] == 2

    finished = manage(
        root, BOOT_A, 7, op="done", task_id="race", evidence="CAS 后完成", revision=2
    )
    assert finished["ok"] is True
    assert finished["revision"] == 3
    assert finished["task"]["status"] == "done"
    assert manage(root, BOOT_A, 7, op="history", task_id="race")["count"] == 3
