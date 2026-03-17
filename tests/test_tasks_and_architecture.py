"""Tests for task store and architecture diagram."""

import time


def test_create_and_list_tasks(db):
    db.task_insert("t1", "Do something", "Plan here.", "pending")
    db.commit()
    rows = db.task_list(status="pending", limit=10)
    assert any(r[0] == "t1" for r in rows)


def test_get_task(db):
    db.task_insert("t2", "Desc", "Plan summary.", "pending")
    db.commit()
    row = db.task_get("t2")
    assert row is not None
    description, plan_summary, status, created_at, updated_at = row
    assert description == "Desc"
    assert plan_summary == "Plan summary."
    assert status == "pending"


def test_update_task_status(db):
    db.task_insert("t3", "D", "P", "pending")
    db.commit()
    ok = db.task_update_status("t3", "in_progress")
    db.commit()
    assert ok is True
    row = db.task_get("t3")
    assert row[2] == "in_progress"


def test_architecture_diagram_roundtrip(db):
    content = "# Overview\n\nThis is the architecture."
    updated_at = db.architecture_diagram_set(content)
    db.commit()
    assert updated_at > 0
    row = db.architecture_diagram_get()
    assert row is not None
    stored, ts = row
    assert stored == content
    assert ts == updated_at
