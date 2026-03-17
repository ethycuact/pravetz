"""
Document storage and vector search over stored docs (APIs, libs, etc.).

Chunks by markdown-style headers and paragraph boundaries; embeds with
sentence-transformers; stores in IndexDB doc_sources / doc_chunks.

Supports fetching docs from URLs or local paths and parsing chunk text
into structured blocks (headings, paragraphs, code, lists) for easier
model consumption.
"""

import re
from dataclasses import dataclass
from typing import List, Tuple

from data.embeddings import encode_many, pack_embedding, unpack_embedding, encode, cosine_similarity
from indexing.utils import sha256_text


@dataclass(frozen=True)
class ParsedBlock:
    """A single logical block in a doc chunk for model-friendly consumption."""

    block_type: str  # "heading" | "paragraph" | "code_block" | "list"
    content: str
    level: int = 0  # heading level (1–6) when block_type == "heading"


def parse_chunk_for_model(text: str) -> List[ParsedBlock]:
    """Parse chunk text into typed blocks (heading, paragraph, code_block, list).

    Makes it easier for a model to reason over structure (sections, code,
    lists) instead of raw markdown.
    """
    text = text.strip()
    if not text:
        return []

    blocks: List[ParsedBlock] = []
    # Split by fenced code blocks first to avoid interpreting their content
    parts = re.split(r"(```[\s\S]*?```)", text)
    for i, part in enumerate(parts):
        part = part.strip()
        if not part:
            continue
        if part.startswith("```"):
            # Code block: keep as-is, drop leading/trailing ```
            inner = part
            if inner.startswith("```"):
                first_nl = inner.find("\n")
                if first_nl != -1:
                    inner = inner[first_nl + 1 :]
            if inner.endswith("```"):
                inner = inner[:-3].rstrip()
            blocks.append(ParsedBlock(block_type="code_block", content=inner))
            continue
        # Process non-code as lines
        lines = part.split("\n")
        j = 0
        while j < len(lines):
            line = lines[j]
            stripped = line.strip()
            if not stripped:
                j += 1
                continue
            # Heading
            hm = re.match(r"^(#{1,6})\s+(.+)$", stripped)
            if hm:
                level = len(hm.group(1))
                blocks.append(
                    ParsedBlock(block_type="heading", content=hm.group(2).strip(), level=level)
                )
                j += 1
                continue
            # List (unordered or ordered)
            if re.match(r"^[\-\*]\s+", stripped) or re.match(r"^\d+\.\s+", stripped):
                list_lines = [stripped]
                j += 1
                while j < len(lines) and lines[j].strip() and (
                    re.match(r"^[\-\*]\s+", lines[j].strip())
                    or re.match(r"^\d+\.\s+", lines[j].strip())
                    or re.match(r"^\s+", lines[j])
                ):
                    list_lines.append(lines[j].strip() if lines[j].strip() else lines[j])
                    j += 1
                blocks.append(ParsedBlock(block_type="list", content="\n".join(list_lines)))
                continue
            # Paragraph: collect until blank line or next heading/list/code
            para_lines = [stripped]
            j += 1
            while j < len(lines):
                next_line = lines[j]
                if not next_line.strip():
                    j += 1
                    break
                if re.match(r"^#{1,6}\s+", next_line.strip()) or re.match(
                    r"^[\-\*]\s+", next_line.strip()
                ) or re.match(r"^\d+\.\s+", next_line.strip()):
                    break
                para_lines.append(next_line.strip())
                j += 1
            blocks.append(ParsedBlock(block_type="paragraph", content="\n".join(para_lines)))

    return blocks


def format_parsed_for_model(
    blocks: List[ParsedBlock],
    *,
    max_chars: int | None = None,
    include_types: bool = False,
) -> str:
    """Format parsed blocks into a single string suitable for model context.

    If include_types is True, prefixes each block with [heading], [paragraph], etc.
    If max_chars is set, truncates the output (by dropping trailing blocks) to fit.
    """
    out: List[str] = []
    n = 0
    for b in blocks:
        if include_types:
            seg = f"[{b.block_type}]\n{b.content}"
        else:
            if b.block_type == "heading":
                seg = "#" * b.level + " " + b.content
            elif b.block_type == "code_block":
                seg = "```\n" + b.content + "\n```"
            else:
                seg = b.content
        if max_chars is not None and n + len(seg) + 1 > max_chars:
            remainder = max_chars - n - 20
            if remainder > 0:
                out.append(seg[: remainder] + "\n...")
            break
        out.append(seg)
        n += len(seg) + 1
    return "\n\n".join(out)


# Max characters per chunk so embeddings stay within model limits
MAX_CHUNK_CHARS = 2000
MIN_CHUNK_CHARS = 100


def chunk_document(text: str) -> List[Tuple[str | None, str]]:
    """Split document into (title, chunk_text) pairs.

    Uses markdown ## headers as section boundaries; then splits by double
    newlines. Merges small fragments and splits oversized blocks.
    """
    text = text.strip()
    if not text:
        return []

    # Split by markdown headers (## or ### etc.) keeping the header line with the section
    parts: List[Tuple[str | None, str]] = []
    current_title: str | None = None
    current_block: List[str] = []

    def flush():
        if current_block:
            block_text = "\n\n".join(current_block).strip()
            if block_text:
                parts.append((current_title, block_text))

    for line in text.split("\n"):
        header_match = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if header_match:
            flush()
            current_title = header_match.group(2).strip()
            current_block = [line]
        else:
            if not line.strip() and current_block:
                # Double newline → potential boundary
                block_text = "\n\n".join(current_block).strip()
                if len(block_text) >= MAX_CHUNK_CHARS:
                    flush()
                    current_block = []
                else:
                    current_block.append(line)
            else:
                current_block.append(line)

    flush()

    # If no headers were found, split by paragraph
    if len(parts) <= 1 and parts and len(parts[0][1]) > MAX_CHUNK_CHARS:
        title, big = parts[0]
        parts = []
        for para in re.split(r"\n\s*\n", big):
            para = para.strip()
            if not para:
                continue
            if len(para) > MAX_CHUNK_CHARS:
                # Hard split by line
                buf = []
                n = 0
                for p in para.split("\n"):
                    if n + len(p) + 1 > MAX_CHUNK_CHARS and buf:
                        parts.append((title, "\n".join(buf)))
                        buf = []
                        n = 0
                    buf.append(p)
                    n += len(p) + 1
                if buf:
                    parts.append((title, "\n".join(buf)))
            else:
                parts.append((title, para))

    # Merge tiny chunks
    merged: List[Tuple[str | None, str]] = []
    acc_title: str | None = None
    acc_text: List[str] = []

    for title, chunk in parts:
        if acc_text and len("\n\n".join(acc_text)) + len(chunk) + 2 <= MAX_CHUNK_CHARS and (not acc_title or acc_title == title):
            acc_text.append(chunk)
        else:
            if acc_text:
                merged.append((acc_title, "\n\n".join(acc_text)))
            acc_title = title
            acc_text = [chunk] if len(chunk) >= MIN_CHUNK_CHARS else []

    if acc_text:
        merged.append((acc_title, "\n\n".join(acc_text)))

    return merged


def store_doc(
    db,
    name: str,
    text: str,
    url: str | None = None,
    version: str | None = None,
) -> Tuple[str, int]:
    """Chunk *text*, embed each chunk, and store under a new doc source.

    Returns (source_id, number_of_chunks). Replaces any existing source with
    the same source_id (derived from name).
    """
    source_id = sha256_text(f"doc:{name}:{url or ''}:{version or ''}")[:16]
    db.doc_replace_source(source_id, name, url, version)
    db.doc_delete_chunks_for_source(source_id)

    chunks = chunk_document(text)
    if not chunks:
        db.commit()
        return source_id, 0

    texts = [t for _, t in chunks]
    embeddings = encode_many(texts)

    rows: List[Tuple[str, str, str | None, str, bytes]] = []
    for i, ((title, chunk_text), emb) in enumerate(zip(chunks, embeddings)):
        chunk_id = sha256_text(f"{source_id}:{i}:{chunk_text}")[:24]
        rows.append((chunk_id, source_id, title, chunk_text, pack_embedding(emb)))

    db.doc_insert_chunks(rows)
    db.commit()
    return source_id, len(rows)


def search_docs(
    db,
    query: str,
    source_id: str | None = None,
    k: int = 10,
    parsed_for_model: bool = False,
    snippet_max_chars: int | None = 2000,
) -> List[Tuple[str, str, str | None, str, float]]:
    """Vector similarity search over doc chunks.

    Returns list of (chunk_id, source_id, title, text, score) sorted by score descending.
    If parsed_for_model is True, text is formatted from parsed blocks (headings, paragraphs,
    code, lists) for easier model consumption; snippet_max_chars caps each snippet length.
    """
    chunks = db.doc_get_all_chunks(source_id=source_id)
    if not chunks:
        return []

    query_vec = encode(query)
    scored: List[Tuple[str, str, str | None, str, float]] = []
    for chunk_id, sid, title, text, blob in chunks:
        vec = unpack_embedding(blob)
        score = cosine_similarity(query_vec, vec)
        if parsed_for_model:
            blocks = parse_chunk_for_model(text)
            text = format_parsed_for_model(blocks, max_chars=snippet_max_chars)
        elif snippet_max_chars is not None and len(text) > snippet_max_chars:
            text = text[: snippet_max_chars] + "\n..."
        scored.append((chunk_id, sid, title, text, score))

    scored.sort(key=lambda x: x[4], reverse=True)
    return scored[: max(1, min(k, 50))]


def fetch_and_store_doc(
    db,
    name: str,
    url: str | None = None,
    path: str | None = None,
    version: str | None = None,
    *,
    fetch_timeout: float = 30.0,
) -> Tuple[str, int]:
    """Fetch document from URL or local path, then chunk, embed, and store.

    Exactly one of url or path must be provided.

    Returns (source_id, number_of_chunks). Raises ValueError if both or
    neither of url/path are set, or on fetch failure.
    """
    if (url is None) == (path is None):
        raise ValueError("Provide exactly one of url or path")

    if url is not None:
        from data.doc_fetch import fetch_from_url
        text, _ = fetch_from_url(url, timeout=fetch_timeout)
        effective_url = url
    else:
        from data.doc_fetch import fetch_from_path
        text = fetch_from_path(path)
        effective_url = None

    return store_doc(db, name, text, url=effective_url, version=version)
