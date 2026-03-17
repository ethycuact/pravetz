"""Tests for code search and navigation: search_code (BM25), search_code_semantic, get_chunk, list_files, get_file_chunks, lookup_symbol."""

from data.code_semantic_search import semantic_code_search
from data.lexical_search import bm25_search


def test_search_code_returns_hits(indexed_db):
    hits = bm25_search(indexed_db, "BM25 lexical search", k=5)
    assert len(hits) >= 1
    chunk_ids = [cid for cid, _ in hits]
    assert all(len(cid) >= 12 for cid in chunk_ids)


def test_search_code_hit_contains_expected_path(indexed_db):
    # Query that should match data/lexical_search.py
    hits = bm25_search(indexed_db, "bm25_search", k=10)
    paths = set()
    for chunk_id, _ in hits:
        row = indexed_db.conn.execute(
            "SELECT path FROM chunks WHERE chunk_id=?", (chunk_id,)
        ).fetchone()
        if row:
            paths.add(row[0])
    assert any("lexical_search" in p for p in paths)


def test_get_chunk_by_id(indexed_db):
    hits = bm25_search(indexed_db, "run_index", k=1)
    assert hits
    chunk_id, _ = hits[0]
    row = indexed_db.conn.execute(
        "SELECT chunk_id, path, start_line, end_line, kind, symbol, text FROM chunks WHERE chunk_id=?",
        (chunk_id,),
    ).fetchone()
    assert row is not None
    cid, path, start, end, kind, symbol, text = row
    assert len(text) >= 1
    assert start <= end


def test_get_chunk_by_prefix(indexed_db):
    hits = bm25_search(indexed_db, "IndexDB", k=1)
    assert hits
    full_id, _ = hits[0]
    prefix = full_id[:16]
    row = indexed_db.conn.execute(
        "SELECT chunk_id FROM chunks WHERE chunk_id LIKE ?",
        (prefix + "%",),
    ).fetchone()
    assert row is not None
    assert row[0] == full_id


def test_list_files_returns_indexed_paths(indexed_db):
    rows = indexed_db.conn.execute(
        "SELECT f.path, f.size, COUNT(c.chunk_id) FROM files f "
        "LEFT JOIN chunks c ON c.path = f.path GROUP BY f.path ORDER BY f.path"
    ).fetchall()
    assert len(rows) >= 1
    for path, size, n_chunks in rows:
        assert path
        assert n_chunks >= 0


def test_get_file_chunks_returns_chunk_list(indexed_db):
    path_row = indexed_db.conn.execute("SELECT path FROM chunks LIMIT 1").fetchone()
    assert path_row
    path = path_row[0]
    rows = indexed_db.conn.execute(
        "SELECT chunk_id, start_line, end_line, kind, symbol FROM chunks WHERE path=? ORDER BY start_line",
        (path,),
    ).fetchall()
    assert len(rows) >= 1
    for chunk_id, start, end, kind, symbol in rows:
        assert chunk_id and start <= end and kind


def test_lookup_symbol_finds_function(indexed_db):
    rows = indexed_db.conn.execute(
        "SELECT name, kind, path, line, signature FROM symbols WHERE name = ? OR name LIKE ? "
        "ORDER BY CASE WHEN name=? THEN 0 ELSE 1 END LIMIT 20",
        ("run_index", "run_index%", "run_index"),
    ).fetchall()
    assert len(rows) >= 1
    name, kind, path, line, sig = rows[0]
    assert name == "run_index"
    assert kind in ("function", "method")


def test_lookup_symbol_prefix_match(indexed_db):
    rows = indexed_db.conn.execute(
        "SELECT name FROM symbols WHERE name LIKE ? ORDER BY name LIMIT 5",
        ("bm25%",),
    ).fetchall()
    assert any(r[0] == "bm25_search" for r in rows)


def test_search_code_semantic_returns_hits(indexed_db):
    """Semantic code search returns chunks (embeddings are mocked in indexed_db fixture)."""
    hits = semantic_code_search(indexed_db, "where we validate or search code", k=5)
    assert len(hits) >= 1
    for chunk_id, score in hits:
        assert len(chunk_id) >= 12
        assert isinstance(score, (int, float))
