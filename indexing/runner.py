"""
Shared indexing orchestration.
Used by both the CLI (main.py) and the MCP server's index_repo tool.
"""

import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from data.code_semantic_search import embed_chunks, embed_chunks_and_store
from data.records import CallRef, Chunk, FileRecord, Symbol
from db.index_db import IndexDB
from indexing.codebase_indexer import CodebaseScanner
from indexing.utils import sha256_text

# Min chunks per embedding batch (batch inference is faster; main process only)
EMBED_BATCH_CHUNKS = 64


@dataclass
class IndexResult:
    repo: Path
    db_path: str
    scanned: int
    updated: int
    purged: int = 0

    @property
    def skipped(self) -> int:
        return self.scanned - self.updated

    def __str__(self) -> str:
        lines = [
            f"Indexing complete.",
            f"  Repository : {self.repo}",
            f"  Scanned    : {self.scanned} files",
            f"  Updated    : {self.updated} files",
            f"  Unchanged  : {self.skipped} files (skipped)",
        ]
        if self.purged:
            lines.append(f"  Purged     : {self.purged} files (removed from disk)")
        lines.append(f"  Database   : {self.db_path}")
        return "\n".join(lines)


def _process_one_file(args: tuple[FileRecord, str]) -> tuple[FileRecord, list[Chunk], list[Symbol], list[CallRef]]:
    """Worker: parse one file and return artifacts for DB (no DB access, no embedding).
    Runs in a subprocess. Embedding is done in the main process so the model is
    loaded only once instead of once per worker."""
    fr, repo_path = args
    scanner = CodebaseScanner(Path(repo_path))
    text = scanner.safe_read_text(Path(fr.abs_path))
    chunks, symbols = scanner.chunk_file(fr.path, text)
    raw_calls = scanner.extract_calls(fr.path, text)
    call_refs = _link_calls(fr.path, raw_calls, chunks)
    return (fr, chunks, symbols, call_refs)


def run_index(
    repo_path: str | Path,
    db: IndexDB,
    db_path: str = "",
    force_paths: set[str] | None = None,
    max_workers: int | None = None,
    verbose: bool = False,
) -> IndexResult:
    """Scan repo_path and update db with any new or changed files.

    Uses a process pool to parse and embed files in parallel; DB writes
    are done in the main process.

    Args:
        repo_path:   Absolute path to the repository root.
        db:          Open IndexDB instance to write into.
        db_path:     Display string for the DB path (shown in the result summary).
        force_paths: Optional set of repo-relative paths to re-index unconditionally,
                     regardless of whether their content hash has changed.
        max_workers: Process pool size (default: cpu count).
        verbose:     If True, print progress to stdout (for CLI use).

    Returns:
        IndexResult with counts of scanned / updated / skipped files.

    Raises:
        ValueError: if repo_path does not exist or is not a directory.
    """
    def out(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    repo = Path(repo_path).resolve()
    if not repo.exists():
        raise ValueError(f"Path does not exist: {repo_path!r}")
    if not repo.is_dir():
        raise ValueError(f"Path is not a directory: {repo_path!r}")

    out(f"Repository: {repo}")
    out(f"Database:   {db_path or '(in-memory)'}")
    out("Scanning for indexable files...")

    scanner = CodebaseScanner(repo)
    repo_str = str(repo)
    scanned = 0
    all_paths: set[str] = set()
    work_items: list[tuple[FileRecord, str]] = []

    for fr in scanner.scan_repo():
        scanned += 1
        all_paths.add(fr.path)
        forced = force_paths is not None and fr.path in force_paths
        if not forced and db.file_hash(fr.path) == fr.sha256:
            continue
        work_items.append((fr, repo_str))

    to_update = len(work_items)
    skipped = scanned - to_update
    out(f"Scanned {scanned} file(s) — {to_update} to update, {skipped} unchanged (skipped)")

    workers = max_workers if max_workers is not None else (os.cpu_count() or 4)
    updated = 0
    if work_items:
        out(f"Using {workers} worker process(es), embedding in batches of {EMBED_BATCH_CHUNKS}+ chunks.")
        batch: list[tuple[FileRecord, list[Chunk], list[Symbol], list[CallRef]]] = []
        batch_chunk_count = 0

        def flush_batch() -> None:
            nonlocal updated
            if not batch:
                return
            all_chunks: list[Chunk] = []
            for _, chunks, _, _ in batch:
                all_chunks.extend(chunks)
            embedding_rows = embed_chunks(all_chunks)
            offset = 0
            for fr, chunks, symbols, call_refs in batch:
                n = len(chunks)
                rows = embedding_rows[offset : offset + n]
                offset += n
                db.upsert_file(fr)
                db.replace_file_artifacts(fr.path, chunks, symbols)
                db.rebuild_lex_for_chunks(chunks)
                if rows:
                    db.chunk_embeddings_insert(rows)
                db.replace_file_usages(fr.path, call_refs)
                updated += 1
                out(f"  [{updated}/{to_update}] {fr.path}")
            batch.clear()

        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(_process_one_file, item): item for item in work_items}
            for future in as_completed(futures):
                fr, chunks, symbols, call_refs = future.result()
                batch.append((fr, chunks, symbols, call_refs))
                batch_chunk_count += len(chunks)
                if batch_chunk_count >= EMBED_BATCH_CHUNKS:
                    flush_batch()
                    batch_chunk_count = 0
        flush_batch()

    purged = db.purge_orphaned_files(all_paths)
    if purged and verbose:
        out(f"Purged {purged} file(s) no longer on disk.")
    db.commit()
    out("Done.")
    return IndexResult(repo=repo, db_path=db_path, scanned=scanned, updated=updated, purged=purged)


def _link_calls(path: str, raw_calls: list, chunks: list[Chunk]) -> list[CallRef]:
    """Attach each raw call to the chunk that contains its line number."""
    refs: list[CallRef] = []
    # Count occurrences per (callee, line, kind) to handle same callee
    # called multiple times on one line without hash collisions.
    occurrence: dict[tuple, int] = {}
    for rc in raw_calls:
        key = (rc.callee_name, rc.line, rc.kind)
        n = occurrence.get(key, 0)
        occurrence[key] = n + 1
        chunk_id = _chunk_for_line(chunks, rc.line)
        refs.append(CallRef(
            usage_id=sha256_text(f"{path}:{rc.callee_name}:{rc.line}:{rc.kind}:{n}"),
            callee_name=rc.callee_name,
            caller_path=path,
            caller_chunk_id=chunk_id,
            line=rc.line,
            kind=rc.kind,
        ))
    return refs


def _chunk_for_line(chunks: list[Chunk], line: int) -> str:
    for c in chunks:
        if c.start_line <= line <= c.end_line:
            return c.chunk_id
    return ""
