"""TypeScript / TSX language indexer — extends the JavaScript indexer."""

from tree_sitter import Language, Node, Parser
import tree_sitter_typescript as _tsts

from data.records import Chunk, Symbol
from indexing.lang._ts_utils import (
    _Def,
    _RawCall,
    extract_calls_from_tree,
    make_chunks_and_symbols,
    preceding_comments,
    signature_line,
)
from indexing.lang.javascript_indexer import (
    JavaScriptIndexer,
    _CALL_SPECS,
    _extract_class,
    _try_top_level,
)

_LANG_TS = Language(_tsts.language_typescript())
_LANG_TSX = Language(_tsts.language_tsx())

# Extra TypeScript-only top-level kinds
_TS_EXTRA = frozenset({
    "interface_declaration",
    "type_alias_declaration",
    "enum_declaration",
    "abstract_class_declaration",
})


class TypeScriptIndexer(JavaScriptIndexer):
    language_name = "TypeScript"
    extensions = frozenset({".ts"})

    def __init__(self) -> None:
        super().__init__(lang=_LANG_TS)

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return [], []
        lines = text.splitlines()
        defs = _extract_ts_program(tree.root_node, source)
        return make_chunks_and_symbols(path, lines, defs)

    def extract_calls(self, path: str, text: str) -> list[_RawCall]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return []
        return extract_calls_from_tree(tree.root_node, source, _CALL_SPECS)


class TSXIndexer(JavaScriptIndexer):
    language_name = "TSX"
    extensions = frozenset({".tsx"})

    def __init__(self) -> None:
        super().__init__(lang=_LANG_TSX)

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return [], []
        lines = text.splitlines()
        defs = _extract_ts_program(tree.root_node, source)
        return make_chunks_and_symbols(path, lines, defs)

    def extract_calls(self, path: str, text: str) -> list[_RawCall]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return []
        return extract_calls_from_tree(tree.root_node, source, _CALL_SPECS)


# ---------------------------------------------------------------------------
# TypeScript-specific extraction
# ---------------------------------------------------------------------------

def _extract_ts_program(root: Node, src: bytes) -> list[_Def]:
    defs: list[_Def] = []
    for node in root.named_children:
        d = _try_ts_top_level(node, src)
        if d:
            defs.append(d)
    return defs


def _try_ts_top_level(node: Node, src: bytes) -> _Def | None:
    # Extra TS-only node types
    if node.type in _TS_EXTRA:
        return _extract_ts_named(node, src)

    # Fall back to shared JS logic
    return _try_top_level(node, src)


def _extract_ts_named(node: Node, src: bytes) -> _Def:
    name_node = node.child_by_field_name("name")
    name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"

    kind_map = {
        "interface_declaration": "interface",
        "type_alias_declaration": "type",
        "enum_declaration": "enum",
        "abstract_class_declaration": "class",
    }
    kind = kind_map.get(node.type, "type")

    return _Def(
        kind=kind,
        name=name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=signature_line(node, src),
        doc=preceding_comments(node, src),
    )
