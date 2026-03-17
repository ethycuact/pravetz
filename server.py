#!/usr/bin/env python3
"""
Pravetz MCP Server — serves pre-indexed codebase data to AI tools like Cursor.

Configuration:
  PRAVETZ_DB   Path to the SQLite index database (default: code_index.sqlite
               relative to this file's directory).

Cursor MCP config example (~/.cursor/mcp.json):
  {
    "mcpServers": {
      "pravetz": {
        "command": "/path/to/pravetz/.venv/bin/python",
        "args": ["/path/to/pravetz/server.py"],
        "env": { "PRAVETZ_DB": "/path/to/pravetz/code_index.sqlite" }
      }
    }
  }
"""

import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Optional

# Ensure project root is on sys.path so that bare package imports work
# regardless of the working directory the server is launched from.
_ROOT = Path(__file__).parent.resolve()
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fastmcp import FastMCP

from data.doc_store import (
    fetch_and_store_doc as doc_fetch_and_store,
    search_docs as doc_search,
    store_doc as doc_store,
)
from data.code_semantic_search import semantic_code_search
from data.lexical_search import bm25_search
from db.index_db import IndexDB
from indexing.runner import run_index

# ---------------------------------------------------------------------------
# Per-thread DB connections
#
# fastmcp dispatches concurrent tool calls on different threads.  A single
# sqlite3.Connection cannot be shared across threads (Python raises
# "SQLite objects created in a thread can only be used in that same thread").
# threading.local() gives each thread its own IndexDB / connection so that
# parallel calls never race on the same object.  SQLite WAL mode (already
# enabled in the schema) handles concurrent readers safely.
# ---------------------------------------------------------------------------

_thread_local = threading.local()


def _get_db() -> IndexDB:
    db = getattr(_thread_local, "db", None)
    if db is None:
        db_path = os.environ.get("PRAVETZ_DB", str(_ROOT / "code_index.sqlite"))
        _thread_local.db = IndexDB(db_path)
    return _thread_local.db


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "pravetz",
    instructions=(
        "Pravetz exposes a pre-built index of a code repository and is suitable for "
        "software architecture planning: search_code (lexical) and search_code_semantic (by meaning), "
        "lookup_symbol, get_chunk, get_file_chunks, "
        "list_files for discovery; find_usages, get_callers, get_callees for call-graph analysis; "
        "index_repo and force_reindex to keep the index current. "
        "For documentation and third-party APIs: fetch_and_store_doc or store_doc, then search_docs "
        "for semantic search; list_doc_sources and delete_doc_source to manage sources. "
        "The model may store its own decisions or planning notes (e.g. via store_doc with a name "
        "like 'Architecture decisions') and retrieve them later with search_docs, so it can rely "
        "on indexed/stored knowledge instead of keeping everything in context. "
        "For codebase-wide planning: get_architecture_diagram returns the stored architecture "
        "representation; update_architecture_diagram stores or replaces it. The planner should "
        "call get_architecture_diagram before creating tasks to produce detailed, structure-aware plans. "
        "Task flow: planner creates tasks (create_task); executor picks pending/returned tasks "
        "(list_tasks, get_task, update_task_status); tester marks ready_for_test as done or returned. "
        "Task statuses — draft: planner work-in-progress, not ready for executor. "
        "pending: created and ready for executor to pick. in_progress: executor is working on it. "
        "ready_for_test: executor finished, waiting for tester. done: tester confirmed OK. "
        "returned: tester rejected (tests failed or not OK); executor should re-pick and rework."
    ),
)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def search_code(query: str, k: int = 10) -> str:
    """Search the indexed codebase using BM25 lexical search.

    Returns the top-k most relevant code chunks with their file location,
    line range, kind, and source text.

    Args:
        query: Natural language description or code keywords to search for.
        k:     Number of results to return (1–25, default 10).
    """
    k = max(1, min(k, 25))
    db = _get_db()
    hits = bm25_search(db, query, k=k)

    if not hits:
        return "No results found for that query."

    parts: list[str] = []
    for chunk_id, score in hits:
        row = db.conn.execute(
            "SELECT path, start_line, end_line, kind, symbol, text "
            "FROM chunks WHERE chunk_id=?",
            (chunk_id,),
        ).fetchone()
        if not row:
            continue
        path, start, end, kind, symbol, text = row

        header = f"[{kind}] {path}:{start}-{end}"
        if symbol:
            header += f"  ({symbol})"
        header += f"  score={score:.3f}  chunk_id={chunk_id[:16]}"

        # Cap text to keep context manageable; caller can fetch full text via get_chunk
        if len(text) > 2000:
            snippet = text[:2000] + "\n... (truncated — call get_chunk for full text)"
        else:
            snippet = text

        parts.append(f"{header}\n```python\n{snippet}\n```")

    return "\n\n---\n\n".join(parts)


@mcp.tool()
def search_code_semantic(query: str, k: int = 10) -> str:
    """Search the indexed codebase by meaning using semantic (vector) search.

    Use for natural-language queries like \"where do we validate user input\"
    or \"error handling for HTTP requests\". Returns the top-k most relevant
    code chunks by embedding similarity. Requires the repo to have been
    indexed with semantic support (embeddings are built during index_repo).

    Args:
        query: Natural language description of what you want to find.
        k:     Number of results to return (1–25, default 10).
    """
    k = max(1, min(k, 25))
    db = _get_db()
    hits = semantic_code_search(db, query, k=k)

    if not hits:
        return (
            "No semantic results. Either no chunks match or the index was built "
            "without embeddings (re-run index_repo to populate code embeddings)."
        )

    parts: list[str] = []
    for chunk_id, score in hits:
        row = db.conn.execute(
            "SELECT path, start_line, end_line, kind, symbol, text "
            "FROM chunks WHERE chunk_id=?",
            (chunk_id,),
        ).fetchone()
        if not row:
            continue
        path, start, end, kind, symbol, text = row

        header = f"[{kind}] {path}:{start}-{end}"
        if symbol:
            header += f"  ({symbol})"
        header += f"  score={score:.3f}  chunk_id={chunk_id[:16]}"

        if len(text) > 2000:
            snippet = text[:2000] + "\n... (truncated — call get_chunk for full text)"
        else:
            snippet = text

        parts.append(f"{header}\n```python\n{snippet}\n```")

    return "\n\n---\n\n".join(parts)


@mcp.tool()
def get_chunk(chunk_id: str) -> str:
    """Retrieve the full source text of a code chunk by its ID.

    Accepts the full 64-character chunk ID or any unique prefix (≥ 12 chars).

    Args:
        chunk_id: Chunk ID or prefix shown in search_code results.
    """
    db = _get_db()

    if len(chunk_id) >= 64:
        row = db.conn.execute(
            "SELECT chunk_id, path, start_line, end_line, kind, symbol, text "
            "FROM chunks WHERE chunk_id=?",
            (chunk_id,),
        ).fetchone()
    else:
        row = db.conn.execute(
            "SELECT chunk_id, path, start_line, end_line, kind, symbol, text "
            "FROM chunks WHERE chunk_id LIKE ?",
            (chunk_id + "%",),
        ).fetchone()

    if not row:
        return f"Chunk not found: {chunk_id!r}"

    cid, path, start, end, kind, symbol, text = row
    header = f"[{kind}] {path}:{start}-{end}"
    if symbol:
        header += f"  ({symbol})"
    return f"{header}\nchunk_id={cid}\n\n```python\n{text}\n```"


@mcp.tool()
def lookup_symbol(name: str, kind: Optional[str] = None) -> str:
    """Look up a symbol (function, class, or method) by name.

    Finds exact matches first, then prefix matches. For example, searching
    "apply" will return "apply_discount", "apply_tax", etc.

    Args:
        name: Symbol name or prefix (case-sensitive).
        kind: Optional filter — one of "function", "class", or "method".
    """
    db = _get_db()

    base_params: list = [name, name + "%"]
    kind_clause = ""
    if kind:
        kind_clause = " AND kind=?"
        base_params.append(kind)

    rows = db.conn.execute(
        f"SELECT name, kind, path, line, signature, doc FROM symbols "
        f"WHERE (name=? OR name LIKE ?){kind_clause} "
        f"ORDER BY CASE WHEN name=? THEN 0 ELSE 1 END, name "
        f"LIMIT 20",
        base_params + [name],
    ).fetchall()

    if not rows:
        filter_note = f" (kind={kind!r})" if kind else ""
        return f"No symbols found matching {name!r}{filter_note}."

    parts: list[str] = []
    for sym_name, sym_kind, path, line, sig, doc in rows:
        entry = f"[{sym_kind}] {sym_name}\n  location : {path}:{line}\n  signature: {sig}"
        if doc:
            doc_preview = doc[:300] + "..." if len(doc) > 300 else doc
            entry += f"\n  docstring: {doc_preview}"
        parts.append(entry)

    return "\n\n".join(parts)


@mcp.tool()
def get_file_chunks(path: str) -> str:
    """List all indexed chunks for a file, with line ranges and kinds.

    Use this to understand how a file is structured before deciding which
    chunk(s) to fetch in full.

    Args:
        path: Repo-relative file path, e.g. "db/index_db.py".
    """
    db = _get_db()

    rows = db.conn.execute(
        "SELECT chunk_id, start_line, end_line, kind, symbol "
        "FROM chunks WHERE path=? ORDER BY start_line",
        (path,),
    ).fetchall()

    if not rows:
        return f"No chunks found for {path!r}. Check the path with list_files."

    lines: list[str] = [f"{path}  ({len(rows)} chunk{'s' if len(rows) != 1 else ''})"]
    for chunk_id, start, end, kind, symbol in rows:
        label = f"  [{kind:8s}] lines {start:>4}-{end:<4}"
        if symbol:
            label += f"  {symbol}"
        label += f"  id={chunk_id[:16]}"
        lines.append(label)

    return "\n".join(lines)


@mcp.tool()
def list_files() -> str:
    """List every file currently in the codebase index with its size.

    Use this to discover available paths before calling get_file_chunks
    or to verify that a file has been indexed.
    """
    db = _get_db()

    rows = db.conn.execute(
        "SELECT f.path, f.size, COUNT(c.chunk_id) AS n_chunks "
        "FROM files f "
        "LEFT JOIN chunks c ON c.path = f.path "
        "GROUP BY f.path "
        "ORDER BY f.path",
    ).fetchall()

    if not rows:
        return "Index is empty. Run index_repo to populate it."

    lines: list[str] = [f"Indexed files ({len(rows)} total):\n"]
    for path, size, n_chunks in rows:
        lines.append(f"  {path:<55}  {size:>7,} B   {n_chunks} chunks")

    return "\n".join(lines)


@mcp.tool()
def index_repo(repo_path: str) -> str:
    """Index (or re-index) a code repository.

    Scans all supported source files under repo_path, chunks them into
    functions/classes/methods/headers, extracts symbol metadata and call
    graphs, and stores everything in the index database.  Files that have
    not changed since the last run are skipped automatically.

    Args:
        repo_path: Absolute path to the repository root to index.
    """
    db_path = os.environ.get("PRAVETZ_DB", str(_ROOT / "code_index.sqlite"))
    try:
        result = run_index(repo_path, _get_db(), db_path=db_path)
    except ValueError as exc:
        return f"Error: {exc}"
    return str(result)


@mcp.tool()
def force_reindex(target_path: str, repo_path: Optional[str] = None) -> str:
    """Force re-index a specific file or directory, bypassing the hash cache.

    Unlike index_repo, this ignores whether files have changed since the last
    run and always re-parses and re-stores the target.  Useful after manual
    edits, parser upgrades, or schema changes.

    Args:
        target_path: Absolute path to a single file  (e.g. "/repo/src/utils.py")
                     or a directory  (e.g. "/repo/src/services/").
                     All supported source files at or under this path are
                     re-indexed unconditionally.
        repo_path:   Absolute path to the repository root.  Required when
                     target_path is inside a sub-directory and the repo root
                     cannot be inferred.  Defaults to the directory that
                     contains the index database.
    """
    db_path = os.environ.get("PRAVETZ_DB", str(_ROOT / "code_index.sqlite"))
    repo = Path(repo_path).resolve() if repo_path else _ROOT
    target = Path(target_path).resolve()

    if not target.exists():
        return f"Error: {target_path!r} does not exist."

    # Build the set of repo-relative paths to force
    from indexing.codebase_indexer import CodebaseScanner
    scanner = CodebaseScanner(repo)

    force_paths: set[str] = set()

    if target.is_file():
        try:
            rel = str(target.relative_to(repo)).replace("\\", "/")
        except ValueError:
            return f"Error: {target_path!r} is not under repo root {repo}."
        force_paths.add(rel)
    else:
        # Directory: collect every supported file under target
        for fr in scanner.scan_repo():
            if Path(fr.abs_path).is_relative_to(target):
                force_paths.add(fr.path)

    if not force_paths:
        return (
            f"No indexable files found under {target_path!r}.\n"
            f"Check that the path contains supported source files and is "
            f"under the repo root ({repo})."
        )

    try:
        result = run_index(str(repo), _get_db(), db_path=db_path, force_paths=force_paths)
    except ValueError as exc:
        return f"Error: {exc}"

    forced_count = len(force_paths)
    return f"Force-reindexed {forced_count} file(s).\n\n{result}"


# ---------------------------------------------------------------------------
# Stored documentation (vector search)
# ---------------------------------------------------------------------------

@mcp.tool()
def store_doc(
    name: str,
    text: str,
    url: Optional[str] = None,
    version: Optional[str] = None,
) -> str:
    """Store documentation text for later semantic search.

    Chunks the text by sections/paragraphs, embeds each chunk with a
    sentence-transformers model, and stores it under the given source name.
    If a source with the same name already exists, it is replaced.

    Use this for API docs, library references, or any prose you want the
    model to query without pasting into context.  Then use search_docs
    to retrieve relevant passages by meaning (vector search).

    Args:
        name:    Short label for this doc source (e.g. \"Binance Spot API\").
        text:    Full documentation content (markdown or plain text).
        url:     Optional origin URL for reference.
        version: Optional version string (e.g. \"2024-03\").
    """
    try:
        source_id, count = doc_store(_get_db(), name, text, url=url, version=version)
    except Exception as exc:
        return f"Error storing doc: {exc}"
    return f"Stored {name!r}: {count} chunk(s).  source_id={source_id}"


@mcp.tool()
def fetch_and_store_doc(
    name: str,
    url: Optional[str] = None,
    path: Optional[str] = None,
    version: Optional[str] = None,
) -> str:
    """Fetch documentation from a URL or local file, then store it for semantic search.

    Fetches content (from HTTP/HTTPS or a local path), chunks it by sections,
    embeds it, and stores it under the given name. HTML pages are converted
    to markdown. Use search_docs to query the stored content.

    Provide exactly one of url or path.

    Args:
        name:    Short label for this doc source (e.g. \"Binance Spot API\").
        url:     URL to fetch (e.g. https://example.com/api-docs).
        path:    Local file path (absolute or relative) to read.
        version: Optional version string (e.g. \"2024-03\").
    """
    if (url is None) == (path is None):
        return "Error: provide exactly one of url or path."
    try:
        source_id, count = doc_fetch_and_store(
            _get_db(), name, url=url, path=path, version=version
        )
    except Exception as exc:
        return f"Error fetching/storing doc: {exc}"
    return f"Fetched and stored {name!r}: {count} chunk(s).  source_id={source_id}"


@mcp.tool()
def search_docs(
    query: str,
    source_name: Optional[str] = None,
    k: int = 10,
    parsed_for_model: bool = True,
) -> str:
    """Semantic (vector) search over stored documentation.

    Finds the most relevant doc chunks for the query by embedding
    similarity, not by keyword match.  Use this when the model needs
    to look up how an API works, auth flow, rate limits, etc., without
    loading full docs into context.

    By default returns parsed snippets (headings, paragraphs, code blocks,
    lists) for easier model consumption; set parsed_for_model=false for
    raw chunk text.

    Args:
        query:            Natural language question or topic (e.g. \"HMAC signature for API auth\").
        source_name:      Optional: limit search to a single stored source (see list_doc_sources).
        k:                Number of chunks to return (default 10, max 50).
        parsed_for_model: If true (default), format hits as structured blocks for the model.
    """
    db = _get_db()
    source_id = db.doc_get_source_id_by_name(source_name) if source_name else None
    if source_name and source_id is None:
        return f"No stored doc source named {source_name!r}.  Use list_doc_sources to see names."
    try:
        hits = doc_search(
            db, query, source_id=source_id, k=k, parsed_for_model=parsed_for_model
        )
    except Exception as exc:
        return f"Error searching docs: {exc}"
    if not hits:
        return "No stored documentation to search, or no matches.  Use store_doc or fetch_and_store_doc first to ingest docs."
    lines = [f"Top {len(hits)} matches for {query!r}:\n"]
    for chunk_id, sid, title, text, score in hits:
        header = f"[score={score:.3f}]"
        if title:
            header += f"  {title}"
        lines.append(header)
        snippet = text[:2000] + "..." if len(text) > 2000 else text
        lines.append(snippet.strip())
        lines.append("")
    return "\n".join(lines).strip()


@mcp.tool()
def list_doc_sources() -> str:
    """List all stored documentation sources and their chunk counts."""
    rows = _get_db().doc_list_sources()
    if not rows:
        return "No stored doc sources.  Use store_doc to add documentation."
    lines = ["Stored documentation sources:\n"]
    for source_id, name, url, version, count in rows:
        line = f"  {name!r}  ({count} chunks)"
        if url:
            line += f"  url={url}"
        if version:
            line += f"  version={version}"
        lines.append(line)
    return "\n".join(lines)


@mcp.tool()
def delete_doc_source(name: str) -> str:
    """Remove a stored documentation source and all its chunks."""
    db = _get_db()
    source_id = db.doc_get_source_id_by_name(name)
    if source_id is None:
        return f"No stored doc source named {name!r}."
    db.doc_delete_source(source_id)
    db.commit()
    return f"Deleted doc source {name!r}."


# ---------------------------------------------------------------------------
# Architecture diagram (codebase representation for planner)
# ---------------------------------------------------------------------------
# Stored in dedicated table architecture_diagram (full text, no chunking) for
# exact retrieval. Updates are also synced to doc store as "Codebase architecture"
# so search_docs can find relevant sections. The planner should get_architecture_diagram
# before creating tasks to produce more detailed, structure-aware plans.
# ---------------------------------------------------------------------------

ARCHITECTURE_DIAGRAM_SOURCE_NAME = "Codebase architecture"


@mcp.tool()
def get_architecture_diagram() -> str:
    """Retrieve the stored codebase architecture diagram for planning.

    Returns the full text of the architecture document (components, layers,
    key files, data flow, dependencies). Use this at the start of planning
    to produce more detailed, structure-aware task lists and merge order.

    If no diagram has been stored yet, returns a short message suggesting
    to create one with update_architecture_diagram."
    """
    db = _get_db()
    row = db.architecture_diagram_get()
    if not row:
        return (
            "No architecture diagram stored yet. "
            "Use update_architecture_diagram(text) to store one so the planner "
            "can produce structure-aware task plans."
        )
    content, _updated_at = row
    return content


@mcp.tool()
def update_architecture_diagram(text: str) -> str:
    """Store or replace the codebase architecture diagram.

    Use this to create or update the single stored representation of the
    codebase (components, layers, key files, data flow, dependencies).
    The content is stored in full (no chunking) and can be retrieved exactly
    by get_architecture_diagram. It is also indexed for search_docs so
    semantic search over the diagram works. The planner should use it
    before creating tasks to align plans with the actual structure.

    Suggested sections (markdown headers):
    - Overview: one-paragraph summary of the codebase.
    - Layers / components: high-level modules (e.g. server, indexing, data, db).
    - Key files and roles: path or module -> purpose.
    - Data flow: how requests/data move (e.g. MCP -> tools -> db).
    - Dependencies: which parts depend on which; call-graph summary.
    - Conventions: config location, naming, testing.

    Args:
        text: Full architecture document in markdown (any length).
    """
    db = _get_db()
    try:
        updated_at = db.architecture_diagram_set(text)
        db.commit()
        # Keep doc store in sync so search_docs(source_name="Codebase architecture") works
        doc_store(db, ARCHITECTURE_DIAGRAM_SOURCE_NAME, text, url=None, version=None)
    except Exception as exc:
        return f"Error updating architecture diagram: {exc}"
    return f"Updated architecture diagram (stored in full; also indexed for search).  updated_at={updated_at:.0f}"


# ---------------------------------------------------------------------------
# Task store (planner → executor → tester)
# ---------------------------------------------------------------------------
# Flow: Planner creates task (pending). Executor lists pending/returned, gets task,
# sets in_progress, does work, sets ready_for_test. Tester lists ready_for_test,
# then marks done (confirmed) or returned (rework); returned tasks go back to executor.
# ---------------------------------------------------------------------------

_TASK_STATUSES = frozenset({
    "draft", "pending", "in_progress", "ready_for_test", "done", "returned",
})


@mcp.tool()
def create_task(
    description: str,
    plan_summary: str,
    status: str = "pending",
) -> str:
    """Create a task (used by planner agent).

    Store a short description and summarized plan. Executor will pick from
    pending or returned; when done, executor sets ready_for_test for the tester.

    Task statuses (use when creating or updating):
    - draft: Work-in-progress by planner; not ready for executor.
    - pending: Ready for executor to pick (default for new tasks).
    - in_progress: Executor is currently working on it.
    - ready_for_test: Executor finished; waiting for tester to run tests.
    - done: Tester confirmed the work is OK.
    - returned: Tester rejected (not OK); executor should re-pick and rework.

    Args:
        description: Short task description (e.g. \"Add login API endpoint\").
        plan_summary: Summarized plan text (steps, constraints, files to touch).
        status: One of the statuses above (default: pending).
    """
    if status not in _TASK_STATUSES:
        return f"Error: status must be one of {sorted(_TASK_STATUSES)}."
    task_id = uuid.uuid4().hex[:16]
    db = _get_db()
    db.task_insert(task_id, description, plan_summary, status)
    db.commit()
    return f"Created task {task_id!r}: {description!r}  status={status}"


@mcp.tool()
def list_tasks(
    status: Optional[str] = None,
    limit: int = 50,
) -> str:
    """List tasks by status. Executor: use status pending or returned. Tester: use ready_for_test.

    Task statuses: draft (planner WIP), pending (ready for executor), in_progress (executor working),
    ready_for_test (awaiting tester), done (confirmed OK), returned (rework needed; executor re-picks).

    Args:
        status: Optional filter — one of draft, pending, in_progress, ready_for_test, done, returned.
        limit: Max tasks to return (default 50).
    """
    if status is not None and status not in _TASK_STATUSES:
        return f"Error: status must be one of {sorted(_TASK_STATUSES)}."
    limit = max(1, min(limit, 100))
    rows = _get_db().task_list(status=status, limit=limit)
    if not rows:
        hint = f" with status={status!r}" if status else ""
        return f"No tasks found{hint}. Use create_task to add tasks."
    lines = [f"Tasks (status={status or 'any'}, limit={limit}):\n"]
    for task_id, desc, st, created_at, updated_at in rows:
        lines.append(f"  {task_id}  {st}  {created_at:.0f}  {desc[:60]!r}")
    return "\n".join(lines)


@mcp.tool()
def get_task(task_id: str) -> str:
    """Get full task by id (description and plan_summary). Used by executor to load the plan."""
    row = _get_db().task_get(task_id)
    if not row:
        return f"Task not found: {task_id!r}. Use list_tasks to see ids."
    description, plan_summary, status, created_at, updated_at = row
    return (
        f"task_id: {task_id}\n"
        f"status: {status}\n"
        f"created_at: {created_at:.0f}  updated_at: {updated_at:.0f}\n\n"
        f"description:\n{description}\n\n"
        f"plan_summary:\n{plan_summary}"
    )


@mcp.tool()
def update_task_status(task_id: str, status: str) -> str:
    """Update task status. Executor: set in_progress when starting, ready_for_test when finished. Tester: set done (confirmed) or returned (rework).

    Task statuses: draft (planner WIP), pending (ready for executor), in_progress (executor working),
    ready_for_test (awaiting tester), done (tester confirmed OK), returned (tester rejected; executor re-picks).

    Args:
        task_id: Task id from list_tasks or create_task.
        status: One of draft, pending, in_progress, ready_for_test, done, returned.
    """
    if status not in _TASK_STATUSES:
        return f"Error: status must be one of {sorted(_TASK_STATUSES)}."
    db = _get_db()
    if not db.task_update_status(task_id, status):
        return f"Task not found: {task_id!r}."
    db.commit()
    return f"Updated task {task_id!r} to status={status!r}."


# ---------------------------------------------------------------------------
# Call-graph tools
# ---------------------------------------------------------------------------

@mcp.tool()
def find_usages(name: str, kind: Optional[str] = None, k: int = 30) -> str:
    """Find every call site where a function or method named *name* is called.

    Matches on the bare callee name (e.g. "finalize" matches both
    "OrderService.finalize" and "BillingService.finalize").  Use
    *get_callers* if you want results grouped by the calling symbol.

    Args:
        name: Bare function/method name to search for (case-sensitive).
        kind: Optional filter — "call" for regular calls, "new" for object
              instantiations.  Omit to return both.
        k:    Maximum number of results (default 30).
    """
    db = _get_db()
    k = max(1, min(k, 100))

    params: list = [name]
    kind_clause = ""
    if kind:
        kind_clause = " AND u.kind = ?"
        params.append(kind)
    params.append(k)

    rows = db.conn.execute(
        f"SELECT u.caller_path, u.line, u.kind, u.caller_chunk_id, c.symbol "
        f"FROM usages u "
        f"LEFT JOIN chunks c ON c.chunk_id = u.caller_chunk_id "
        f"WHERE u.callee_name = ?{kind_clause} "
        f"ORDER BY u.caller_path, u.line "
        f"LIMIT ?",
        params,
    ).fetchall()

    if not rows:
        return f"No call sites found for {name!r}."

    lines: list[str] = [f"Call sites for {name!r}  ({len(rows)} found):\n"]
    for caller_path, line, call_kind, chunk_id, caller_symbol in rows:
        loc = f"  [{call_kind:4}] {caller_path}:{line}"
        if caller_symbol:
            loc += f"  (inside {caller_symbol})"
        if chunk_id:
            loc += f"  chunk={chunk_id[:12]}"
        lines.append(loc)

    return "\n".join(lines)


@mcp.tool()
def get_callers(symbol_name: str, k: int = 25) -> str:
    """List the named symbols (functions/methods) that call *symbol_name*.

    Searches for calls to the bare method name derived from *symbol_name*
    (the part after the last dot).  Results are deduplicated by caller symbol.

    Args:
        symbol_name: Fully-qualified or bare symbol name, e.g. "OrderService.finalize"
                     or just "finalize".
        k:           Maximum number of distinct callers to return (default 25).
    """
    db = _get_db()
    k = max(1, min(k, 100))

    # Use only the bare name for matching (last segment after "." or "::")
    bare = symbol_name.rsplit(".", 1)[-1].rsplit("::", 1)[-1]

    rows = db.conn.execute(
        "SELECT DISTINCT c.symbol, c.path, MIN(u.line) AS first_line "
        "FROM usages u "
        "JOIN chunks c ON c.chunk_id = u.caller_chunk_id "
        "WHERE u.callee_name = ? AND c.symbol IS NOT NULL "
        "GROUP BY c.symbol, c.path "
        "ORDER BY c.path, c.symbol "
        "LIMIT ?",
        (bare, k),
    ).fetchall()

    if not rows:
        return (
            f"No named callers found for {symbol_name!r} "
            f"(searched bare name {bare!r})."
        )

    lines: list[str] = [
        f"Callers of {symbol_name!r}  (bare name: {bare!r},  {len(rows)} callers):\n"
    ]
    for caller_symbol, path, first_line in rows:
        lines.append(f"  {caller_symbol:<50}  {path}:{first_line}")

    return "\n".join(lines)


@mcp.tool()
def get_callees(symbol_name: str) -> str:
    """List everything that the body of *symbol_name* calls.

    Looks up the chunk for *symbol_name* and returns all call sites recorded
    inside that chunk, deduplicated by callee name.

    Args:
        symbol_name: Fully-qualified symbol name, e.g. "OrderService.finalize".
    """
    db = _get_db()

    # Find the chunk whose symbol matches
    row = db.conn.execute(
        "SELECT chunk_id, path, start_line, end_line "
        "FROM chunks WHERE symbol = ? LIMIT 1",
        (symbol_name,),
    ).fetchone()

    if not row:
        # Try case-insensitive / suffix match
        row = db.conn.execute(
            "SELECT chunk_id, path, start_line, end_line "
            "FROM chunks WHERE symbol LIKE ? LIMIT 1",
            (f"%{symbol_name}",),
        ).fetchone()

    if not row:
        return f"Symbol {symbol_name!r} not found in the index."

    chunk_id, path, start_line, end_line = row

    callees = db.conn.execute(
        "SELECT callee_name, kind, line "
        "FROM usages "
        "WHERE caller_chunk_id = ? "
        "ORDER BY line",
        (chunk_id,),
    ).fetchall()

    if not callees:
        return (
            f"{symbol_name} ({path}:{start_line}-{end_line}) "
            f"makes no recorded calls."
        )

    lines: list[str] = [
        f"Callees of {symbol_name}  ({path}:{start_line}-{end_line}):\n"
    ]
    seen: set[str] = set()
    for callee_name, call_kind, call_line in callees:
        marker = f"[{call_kind}] {callee_name}"
        dedup_key = marker
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        lines.append(f"  line {call_line:>4}  {marker}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
