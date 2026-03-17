"""C# language indexer — uses tree-sitter-c-sharp."""

from tree_sitter import Language, Node, Parser
import tree_sitter_c_sharp as _tscs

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
    _CallSpec("invocation_expression", "expression", "call"),
    _CallSpec("object_creation_expression", "type", "new"),
]

_LANG = Language(_tscs.language())

# Node types that declare a named type at any nesting level
_TYPE_DECL_KINDS: dict[str, str] = {
    "class_declaration":     "class",
    "record_declaration":    "class",
    "struct_declaration":    "struct",
    "interface_declaration": "interface",
    "enum_declaration":      "enum",
}

# Member kinds tracked inside a type body
_MEMBER_KINDS: frozenset[str] = frozenset({
    "method_declaration",
    "constructor_declaration",
    "operator_declaration",
    "conversion_operator_declaration",
})


class CSharpIndexer(LanguageIndexer):
    language_name = "C#"
    extensions = frozenset({".cs"})

    def __init__(self) -> None:
        self._parser = Parser(_LANG)

    def chunk_file(self, path: str, text: str) -> tuple[list[Chunk], list[Symbol]]:
        source = text.encode("utf-8", errors="replace")
        try:
            tree = self._parser.parse(source)
        except Exception:
            return [], []

        lines = text.splitlines()
        defs = _extract_compilation_unit(tree.root_node, source)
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

def _extract_compilation_unit(root: Node, src: bytes) -> list[_Def]:
    """Walk the compilation_unit, descending into namespace blocks."""
    defs: list[_Def] = []
    for node in root.named_children:
        if node.type == "namespace_declaration":
            # Recurse into namespace body without creating a chunk for the namespace itself
            body = node.child_by_field_name("body")
            if body:
                defs.extend(_extract_decl_list(body, src, qualifier=None))
        else:
            d = _try_type_decl(node, src, qualifier=None)
            if d:
                defs.append(d)
    return defs


def _extract_decl_list(decl_list: Node, src: bytes, qualifier: str | None) -> list[_Def]:
    """Extract type declarations from a declaration_list node."""
    defs: list[_Def] = []
    for node in decl_list.named_children:
        # Nested namespace
        if node.type == "namespace_declaration":
            body = node.child_by_field_name("body")
            if body:
                defs.extend(_extract_decl_list(body, src, qualifier=qualifier))
            continue
        d = _try_type_decl(node, src, qualifier=qualifier)
        if d:
            defs.append(d)
    return defs


def _try_type_decl(node: Node, src: bytes, qualifier: str | None) -> _Def | None:
    kind = _TYPE_DECL_KINDS.get(node.type)
    if not kind:
        return None

    name_node = node.child_by_field_name("name")
    if not name_node:
        return None
    local_name = name_node.text.decode("utf-8", errors="replace")
    full_name = f"{qualifier}.{local_name}" if qualifier else local_name

    # Collect member methods / constructors as children
    members: list[_Def] = []
    body = node.child_by_field_name("body")
    if body:
        for child in body.named_children:
            if child.type in _MEMBER_KINDS:
                members.append(_extract_member(child, src, parent_name=full_name))
            # Nested type declarations become child _Defs too
            elif child.type in _TYPE_DECL_KINDS:
                nested = _try_type_decl(child, src, qualifier=full_name)
                if nested:
                    members.append(nested)

    return _Def(
        kind=kind,
        name=full_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=_type_signature(node, src),
        doc=preceding_comments(node, src),
        children=members,
    )


def _extract_member(node: Node, src: bytes, parent_name: str) -> _Def:
    name_node = node.child_by_field_name("name")
    local_name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"
    full_name = f"{parent_name}.{local_name}"

    # Signature: everything up to (not including) the body block
    body = node.child_by_field_name("body")
    if body:
        sig_raw = src[node.start_byte : body.start_byte].decode("utf-8", errors="replace").strip()
        sig = sig_raw.split("\n")[0][:200]
    else:
        sig = signature_line(node, src)

    return _Def(
        kind="method",
        name=full_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=sig,
        doc=preceding_comments(node, src),
    )


def _type_signature(node: Node, src: bytes) -> str:
    """Return the type declaration header — everything before the opening brace."""
    body = node.child_by_field_name("body")
    if body:
        sig_raw = src[node.start_byte : body.start_byte].decode("utf-8", errors="replace").strip()
        return sig_raw.split("\n")[0][:200]
    return signature_line(node, src)
