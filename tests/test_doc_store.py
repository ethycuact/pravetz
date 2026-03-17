"""Tests for doc store: store_doc, search_docs, list_doc_sources, delete_doc_source.

Uses mocked embeddings so no sentence-transformers model is loaded in CI.
"""

import pytest

from data import doc_store as doc_store_mod
from data.doc_store import chunk_document, search_docs, store_doc


@pytest.fixture(autouse=True)
def mock_embeddings(monkeypatch):
    """Fake embeddings so we don't load the real model. Patch where used (doc_store)."""
    fake_dim = 384

    def fake_encode(text: str):
        h = sum(ord(c) for c in text) % 10000
        return [float((h + i) % 100) / 100.0 for i in range(fake_dim)]

    def fake_encode_many(texts: list):
        return [fake_encode(t) for t in texts]

    monkeypatch.setattr(doc_store_mod, "encode", fake_encode)
    monkeypatch.setattr(doc_store_mod, "encode_many", fake_encode_many)


def test_store_doc_creates_source_and_chunks(db):
    # Chunks must be >= MIN_CHUNK_CHARS (100) to be kept
    intro = "x" * 110
    api = "y" * 110
    text = f"## Introduction\n\n{intro}\n\n## API\n\n{api}"
    source_id, count = store_doc(db, "TestDoc", text)
    assert source_id
    assert count >= 1
    rows = db.doc_list_sources()
    assert any(r[1] == "TestDoc" for r in rows)


def test_search_docs_returns_hits(db):
    body = "Use HMAC for signing requests. " * 10  # >= 100 chars
    text = f"## Auth\n\n{body}"
    store_doc(db, "AuthDoc", text)
    hits = search_docs(db, "HMAC signing", k=5)
    assert len(hits) >= 1
    chunk_id, source_id, title, snippet, score = hits[0]
    assert chunk_id and source_id and snippet


def test_delete_doc_source_removes_source(db):
    store_doc(db, "ToDelete", "Section\n\n" + "Content here. " * 10)
    sid = db.doc_get_source_id_by_name("ToDelete")
    assert sid is not None
    db.doc_delete_source(sid)
    db.commit()
    assert db.doc_get_source_id_by_name("ToDelete") is None


def test_chunk_document_splits_by_headers():
    # Each section must be >= MIN_CHUNK_CHARS (100) to be kept as its own chunk
    para_one = "Content for section one. " * 5  # 120 chars
    para_two = "Content for section two. " * 5
    text = f"## One\n\n{para_one}\n\n## Two\n\n{para_two}"
    chunks = chunk_document(text)
    assert len(chunks) >= 1
    titles = [c[0] for c in chunks]
    assert "One" in titles or "Two" in titles or any("One" in str(t) or "Two" in str(t) for t in titles)
