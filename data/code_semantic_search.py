"""
Semantic search over indexed code chunks.

Uses the same sentence-transformers model as the doc store. Chunk text is
truncated before embedding to stay within model limits. Embeddings are
stored in chunk_embeddings and computed during indexing.
"""

from data.embeddings import encode, encode_many, pack_embedding, unpack_embedding, cosine_similarity
from data.records import Chunk
from db.index_db import IndexDB

# Max characters per chunk for embedding (model has limited context)
MAX_CODE_CHUNK_CHARS = 2000


def _text_for_embedding(text: str) -> str:
    """Truncate chunk text so it fits the embedding model."""
    if len(text) <= MAX_CODE_CHUNK_CHARS:
        return text
    return text[:MAX_CODE_CHUNK_CHARS]


def embed_chunks(chunks: list[Chunk]) -> list[tuple[str, bytes]]:
    """Compute embeddings for chunks and return (chunk_id, blob) rows.

    Does not touch the DB; used by parallel indexer workers. Caller
    inserts rows via db.chunk_embeddings_insert(rows).
    """
    if not chunks:
        return []
    texts = [_text_for_embedding(c.text) for c in chunks]
    embeddings = encode_many(texts)
    return [(c.chunk_id, pack_embedding(emb)) for c, emb in zip(chunks, embeddings)]


def embed_chunks_and_store(db: IndexDB, chunks: list[Chunk]) -> int:
    """Embed the given code chunks and insert into chunk_embeddings.

    Called from the indexer after chunks are written. Returns the number
    of chunks embedded.
    """
    rows = embed_chunks(chunks)
    if rows:
        db.chunk_embeddings_insert(rows)
    return len(rows)


def semantic_code_search(db: IndexDB, query: str, k: int = 10) -> list[tuple[str, float]]:
    """Vector similarity search over code chunks.

    Returns list of (chunk_id, score) sorted by score descending.
    If no embeddings exist (e.g. index built before semantic was added),
    returns an empty list.
    """
    rows = db.chunk_embeddings_get_all()
    if not rows:
        return []

    query_vec = encode(query)
    scored: list[tuple[str, float]] = []
    for chunk_id, blob in rows:
        vec = unpack_embedding(blob)
        score = cosine_similarity(query_vec, vec)
        scored.append((chunk_id, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[: max(1, min(k, 50))]
