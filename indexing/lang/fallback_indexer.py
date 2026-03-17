"""
Line-based fallback indexer for languages without a tree-sitter grammar.

Splits the file into fixed-size chunks so the content is still searchable,
just without semantic boundaries.
"""

from data.records import Chunk, Symbol
from indexing.base import LanguageIndexer
from indexing.utils import sha256_text

# Lines per chunk.  Large enough to hold a typical function; small enough to
# keep individual chunks from flooding the model context.
_CHUNK_LINES = 60
_OVERLAP_LINES = 5  # lines of overlap between consecutive chunks


class FallbackIndexer(LanguageIndexer):
    """Generic line-based chunker for any text file."""

    language_name = "plain-text"
    extensions: frozenset[str] = frozenset()  # populated by registry for unknown extensions

    def __init__(self, chunk_lines: int = _CHUNK_LINES, overlap: int = _OVERLAP_LINES) -> None:
        self._chunk_lines = chunk_lines
        self._overlap = overlap

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        lines = text.splitlines()
        if not lines:
            return [], []

        chunks: list[Chunk] = []
        step = max(1, self._chunk_lines - self._overlap)
        n = len(lines)

        start = 0
        while start < n:
            end = min(start + self._chunk_lines, n)
            chunk_text = "\n".join(lines[start:end]).rstrip()
            if chunk_text.strip():
                content_hash = sha256_text(chunk_text)
                chunk_id = sha256_text(f"{path}:raw:{start + 1}:{end}:{content_hash}")
                chunks.append(
                    Chunk(
                        chunk_id=chunk_id,
                        path=path,
                        start_line=start + 1,
                        end_line=end,
                        kind="raw",
                        symbol=None,
                        text=chunk_text,
                        content_hash=content_hash,
                    )
                )
            if end >= n:
                break
            start += step

        return chunks, []
