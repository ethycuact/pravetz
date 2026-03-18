"""
Dense embeddings for doc search using sentence-transformers.

Model: all-MiniLM-L6-v2 (384 dimensions). Loaded lazily on first encode.
BLOBs are packed float32 (struct.pack) for storage in SQLite.
"""

import os
import struct
from typing import List

# Quiet HF Hub unless user set verbosity (avoids "unauthenticated requests" etc. for public models)
if "HF_HUB_VERBOSITY" not in os.environ:
    os.environ["HF_HUB_VERBOSITY"] = "error"

# Lazy singleton
_model = None
_DIM = 384
_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(_MODEL_NAME)
    return _model


def embed_dim() -> int:
    return _DIM


def encode(text: str) -> List[float]:
    """Encode a single string to a list of 384 floats."""
    model = _get_model()
    vec = model.encode(text, convert_to_numpy=True, normalize_embeddings=True)
    return vec.astype("float32").tolist()


def encode_many(texts: List[str]) -> List[List[float]]:
    """Encode a batch of strings; more efficient than repeated encode()."""
    if not texts:
        return []
    model = _get_model()
    arr = model.encode(texts, convert_to_numpy=True, normalize_embeddings=True)
    return arr.astype("float32").tolist()


def pack_embedding(embedding: List[float]) -> bytes:
    """Pack a list of float32 into the BLOB format stored in SQLite."""
    return struct.pack(f"{len(embedding)}f", *embedding)


def unpack_embedding(blob: bytes) -> List[float]:
    """Unpack a BLOB from SQLite into a list of floats."""
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def cosine_similarity(a: List[float], b: List[float]) -> float:
    """Cosine similarity between two unit-length vectors (assumes normalized)."""
    return sum(x * y for x, y in zip(a, b))
