"""
Language indexer registry.

Maps file extensions to LanguageIndexer instances.  Indexers are singletons
(one per language) — parsers are expensive to initialise and are reused.

Usage
-----
    from indexing.registry import get_indexer, FALLBACK

    indexer = get_indexer(".py")      # → PythonIndexer
    indexer = get_indexer(".cs")      # → FALLBACK (line-based)
    indexer = get_indexer(".unknown") # → None  (skip file entirely)
"""

from __future__ import annotations

from indexing.base import LanguageIndexer
from indexing.lang.csharp_indexer import CSharpIndexer
from indexing.lang.fallback_indexer import FallbackIndexer
from indexing.lang.go_indexer import GoIndexer
from indexing.lang.javascript_indexer import JavaScriptIndexer
from indexing.lang.python_indexer import PythonIndexer
from indexing.lang.rust_indexer import RustIndexer
from indexing.lang.typescript_indexer import TSXIndexer, TypeScriptIndexer

# ---------------------------------------------------------------------------
# Singleton indexer instances
# ---------------------------------------------------------------------------

FALLBACK = FallbackIndexer()

_INDEXERS: list[LanguageIndexer] = [
    PythonIndexer(),
    JavaScriptIndexer(),
    TypeScriptIndexer(),
    TSXIndexer(),
    GoIndexer(),
    RustIndexer(),
    CSharpIndexer(),
]

# Extensions that should be indexed with the line-based fallback even though
# we don't have a semantic parser for them.
_FALLBACK_EXTENSIONS: frozenset[str] = frozenset({
    # C family
    ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hxx",
    # F#
    ".fs", ".fsx",
    # JVM
    ".java", ".kt", ".kts", ".scala",
    # Dynamic
    ".rb", ".php", ".lua",
    # Shell
    ".sh", ".bash", ".zsh", ".fish",
    # Other
    ".swift", ".dart", ".r", ".jl",
})

# Build the primary extension→indexer map
_EXT_MAP: dict[str, LanguageIndexer] = {}
for _idx in _INDEXERS:
    for _ext in _idx.extensions:
        _EXT_MAP[_ext.lower()] = _idx

for _ext in _FALLBACK_EXTENSIONS:
    if _ext not in _EXT_MAP:
        _EXT_MAP[_ext] = FALLBACK


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_indexer(extension: str) -> LanguageIndexer | None:
    """Return the indexer for *extension* (e.g. ``".py"``).

    Returns
    -------
    LanguageIndexer
        A semantic indexer if one exists for this extension, or the
        line-based :data:`FALLBACK` indexer for known-but-unsupported
        extensions.
    None
        If the extension is not recognised at all (binary, lock files, etc.)
        — the caller should skip the file.
    """
    return _EXT_MAP.get(extension.lower())


def supported_extensions() -> frozenset[str]:
    """All extensions the registry will process."""
    return frozenset(_EXT_MAP.keys())
