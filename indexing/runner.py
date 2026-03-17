"""
Shared indexing orchestration.
Used by both the CLI (main.py) and the MCP server's index_repo tool.
"""

from dataclasses import dataclass
from pathlib import Path

from data.code_semantic_search import embed_chunks_and_store
from data.records import CallRef, Chunk
from db.index_db import IndexDB
from indexing.codebase_indexer import CodebaseScanner
from indexing.utils import sha256_text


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


def run_index(
    repo_path: str | Path,
    db: IndexDB,
    db_path: str = "",
    force_paths: set[str] | None = None,
) -> IndexResult:
    """Scan repo_path and update db with any new or changed files.

    Args:
        repo_path:   Absolute path to the repository root.
        db:          Open IndexDB instance to write into.
        db_path:     Display string for the DB path (shown in the result summary).
        force_paths: Optional set of repo-relative paths to re-index unconditionally,
                     regardless of whether their content hash has changed.

    Returns:
        IndexResult with counts of scanned / updated / skipped files.

    Raises:
        ValueError: if repo_path does not exist or is not a directory.
    """
    repo = Path(repo_path).resolve()
    if not repo.exists():
        raise ValueError(f"Path does not exist: {repo_path!r}")
    if not repo.is_dir():
        raise ValueError(f"Path is not a directory: {repo_path!r}")

    scanner = CodebaseScanner(repo)
    scanned = 0
    updated = 0
    all_paths: set[str] = set()

    for fr in scanner.scan_repo():
        scanned += 1
        all_paths.add(fr.path)

        forced = force_paths is not None and fr.path in force_paths
        if not forced and db.file_hash(fr.path) == fr.sha256:
            continue  # unchanged — skip

        text = scanner.safe_read_text(Path(fr.abs_path))
        chunks, symbols = scanner.chunk_file(fr.path, text)
        raw_calls = scanner.extract_calls(fr.path, text)

        db.upsert_file(fr)
        db.replace_file_artifacts(fr.path, chunks, symbols)
        db.rebuild_lex_for_chunks(chunks)
        embed_chunks_and_store(db, chunks)
        db.replace_file_usages(fr.path, _link_calls(fr.path, raw_calls, chunks))
        updated += 1

    purged = db.purge_orphaned_files(all_paths)
    db.commit()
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
