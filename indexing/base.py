"""Abstract base class every language indexer must implement."""

from abc import ABC, abstractmethod

from data.records import Chunk, Symbol
from indexing.lang._ts_utils import _RawCall


class LanguageIndexer(ABC):
    """Knows how to parse one (or more) programming languages into Chunks and Symbols."""

    #: Human-readable name, e.g. "Python", "Go".
    language_name: str

    #: File extensions this indexer handles, lower-cased, with dot. e.g. {".py"}.
    extensions: frozenset[str]

    @abstractmethod
    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        """Parse *text* (the full source of *path*) and return chunks + symbols.

        Args:
            path:  Repo-relative file path — used only for IDs and metadata.
            text:  Full UTF-8 source text of the file.

        Returns:
            A (chunks, symbols) tuple.  May be empty if the file has no
            parseable definitions.
        """
        ...

    def extract_calls(self, path: str, text: str) -> list[_RawCall]:
        """Extract every call site from *text*.

        Default implementation returns an empty list.  Language indexers that
        support call-graph extraction override this method.

        Args:
            path:  Repo-relative file path (for context only).
            text:  Full UTF-8 source text.

        Returns:
            List of _RawCall objects — one per call/instantiation found.
        """
        return []
