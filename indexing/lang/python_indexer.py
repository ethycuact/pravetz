"""Python language indexer — uses tree-sitter-python."""

from tree_sitter import Language, Node, Parser
import tree_sitter_python as _tspy

from data.records import Chunk, Symbol
from indexing.base import LanguageIndexer
from indexing.lang._ts_utils import (
    _CallSpec,
    _Def,
    _RawCall,
    extract_calls_from_tree,
    make_chunks_and_symbols,
    node_text,
    py_docstring,
    signature_line,
)

_CALL_SPECS = [_CallSpec("call", "function", "call")]
from indexing.utils import sha256_text

_LANG = Language(_tspy.language())


class PythonIndexer(LanguageIndexer):
    language_name = "Python"
    extensions = frozenset({".py", ".pyi"})

    def __init__(self) -> None:
        self._parser = Parser(_LANG)

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return _raw_fallback(path, text)

        lines = text.splitlines()
        defs = _extract_module(tree.root_node, source, parent_name=None)
        return make_chunks_and_symbols(path, lines, defs)

    def extract_calls(self, path: str, text: str) -> list[_RawCall]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return []
        return extract_calls_from_tree(
            tree.root_node, source, _CALL_SPECS, py_new_heuristic=True
        )


# ---------------------------------------------------------------------------
# Extraction helpers
# ---------------------------------------------------------------------------

def _extract_module(root: Node, src: bytes, parent_name: str | None) -> list[_Def]:
    defs: list[_Def] = []
    for node in root.named_children:
        d = _try_extract(node, src, parent_name)
        if d:
            defs.append(d)
    return defs


def _try_extract(node: Node, src: bytes, parent_name: str | None) -> _Def | None:
    # Unwrap decorators: decorated_definition → actual definition
    if node.type == "decorated_definition":
        inner = node.child_by_field_name("definition")
        if inner is None:
            return None
        # Use the decorator wrapper's line range so the decorator is included
        d = _try_extract(inner, src, parent_name)
        if d:
            d.start_line = node.start_point.row + 1
        return d

    if node.type in ("function_definition", "async_function_definition"):
        return _extract_function(node, src, parent_name)

    if node.type == "class_definition":
        return _extract_class(node, src)

    return None


def _extract_function(node: Node, src: bytes, parent_name: str | None) -> _Def:
    name_node = node.child_by_field_name("name")
    local_name = name_node.text.decode() if name_node else "<anonymous>"
    full_name = f"{parent_name}.{local_name}" if parent_name else local_name
    kind = "method" if parent_name else "function"
    return _Def(
        kind=kind,
        name=full_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=signature_line(node, src),
        doc=py_docstring(node, src),
    )


def _extract_class(node: Node, src: bytes) -> _Def:
    name_node = node.child_by_field_name("name")
    name = name_node.text.decode() if name_node else "<anonymous>"

    body = node.child_by_field_name("body")
    methods: list[_Def] = []
    if body:
        for child in body.named_children:
            if child.type == "decorated_definition":
                inner = child.child_by_field_name("definition")
                if inner and inner.type in ("function_definition", "async_function_definition"):
                    m = _extract_function(inner, src, parent_name=name)
                    m.start_line = child.start_point.row + 1
                    methods.append(m)
            elif child.type in ("function_definition", "async_function_definition"):
                methods.append(_extract_function(child, src, parent_name=name))

    return _Def(
        kind="class",
        name=name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=f"class {name}",
        doc=py_docstring(node, src),
        children=methods,
    )


def _raw_fallback(path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
    content_hash = sha256_text(text)
    chunk_id = sha256_text(f"{path}:raw:{content_hash}")
    chunk = Chunk(chunk_id, path, 1, max(1, text.count("\n") + 1), "raw", None, text, content_hash)
    return [chunk], []
