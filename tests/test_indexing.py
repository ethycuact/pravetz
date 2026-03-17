"""Tests for indexing: run_index, force_reindex, purge."""

from pathlib import Path

import pytest

from db.index_db import IndexDB
from indexing.runner import run_index


def test_run_index_completes_and_updates_db(db, repo_root):
    result = run_index(str(repo_root), db, db_path="")
    assert result.scanned >= 1
    assert result.updated >= 1
    assert result.repo == Path(repo_root).resolve()

    # DB has files and chunks
    n_files = db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    n_chunks = db.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    assert n_files >= 1
    assert n_chunks >= 1

    # Lexical index populated
    n_lex = db.conn.execute("SELECT COUNT(*) FROM lex_docs").fetchone()[0]
    assert n_lex == n_chunks


def test_run_index_skips_unchanged_on_second_run(db, repo_root):
    r1 = run_index(str(repo_root), db, db_path="")
    r2 = run_index(str(repo_root), db, db_path="")
    assert r1.updated >= 1
    assert r2.updated == 0
    assert r2.scanned == r1.scanned


def test_force_reindex_updates_only_target(db, repo_root):
    run_index(str(repo_root), db, db_path="")
    # Force one file (e.g. server.py)
    target = Path(repo_root) / "server.py"
    if not target.exists():
        pytest.skip("server.py not found")
    rel = "server.py"
    result = run_index(
        str(repo_root), db, db_path="", force_paths={rel}
    )
    assert result.updated >= 1


def test_purge_removes_orphaned_file(db, repo_root):
    run_index(str(repo_root), db, db_path="")
    paths_before = {r[0] for r in db.conn.execute("SELECT path FROM files").fetchall()}
    one_path = next(iter(paths_before))
    known = paths_before - {one_path}
    purged = db.purge_orphaned_files(known)
    db.commit()
    assert purged == 1
    paths_after = {r[0] for r in db.conn.execute("SELECT path FROM files").fetchall()}
    assert one_path not in paths_after
    assert paths_after == known
