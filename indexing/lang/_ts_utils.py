"""
Shared utilities for all tree-sitter-based language indexers.

Central concepts
----------------
_Def
    Intermediate representation of a single named definition (function, class,
    struct, impl block, …) extracted from a syntax tree.  Children represent
    nested definitions (methods inside a class, functions inside an impl, …).

make_chunks_and_symbols
    Converts a list of _Def objects (plus the file's source lines) into the
    Chunk / Symbol records the rest of the pipeline expects.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tree_sitter import Node

from data.records import Chunk, Symbol
from indexing.utils import sha256_text

# ---------------------------------------------------------------------------
# Raw call reference (pre-linking, no chunk ID yet)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _RawCall:
    callee_name: str  # bare function/method name, e.g. "finalize"
    line: int         # 1-indexed
    kind: str         # "call" | "new"

# ---------------------------------------------------------------------------
# Intermediate representation
# ---------------------------------------------------------------------------

@dataclass
class _Def:
    kind: str           # "function" | "class" | "method" | "struct" | "impl" | "interface" | "enum"
    name: str           # fully-qualified symbol name, e.g. "Server.Start"
    start_line: int     # 1-indexed, inclusive
    end_line: int       # 1-indexed, inclusive
    signature: str      # declaration line (best-effort)
    doc: str            # docstring / leading comment (may be empty)
    children: list[_Def] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Chunk / Symbol builder
# ---------------------------------------------------------------------------

def make_chunks_and_symbols(
    path: str,
    lines: list[str],
    defs: list[_Def],
) -> tuple[list[Chunk], list[Symbol]]:
    """Convert extracted _Def objects into Chunk and Symbol records.

    A header chunk (imports, top-level constants/type aliases, anything before
    the first definition) is prepended when it contains non-blank content.
    """
    chunks: list[Chunk] = []
    symbols: list[Symbol] = []

    # Header chunk: everything before the first top-level definition
    if defs:
        first_line = defs[0].start_line
        if first_line > 1:
            header_text = "\n".join(lines[: first_line - 1]).strip()
            if header_text:
                content_hash = sha256_text(header_text)
                chunk_id = sha256_text(f"{path}:header:{content_hash}")
                chunks.append(
                    Chunk(chunk_id, path, 1, first_line - 1, "header", None, header_text, content_hash)
                )

    for d in defs:
        _append_def(path, lines, d, chunks, symbols)

    return chunks, symbols


def _append_def(
    path: str,
    lines: list[str],
    d: _Def,
    chunks: list[Chunk],
    symbols: list[Symbol],
) -> None:
    text = "\n".join(lines[d.start_line - 1 : d.end_line]).rstrip()
    content_hash = sha256_text(text)
    chunk_id = sha256_text(f"{path}:{d.kind}:{d.start_line}:{d.end_line}:{content_hash}")

    chunks.append(
        Chunk(chunk_id, path, d.start_line, d.end_line, d.kind, d.name or None, text, content_hash)
    )
    if d.name:
        symbols.append(
            Symbol(
                symbol_id=sha256_text(f"{path}:{d.name}:{d.start_line}"),
                name=d.name,
                kind=d.kind,
                path=path,
                line=d.start_line,
                signature=d.signature,
                doc=d.doc,
            )
        )

    for child in d.children:
        _append_def(path, lines, child, chunks, symbols)


# ---------------------------------------------------------------------------
# Node helpers (used by language-specific indexers)
# ---------------------------------------------------------------------------

def node_text(node: Node, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def signature_line(node: Node, source_bytes: bytes, max_len: int = 200) -> str:
    """Return the first non-empty line of *node* — its declaration header."""
    raw = source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
    first = raw.split("\n")[0].rstrip("{").strip()
    return first[:max_len]


def py_docstring(node: Node, source_bytes: bytes) -> str:
    """Extract a Python docstring from the first statement of a body/block."""
    body = node.child_by_field_name("body")
    if not body:
        return ""
    for child in body.named_children:
        if child.type == "expression_statement":
            for sub in child.named_children:
                if sub.type == "string":
                    raw = source_bytes[sub.start_byte : sub.end_byte].decode("utf-8", errors="replace").strip()
                    for q in ('"""', "'''", '"', "'"):
                        if raw.startswith(q) and raw.endswith(q) and len(raw) > 2 * len(q):
                            return raw[len(q) : -len(q)].strip()
                    return raw
        break  # docstring must be the first statement
    return ""


_COMMENT_STRIP_RE = re.compile(
    r"^(\s*///?|/\*+|\*+/|\*\s?|#\s?)",
    re.MULTILINE,
)

_COMMENT_TYPES = frozenset(
    {"comment", "line_comment", "block_comment", "doc_comment", "multiline_comment"}
)


def preceding_comments(node: Node, source_bytes: bytes) -> str:
    """Return the text of consecutive comment nodes immediately before *node*."""
    parent = node.parent
    if not parent:
        return ""

    siblings = list(parent.named_children)
    idx = next((i for i, c in enumerate(siblings) if c.id == node.id), -1)
    if idx <= 0:
        return ""

    # Walk backwards collecting contiguous comment siblings
    lines: list[str] = []
    i = idx - 1
    while i >= 0 and siblings[i].type in _COMMENT_TYPES:
        raw = source_bytes[siblings[i].start_byte : siblings[i].end_byte].decode(
            "utf-8", errors="replace"
        )
        lines.insert(0, raw)
        i -= 1

    if not lines:
        return ""

    # Strip comment markers line-by-line
    cleaned = []
    for line in "\n".join(lines).splitlines():
        cleaned.append(_COMMENT_STRIP_RE.sub("", line).strip())

    return "\n".join(l for l in cleaned if l).strip()


# ---------------------------------------------------------------------------
# Call-graph extraction
# ---------------------------------------------------------------------------

# Node types that are leaf identifiers in call-target positions
_LEAF_IDENT_TYPES: frozenset[str] = frozenset({
    "identifier",
    "field_identifier",
    "property_identifier",
    "type_identifier",
})


def _callee_name_from_fn_node(fn_node: Node) -> str | None:
    """Extract the bare callee name from a call's function/expression field.

    Works for all languages by taking the rightmost leaf identifier:
      identifier            → the name itself
      obj.method            → "method"
      Vec::new              → "new"
      std::fs::read         → "read"
      Math.sqrt             → "sqrt"
    """
    if fn_node.type in _LEAF_IDENT_TYPES:
        return fn_node.text.decode("utf-8", errors="replace")

    # Walk named children right-to-left, return the first leaf identifier
    for child in reversed(fn_node.named_children):
        if child.type in _LEAF_IDENT_TYPES:
            return child.text.decode("utf-8", errors="replace")
        # One level deeper (e.g. scoped_identifier → scoped_identifier → identifier)
        for grandchild in reversed(child.named_children):
            if grandchild.type in _LEAF_IDENT_TYPES:
                return grandchild.text.decode("utf-8", errors="replace")

    return None


@dataclass(frozen=True)
class _CallSpec:
    """Describes which tree-sitter node type represents a call in a given language."""
    node_type: str   # e.g. "call_expression"
    fn_field: str    # field name that holds the callee expression
    kind: str        # "call" or "new"


def extract_calls_from_tree(
    root: Node,
    src: bytes,
    specs: list[_CallSpec],
    py_new_heuristic: bool = False,
) -> list[_RawCall]:
    """Walk *root* recursively and collect all call sites matching *specs*.

    Args:
        root:               Root node of the parsed tree.
        src:                Raw source bytes (for text extraction).
        specs:              Language-specific call node descriptions.
        py_new_heuristic:   If True, treat calls to CamelCase identifiers as
                            kind="new" (Python instantiation heuristic).
    """
    spec_map: dict[str, _CallSpec] = {s.node_type: s for s in specs}
    results: list[_RawCall] = []

    def _walk(node: Node) -> None:
        spec = spec_map.get(node.type)
        if spec:
            fn_node = node.child_by_field_name(spec.fn_field)
            if fn_node:
                name = _callee_name_from_fn_node(fn_node)
                if name and len(name) > 1:  # filter single-char noise
                    kind = spec.kind
                    if py_new_heuristic and kind == "call" and name[0].isupper():
                        kind = "new"
                    results.append(_RawCall(
                        callee_name=name,
                        line=node.start_point.row + 1,
                        kind=kind,
                    ))
        for child in node.named_children:
            _walk(child)

    _walk(root)
    return results
