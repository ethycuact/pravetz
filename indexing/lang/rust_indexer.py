"""Rust language indexer — uses tree-sitter-rust."""

from tree_sitter import Language, Node, Parser
import tree_sitter_rust as _tsrust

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
    _CallSpec("method_call_expression", "method", "call"),
]

_LANG = Language(_tsrust.language())


class RustIndexer(LanguageIndexer):
    language_name = "Rust"
    extensions = frozenset({".rs"})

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
    if node.type == "function_item":
        return _extract_function(node, src, parent_name=None)

    if node.type == "struct_item":
        return _extract_named_item(node, src, "struct")

    if node.type == "enum_item":
        return _extract_named_item(node, src, "enum")

    if node.type == "trait_item":
        return _extract_named_item(node, src, "interface")

    if node.type == "impl_item":
        return _extract_impl(node, src)

    # mod foo { ... }  — recurse one level
    if node.type == "mod_item":
        return _extract_mod(node, src)

    return None


def _extract_function(node: Node, src: bytes, parent_name: str | None) -> _Def:
    name_node = node.child_by_field_name("name")
    local_name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"
    full_name = f"{parent_name}.{local_name}" if parent_name else local_name
    kind = "method" if parent_name else "function"

    # Signature: everything up to (but not including) the body block
    body = node.child_by_field_name("body")
    if body:
        sig_bytes = src[node.start_byte : body.start_byte].decode("utf-8", errors="replace").strip()
        sig = sig_bytes.split("\n")[0][:200]
    else:
        sig = signature_line(node, src)

    return _Def(
        kind=kind,
        name=full_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=sig,
        doc=preceding_comments(node, src),
    )


def _extract_named_item(node: Node, src: bytes, kind: str) -> _Def:
    name_node = node.child_by_field_name("name")
    name = name_node.text.decode("utf-8", errors="replace") if name_node else "<anonymous>"
    return _Def(
        kind=kind,
        name=name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=signature_line(node, src),
        doc=preceding_comments(node, src),
    )


def _extract_impl(node: Node, src: bytes) -> _Def:
    # impl Trait for Type  or  impl Type
    type_node = node.child_by_field_name("type")
    trait_node = node.child_by_field_name("trait")

    if type_node:
        type_name = type_node.text.decode("utf-8", errors="replace")
    else:
        type_name = "<unknown>"

    if trait_node:
        trait_name = trait_node.text.decode("utf-8", errors="replace")
        impl_name = f"{type_name}:{trait_name}"
        sig = f"impl {trait_name} for {type_name}"
    else:
        impl_name = type_name
        sig = f"impl {type_name}"

    # Collect function_items inside the declaration_list body
    methods: list[_Def] = []
    body = node.child_by_field_name("body")
    if body:
        for child in body.named_children:
            if child.type == "function_item":
                methods.append(_extract_function(child, src, parent_name=type_name))

    return _Def(
        kind="impl",
        name=impl_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=sig,
        doc=preceding_comments(node, src),
        children=methods,
    )


def _extract_mod(node: Node, src: bytes) -> _Def | None:
    """Inline mod foo { ... } — treat as a lightweight namespace wrapper."""
    name_node = node.child_by_field_name("name")
    if not name_node:
        return None
    mod_name = name_node.text.decode("utf-8", errors="replace")

    body = node.child_by_field_name("body")
    if not body:
        return None

    children: list[_Def] = []
    for child in body.named_children:
        d = _try_top_level(child, src)
        if d:
            # Prefix names with the module
            d.name = f"{mod_name}::{d.name}"
            children.append(d)

    return _Def(
        kind="struct",  # use "struct" as closest generic container kind
        name=mod_name,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        signature=f"mod {mod_name}",
        doc=preceding_comments(node, src),
        children=children,
    )
