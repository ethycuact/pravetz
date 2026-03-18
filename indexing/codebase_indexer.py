"""
Multi-language codebase scanner.

Walks a repository tree, emits FileRecords for every file whose extension
is known to the registry, and delegates chunking / symbol extraction to the
appropriate language indexer.
"""

import fnmatch
import os
from pathlib import Path

from data.records import Chunk, FileRecord, Symbol
from indexing.lang._ts_utils import _RawCall
from indexing.registry import get_indexer, supported_extensions
from indexing.utils import sha256_bytes

# ---------------------------------------------------------------------------
# Directory / file ignore rules
# ---------------------------------------------------------------------------

DEFAULT_IGNORE_DIRS: frozenset[str] = frozenset({
    ".git", ".hg", ".svn",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    ".venv", "venv", ".env",
    "node_modules", ".next", ".nuxt",
    "dist", "build", "out", "target",   # build outputs
    # .NET
    "bin", "obj", ".vs", "packages", ".dotnet", "artifacts",
    "x64", "x86", "Debug", "Release", "bld",  # common under bin/obj or at root
    ".idea", ".vscode",
})

DEFAULT_IGNORE_GLOBS: tuple[str, ...] = (
    # compiled / binary artifacts
    "*.pyc", "*.pyo", "*.pyd", "*.so", "*.dll", "*.dylib", "*.exe",
    "*.pdb", "*.nupkg", "*.snupkg",  # .NET debug symbols / packages
    # media / archives
    "*.png", "*.jpg", "*.jpeg", "*.gif", "*.svg", "*.ico",
    "*.pdf", "*.zip", "*.tar", "*.gz", "*.bz2", "*.7z",
    # lock files & generated output
    "*.lock", "*.min.js", "*.min.css",
    # DB / binary data
    "*.sqlite", "*.sqlite-shm", "*.sqlite-wal", "*.db",
    # .NET / Visual Studio
    "*.user", "*.suo", "*.cache", "*.log", "*.tmp",
    # C# generated / designer (WinForms, migrations, etc.)
    "*.Designer.cs", "*.designer.cs",
)


def should_ignore(
    abs_path: Path,
    rel_path: str,
    ignore_dirs: frozenset[str] = DEFAULT_IGNORE_DIRS,
    ignore_globs: tuple[str, ...] = DEFAULT_IGNORE_GLOBS,
) -> bool:
    if any(part in ignore_dirs for part in abs_path.parts):
        return True
    for pattern in ignore_globs:
        if fnmatch.fnmatch(abs_path.name, pattern):
            return True
    return False


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

class CodebaseScanner:
    """Scans a repository and routes each file to the right language indexer."""

    def __init__(
        self,
        project_path: Path,
        ignore_dirs: frozenset[str] = DEFAULT_IGNORE_DIRS,
        ignore_globs: tuple[str, ...] = DEFAULT_IGNORE_GLOBS,
    ) -> None:
        self._root = project_path.resolve()
        self._ignore_dirs = ignore_dirs
        self._ignore_globs = ignore_globs
        self._supported = supported_extensions()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def scan_repo(self):
        """Yield a :class:`FileRecord` for every indexable file in the repo."""
        for root, dirs, files in os.walk(self._root):
            root_path = Path(root)
            # Prune ignored dirs in-place so os.walk skips them entirely
            dirs[:] = [d for d in dirs if d not in self._ignore_dirs]

            for name in files:
                abs_path = root_path / name
                rel_path = str(abs_path.relative_to(self._root)).replace("\\", "/")

                if should_ignore(abs_path, rel_path, self._ignore_dirs, self._ignore_globs):
                    continue

                ext = abs_path.suffix.lower()
                if ext not in self._supported:
                    continue

                try:
                    st = abs_path.stat()
                    data = abs_path.read_bytes()
                except OSError:
                    continue

                yield FileRecord(
                    path=rel_path,
                    abs_path=str(abs_path),
                    mtime=st.st_mtime,
                    size=st.st_size,
                    sha256=sha256_bytes(data),
                )

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        """Chunk *text* using the language indexer appropriate for *path*'s extension."""
        ext = Path(path).suffix.lower()
        indexer = get_indexer(ext)
        if indexer is None:
            return [], []
        try:
            return indexer.chunk_file(path, text)
        except Exception:
            return [], []

    def extract_calls(self, path: str, text: str) -> list[_RawCall]:
        """Extract call sites from *text* using the appropriate language indexer."""
        ext = Path(path).suffix.lower()
        indexer = get_indexer(ext)
        if indexer is None:
            return []
        try:
            return indexer.extract_calls(path, text)
        except Exception:
            return []

    @staticmethod
    def safe_read_text(p: Path) -> str:
        return p.read_text(encoding="utf-8", errors="replace")
