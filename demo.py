import sqlite3

from data.lexical_search import bm25_search
from db.index_db import IndexDB


def show_chunk(db: IndexDB, chunk_id: str):
    row = db.conn.execute(
        "SELECT path, start_line, end_line, kind, symbol, text FROM chunks WHERE chunk_id=?",
        (chunk_id,),
    ).fetchone()
    if not row:
        return
    path, s, e, kind, symbol, text = row
    header = f"{path}:{s}-{e} [{kind}]"
    if symbol:
        header += f" symbol={symbol}"
    print("=" * len(header))
    print(header)
    print("=" * len(header))
    print(text[:1200])
    if len(text) > 1200:
        print("... (truncated)")
    print()

def main():
    db = IndexDB("code_index.sqlite")

    q = "where do we validate percent discount and raise ValueError"
    hits = bm25_search(db, q, k=8)

    print(f"Query: {q}\nTop hits:")
    for chunk_id, score in hits:
        print(f"  {chunk_id[:12]}... score={score:.4f}")

    print("\n\nShowing top 3 chunks:\n")
    for chunk_id, _ in hits[:3]:
        show_chunk(db, chunk_id)

    db.close()

if __name__ == "__main__":
    main()