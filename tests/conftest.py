"""
Pytest fixtures for MCP validation tests.

Provides a temp DB and an indexed repo (pravetz itself) so tools can be
tested against real chunks, symbols, and call graph.
Mocks sentence-transformers embeddings so no model is loaded (no network).
"""

import os
import sys
from pathlib import Path

import pytest

# Ensure project root is on path when running tests (e.g. pytest tests/)
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from db.index_db import IndexDB
from indexing.runner import run_index


@pytest.fixture(autouse=True)
def mock_embeddings(monkeypatch):
    """Avoid loading sentence-transformers in tests. All chunks get same fake vector.
    Patches every module that imports from data.embeddings (they keep their own reference).
    """
    import importlib
    dim = 384
    fake_vec = [0.1] * dim
    fake_encode = lambda _: fake_vec.copy()
    fake_encode_many = lambda texts: [fake_vec.copy() for _ in texts]
    for mod_name in ("data.embeddings", "data.code_semantic_search", "data.doc_store"):
        mod = importlib.import_module(mod_name)
        monkeypatch.setattr(mod, "encode", fake_encode)
        monkeypatch.setattr(mod, "encode_many", fake_encode_many)


@pytest.fixture
def temp_db(tmp_path):
    """A temporary SQLite database path; DB is created when IndexDB is instantiated."""
    db_path = tmp_path / "test_index.sqlite"
    yield str(db_path)


@pytest.fixture
def db(temp_db):
    """Open IndexDB on a temp path. Caller should not close (fixture scope is function)."""
    index_db = IndexDB(temp_db)
    yield index_db
    index_db.close()


@pytest.fixture
def repo_root():
    """Path to the pravetz repo root (this project)."""
    return _ROOT


@pytest.fixture
def indexed_db(db, repo_root):
    """
    IndexDB with pravetz repo already indexed.
    Use for tests that need search_code, lookup_symbol, call graph, etc.
    """
    run_index(str(repo_root), db, db_path="")
    yield db
