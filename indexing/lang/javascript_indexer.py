"""JavaScript language indexer — uses tree-sitter-javascript."""

from tree_sitter import Language, Node, Parser
import tree_sitter_javascript as _tsjs

from data.records import Chunk, Symbol
from indexing.base import LanguageIndexer
from indexing.lang._ts_utils import (
    _CallSpec,
    _Def,
    _RawCall,
    extract_calls_from_tree,
    make_chunks_and_symbols,
    preceding_comments,
    signature_line,
)

_CALL_SPECS = [
    _CallSpec("call_expression", "function", "call"),
    _CallSpec("new_expression", "constructor", "new"),
]

_LANG = Language(_tsjs.language())

# Top-level node types that represent callable/class definitions
_TOP_LEVEL = frozenset({
    "function_declaration",
    "generator_function_declaration",
    "class_declaration",
})

# Lexical/var declarations that wrap arrow functions or named function expressions
_DECL_TYPES = frozenset({
    "lexical_declaration",   # const / let
    "variable_declaration",  # var
})


class JavaScriptIndexer(LanguageIndexer):
    language_name = "JavaScript"
    extensions = frozenset({".js", ".mjs", ".cjs"})

    def __init__(self, lang: Language = _LANG) -> None:
        self._parser = Parser(lang)

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return [], []

        lines = text.splitlines()
        defs = _extract_program(tree.root_node, source)
        return make_chunks_and_symbols(path, lines, defs)

    def extract_calls(self, path: str, text: str) -> list[_RawCall]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return []
        return extract_calls_from_tree(tree.root_node, source, _CALL_SPECS)


# ---------------------------------------------------------------------------
# Extraction helpers
# ---------------------------------------------------------------------------

def _extract_program(root: Node, src: bytes) -> list[_Def]:
    defs: list[_Def] = []
    for node in root.named_children:
        d = _try_top_level(node, src)
        if d:
            defs.append(d)
    return defs


def _try_top_level(node: Node, src: bytes) -> _Def | None:
    if node.type in _TOP_LEVEL:
        return _extract_named(node, src, parent_name=None)

    # const foo = () => { ... }  or  const foo = function() { ... }
    if node.type in _DECL_TYPES:
        return _try_named_function_decl(node, src)

    # export default / export named
    if node.type in ("export_statement", "export_default_declaration"):
        decl = node.child_by_field_name("declaration") or (
            node.named_children[0] if node.named_children else None
        )
        if decl:
            return _try_top_level(decl, src)

    return None


def _try_named_function_decl(node: Node, src: bytes) -> _Def | None:
    """Handle:  const foo = () => ...  /  const foo = function() ..."""
    for declarator in node.named_children:
        if declarator.type != "variable_declarator":
            continue
        name_node = declarator.child_by_field_name("name")
        value_node = declarator.child_by_field_name("value")
        if name_node and value_node and value_node.type in (
            "arrow_function", "function", "generator_function"
        ):
            name = name_node.text.decode("utf-8", errors="replace")
            return _Def(
                kind="function",
                name=name,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
                signature=signature_line(node, src),
                doc=preceding_comments(node, src),
            )
    return None


def _extract_named(node: Node, src: bytes, parent_name: str | None) -> _Def:
    name_node = node.child_by_field_name("name")
    local_name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"
    full_name = f"{parent_name}.{local_name}" if parent_name else local_name

    if node.type == "class_declaration":
        return _extract_class(node, src, full_name)

    return _Def(
        kind="function",
        name=full_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=signature_line(node, src),
        doc=preceding_comments(node, src),
    )


def _extract_class(node: Node, src: bytes, name: str) -> _Def:
    body = node.child_by_field_name("body")
    methods: list[_Def] = []

    if body:
        for child in body.named_children:
            if child.type == "method_definition":
                m_name_node = child.child_by_field_name("name")
                m_name = m_name_node.text.decode("utf-8", errors="replace") if m_name_node else "<anonymous>"
                methods.append(
                    _Def(
                        kind="method",
                        name=f"{name}.{m_name}",
                        start_line=child.start_point.row + 1,
                        end_line=child.end_point.row + 1,
                        signature=signature_line(child, src),
                        doc=preceding_comments(child, src),
                    )
                )

    return _Def(
        kind="class",
        name=name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=f"class {name}",
        doc=preceding_comments(node, src),
        children=methods,
    )
