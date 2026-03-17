"""Tests for call-graph tools: find_usages, get_callers, get_callees."""

def test_find_usages_returns_call_sites(indexed_db):
    rows = indexed_db.conn.execute(
        "SELECT caller_path, line, kind FROM usages WHERE callee_name = ? ORDER BY caller_path, line LIMIT 20",
        ("run_index",),
    ).fetchall()
    # server.py and possibly main.py call run_index
    assert len(rows) >= 1
    paths = {r[0] for r in rows}
    assert any("server" in p or "main" in p for p in paths)


def test_get_callers_distinct_symbols(indexed_db):
    # Get chunk_id for each caller of run_index, then symbol for that chunk
    rows = indexed_db.conn.execute(
        "SELECT DISTINCT c.symbol, c.path FROM usages u "
        "JOIN chunks c ON c.chunk_id = u.caller_chunk_id "
        "WHERE u.callee_name = ? AND c.symbol IS NOT NULL",
        ("run_index",),
    ).fetchall()
    assert len(rows) >= 1


def test_get_callees_for_symbol(indexed_db):
    # Find a chunk that has symbol (e.g. the function that contains index_repo tool)
    row = indexed_db.conn.execute(
        "SELECT chunk_id, path, start_line, end_line FROM chunks WHERE symbol IS NOT NULL LIMIT 1"
    ).fetchone()
    assert row
    chunk_id, path, start, end = row
    callees = indexed_db.conn.execute(
        "SELECT callee_name, kind, line FROM usages WHERE caller_chunk_id = ? ORDER BY line",
        (chunk_id,),
    ).fetchall()
    # May be empty if that symbol doesn't call anything; just check shape
    for callee_name, kind, line in callees:
        assert callee_name and kind and line >= 1
