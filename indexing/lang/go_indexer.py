"""Go language indexer — uses tree-sitter-go."""

from tree_sitter import Language, Node, Parser
import tree_sitter_go as _tsgo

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

_CALL_SPECS = [_CallSpec("call_expression", "function", "call")]

_LANG = Language(_tsgo.language())


class GoIndexer(LanguageIndexer):
    language_name = "Go"
    extensions = frozenset({".go"})

    def __init__(self) -> None:
        self._parser = Parser(_LANG)

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return [], []

        lines = text.splitlines()
        defs = _extract_source_file(tree.root_node, source)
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

def _extract_source_file(root: Node, src: bytes) -> list[_Def]:
    defs: list[_Def] = []
    for node in root.named_children:
        d = _try_top_level(node, src)
        if d:
            defs.append(d)
    return defs


def _try_top_level(node: Node, src: bytes) -> _Def | None:
    if node.type == "function_declaration":
        return _extract_function(node, src)

    if node.type == "method_declaration":
        return _extract_method(node, src)

    if node.type == "type_declaration":
        return _extract_type_decl(node, src)

    return None


def _extract_function(node: Node, src: bytes) -> _Def:
    name_node = node.child_by_field_name("name")
    name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"
    return _Def(
        kind="function",
        name=name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=signature_line(node, src),
        doc=preceding_comments(node, src),
    )


def _extract_method(node: Node, src: bytes) -> _Def:
    # Receiver type: (s *Server) → "Server"
    receiver_name = _receiver_type_name(node, src)
    name_node = node.child_by_field_name("name")
    method_name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"
    full_name = f"{receiver_name}.{method_name}" if receiver_name else method_name
    return _Def(
        kind="method",
        name=full_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=signature_line(node, src),
        doc=preceding_comments(node, src),
    )


def _extract_type_decl(node: Node, src: bytes) -> _Def | None:
    # type_declaration contains one or more type_spec children
    for spec in node.named_children:
        if spec.type != "type_spec":
            continue
        name_node = spec.child_by_field_name("name")
        type_node = spec.child_by_field_name("type")
        if not name_node or not type_node:
            continue

        name = name_node.text.decode("utf-8", errors="replace")
        kind = "interface" if type_node.type == "interface_type" else "struct"

        return _Def(
            kind=kind,
            name=name,
            start_line=node.start_point.row + 1,
            end_line=node.end_point.row + 1,
            signature=f"type {name} {type_node.type.replace('_type', '')}",
            doc=preceding_comments(node, src),
        )
    return None


def _receiver_type_name(method_node: Node, src: bytes) -> str:
    """Extract the receiver's base type name from a method declaration."""
    receiver = method_node.child_by_field_name("receiver")
    if not receiver:
        return ""
    # parameter_list → parameter_declaration → (pointer_type →) type_identifier
    for param in receiver.named_children:
        if param.type == "parameter_declaration":
            type_node = param.child_by_field_name("type")
            if not type_node:
                continue
            # Dereference pointer: *Server → Server
            if type_node.type == "pointer_type":
                inner = type_node.named_children[0] if type_node.named_children else None
                if inner:
                    type_node = inner
            return type_node.text.decode("utf-8", errors="replace")
    return ""
