import sqlite3
import time
from typing import Optional

from data.records import CallRef, Chunk, FileRecord, Symbol
from indexing.utils import tokenize_for_lexical

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY,
  sha256 TEXT NOT NULL,
  mtime REAL NOT NULL,
  size INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
  chunk_id TEXT PRIMARY KEY,
  path TEXT NOT NULL,
  start_line INTEGER NOT NULL,
  end_line INTEGER NOT NULL,
  kind TEXT NOT NULL,
  symbol TEXT,
  text TEXT NOT NULL,
  content_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path);
CREATE INDEX IF NOT EXISTS idx_chunks_symbol ON chunks(symbol);

CREATE TABLE IF NOT EXISTS symbols (
  symbol_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL,
  path TEXT NOT NULL,
  line INTEGER NOT NULL,
  signature TEXT NOT NULL,
  doc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_symbols_path ON symbols(path);

-- Lexical index tables (BM25-ish)
CREATE TABLE IF NOT EXISTS lex_docs (
  doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
  chunk_id TEXT NOT NULL UNIQUE,
  path TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lex_terms (
  term TEXT NOT NULL,
  doc_id INTEGER NOT NULL,
  tf INTEGER NOT NULL,
  PRIMARY KEY (term, doc_id)
);

CREATE INDEX IF NOT EXISTS idx_lex_terms_term ON lex_terms(term);

-- Code chunk embeddings for semantic search (same model as doc store)
CREATE TABLE IF NOT EXISTS chunk_embeddings (
  chunk_id TEXT PRIMARY KEY,
  embedding BLOB NOT NULL
);

-- Call-graph / usage index
CREATE TABLE IF NOT EXISTS usages (
  usage_id        TEXT PRIMARY KEY,
  callee_name     TEXT NOT NULL,
  caller_path     TEXT NOT NULL,
  caller_chunk_id TEXT NOT NULL,
  line            INTEGER NOT NULL,
  kind            TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_usages_callee       ON usages(callee_name);
CREATE INDEX IF NOT EXISTS idx_usages_caller_path  ON usages(caller_path);
CREATE INDEX IF NOT EXISTS idx_usages_caller_chunk ON usages(caller_chunk_id);

-- Stored documentation (third-party APIs, libs, etc.) — vector search
CREATE TABLE IF NOT EXISTS doc_sources (
  source_id   TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  url         TEXT,
  version     TEXT,
  indexed_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_chunks (
  chunk_id    TEXT PRIMARY KEY,
  source_id   TEXT NOT NULL,
  title       TEXT,
  text        TEXT NOT NULL,
  embedding   BLOB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_doc_chunks_source ON doc_chunks(source_id);

-- Task store for planner/executor handoff (multi-agent, multi-session)
CREATE TABLE IF NOT EXISTS tasks (
  task_id     TEXT PRIMARY KEY,
  description TEXT NOT NULL,
  plan_summary TEXT NOT NULL,
  status      TEXT NOT NULL,
  created_at  REAL NOT NULL,
  updated_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);

-- Architecture diagram: single document for planner (full text, no chunking)
CREATE TABLE IF NOT EXISTS architecture_diagram (
  id TEXT PRIMARY KEY CHECK (id = 'default'),
  content TEXT NOT NULL,
  updated_at REAL NOT NULL
);
"""

class IndexDB:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path)
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA_SQL)

    def close(self):
        self.conn.close()

    def upsert_file(self, fr: FileRecord):
        self.conn.execute(
            "INSERT INTO files(path, sha256, mtime, size) VALUES(?,?,?,?) "
            "ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256, mtime=excluded.mtime, size=excluded.size",
            (fr.path, fr.sha256, fr.mtime, fr.size),
        )

    def file_hash(self, path: str) -> Optional[str]:
        row = self.conn.execute("SELECT sha256 FROM files WHERE path=?", (path,)).fetchone()
        return row[0] if row else None

    def replace_file_artifacts(self, path: str, chunks: list[Chunk], symbols: list[Symbol]):
        # Remove previous chunks/symbols for file, then insert fresh
        self.conn.execute(
            "DELETE FROM chunk_embeddings WHERE chunk_id IN (SELECT chunk_id FROM chunks WHERE path=?)",
            (path,),
        )
        self.conn.execute("DELETE FROM chunks WHERE path=?", (path,))
        self.conn.execute("DELETE FROM symbols WHERE path=?", (path,))
        # Also remove lexical doc entries for its chunks
        # (We’ll re-add below)
        self.conn.execute("DELETE FROM lex_docs WHERE path=?", (path,))

        self.conn.executemany(
            "INSERT INTO chunks(chunk_id, path, start_line, end_line, kind, symbol, text, content_hash) "
            "VALUES(?,?,?,?,?,?,?,?)",
            [(c.chunk_id, c.path, c.start_line, c.end_line, c.kind, c.symbol, c.text, c.content_hash) for c in chunks],
        )

        self.conn.executemany(
            "INSERT INTO symbols(symbol_id, name, kind, path, line, signature, doc) VALUES(?,?,?,?,?,?,?)",
            [(s.symbol_id, s.name, s.kind, s.path, s.line, s.signature, s.doc) for s in symbols],
        )

    def rebuild_lex_for_chunks(self, chunks: list[Chunk]):
        # Insert into lex_docs, then lex_terms
        for c in chunks:
            cur = self.conn.execute(
                "INSERT INTO lex_docs(chunk_id, path) VALUES(?, ?) "
                "ON CONFLICT(chunk_id) DO UPDATE SET path=excluded.path",
                (c.chunk_id, c.path),
            )
            # Need doc_id
            row = self.conn.execute("SELECT doc_id FROM lex_docs WHERE chunk_id=?", (c.chunk_id,)).fetchone()
            doc_id = int(row[0])

            tokens = tokenize_for_lexical(c.text)
            tf_map: dict[str, int] = {}
            for t in tokens:
                tf_map[t] = tf_map.get(t, 0) + 1

            # remove existing term rows for doc
            self.conn.execute("DELETE FROM lex_terms WHERE doc_id=?", (doc_id,))
            self.conn.executemany(
                "INSERT INTO lex_terms(term, doc_id, tf) VALUES(?,?,?)",
                [(term, doc_id, tf) for term, tf in tf_map.items()],
            )

    def chunk_embeddings_insert(self, rows: list[tuple[str, bytes]]) -> None:
        """Insert (chunk_id, embedding_blob) for semantic code search."""
        if not rows:
            return
        self.conn.executemany(
            "INSERT OR REPLACE INTO chunk_embeddings(chunk_id, embedding) VALUES(?,?)",
            rows,
        )

    def chunk_embeddings_get_all(self) -> list[tuple[str, bytes]]:
        """Return (chunk_id, embedding_blob) for all indexed code chunks."""
        return self.conn.execute(
            "SELECT chunk_id, embedding FROM chunk_embeddings"
        ).fetchall()

    def purge_orphaned_files(self, known_paths: set[str]) -> int:
        """Delete all indexed data for files that are no longer in *known_paths*.

        Returns the number of files purged.
        """
        all_indexed = {r[0] for r in self.conn.execute("SELECT path FROM files").fetchall()}
        orphans = all_indexed - known_paths
        if orphans:
            placeholders = ",".join("?" for _ in orphans)
            self.conn.execute(
                "DELETE FROM chunk_embeddings WHERE chunk_id IN "
                "(SELECT chunk_id FROM chunks WHERE path IN (" + placeholders + "))",
                tuple(orphans),
            )
        for path in orphans:
            self.conn.execute("DELETE FROM files WHERE path=?", (path,))
            self.conn.execute("DELETE FROM chunks WHERE path=?", (path,))
            self.conn.execute("DELETE FROM symbols WHERE path=?", (path,))
            self.conn.execute("DELETE FROM lex_docs WHERE path=?", (path,))
            self.conn.execute("DELETE FROM usages WHERE caller_path=?", (path,))
        return len(orphans)

    def replace_file_usages(self, path: str, refs: list[CallRef]) -> None:
        self.conn.execute("DELETE FROM usages WHERE caller_path=?", (path,))
        self.conn.executemany(
            "INSERT INTO usages(usage_id, callee_name, caller_path, caller_chunk_id, line, kind) "
            "VALUES(?,?,?,?,?,?)",
            [(r.usage_id, r.callee_name, r.caller_path, r.caller_chunk_id, r.line, r.kind)
             for r in refs],
        )

    def doc_replace_source(self, source_id: str, name: str, url: str | None, version: str | None) -> None:
        self.conn.execute(
            "INSERT INTO doc_sources(source_id, name, url, version, indexed_at) "
            "VALUES(?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET "
            "name=excluded.name, url=excluded.url, version=excluded.version, indexed_at=excluded.indexed_at",
            (source_id, name, url or "", version or "", time.time()),
        )

    def doc_get_source_id_by_name(self, name: str) -> str | None:
        row = self.conn.execute("SELECT source_id FROM doc_sources WHERE name=?", (name,)).fetchone()
        return row[0] if row else None

    def doc_delete_source(self, source_id: str) -> int:
        self.conn.execute("DELETE FROM doc_chunks WHERE source_id=?", (source_id,))
        cur = self.conn.execute("DELETE FROM doc_sources WHERE source_id=?", (source_id,))
        return cur.rowcount

    def doc_list_sources(self) -> list[tuple[str, str, str | None, str | None, int]]:
        """Returns (source_id, name, url, version, chunk_count)."""
        return self.conn.execute(
            "SELECT s.source_id, s.name, s.url, s.version, COUNT(c.chunk_id) "
            "FROM doc_sources s LEFT JOIN doc_chunks c ON c.source_id = s.source_id "
            "GROUP BY s.source_id ORDER BY s.name"
        ).fetchall()

    def doc_insert_chunks(self, rows: list[tuple[str, str, str | None, str, bytes]]) -> None:
        """rows: (chunk_id, source_id, title, text, embedding_blob)."""
        self.conn.executemany(
            "INSERT INTO doc_chunks(chunk_id, source_id, title, text, embedding) VALUES(?,?,?,?,?)",
            rows,
        )

    def doc_delete_chunks_for_source(self, source_id: str) -> None:
        self.conn.execute("DELETE FROM doc_chunks WHERE source_id=?", (source_id,))

    def doc_get_all_chunks(self, source_id: str | None = None) -> list[tuple[str, str, str | None, str, bytes]]:
        """Returns (chunk_id, source_id, title, text, embedding_blob). If source_id given, filter."""
        if source_id:
            return self.conn.execute(
                "SELECT chunk_id, source_id, title, text, embedding FROM doc_chunks WHERE source_id=?",
                (source_id,),
            ).fetchall()
        return self.conn.execute(
            "SELECT chunk_id, source_id, title, text, embedding FROM doc_chunks"
        ).fetchall()

    # -------------------------------------------------------------------------
    # Task store (planner/executor handoff)
    # -------------------------------------------------------------------------

    def task_insert(self, task_id: str, description: str, plan_summary: str, status: str) -> None:
        now = time.time()
        self.conn.execute(
            "INSERT INTO tasks(task_id, description, plan_summary, status, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (task_id, description, plan_summary, status, now, now),
        )

    def task_get(self, task_id: str) -> Optional[tuple[str, str, str, float, float]]:
        """Returns (description, plan_summary, status, created_at, updated_at) or None."""
        row = self.conn.execute(
            "SELECT description, plan_summary, status, created_at, updated_at FROM tasks WHERE task_id=?",
            (task_id,),
        ).fetchone()
        return row if row else None

    def task_list(
        self,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> list[tuple[str, str, str, float, float]]:
        """Returns list of (task_id, description, status, created_at, updated_at)."""
        if status:
            return self.conn.execute(
                "SELECT task_id, description, status, created_at, updated_at FROM tasks WHERE status=? "
                "ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        return self.conn.execute(
            "SELECT task_id, description, status, created_at, updated_at FROM tasks "
            "ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def task_update_status(self, task_id: str, status: str) -> bool:
        """Update task status. Returns True if a row was updated."""
        cur = self.conn.execute(
            "UPDATE tasks SET status=?, updated_at=? WHERE task_id=?",
            (status, time.time(), task_id),
        )
        return cur.rowcount > 0

    # -------------------------------------------------------------------------
    # Architecture diagram (single full-text document for planner)
    # -------------------------------------------------------------------------

    def architecture_diagram_get(self) -> Optional[tuple[str, float]]:
        """Return (content, updated_at) for the stored diagram, or None."""
        row = self.conn.execute(
            "SELECT content, updated_at FROM architecture_diagram WHERE id = 'default'"
        ).fetchone()
        return row if row else None

    def architecture_diagram_set(self, content: str) -> float:
        """Store or replace the architecture diagram. Returns updated_at."""
        now = time.time()
        self.conn.execute(
            "INSERT INTO architecture_diagram(id, content, updated_at) VALUES('default', ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET content=excluded.content, updated_at=excluded.updated_at",
            (content, now),
        )
        return now

    def commit(self):
        self.conn.commit()