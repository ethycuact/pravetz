from db.index_db import IndexDB
from indexing.utils import tokenize_for_lexical


def bm25_search(db: IndexDB, query: str, k: int = 10) -> list[tuple[str, float]]:
    """
    Returns list of (chunk_id, score).
    Very small BM25-like scoring computed via SQL + Python.
    """
    q_tokens = tokenize_for_lexical(query)
    if not q_tokens:
        return []

    conn = db.conn

    # corpus size
    N = conn.execute("SELECT COUNT(*) FROM lex_docs").fetchone()[0]
    if N == 0:
        return []

    # get candidate postings
    # For speed: fetch postings for all query terms
    placeholders = ",".join("?" for _ in q_tokens)
    rows = conn.execute(
        f"SELECT term, doc_id, tf FROM lex_terms WHERE term IN ({placeholders})",
        tuple(q_tokens),
    ).fetchall()

    # document frequency per term
    df: dict[str, int] = {}
    for term, doc_id, tf in rows:
        df[term] = df.get(term, 0) + 1

    # compute doc length (token count) for candidate docs
    # (simple approximation: sum tf across all terms in that doc)
    doc_tf_sum: dict[int, int] = {}
    for term, doc_id, tf in rows:
        doc_tf_sum[doc_id] = doc_tf_sum.get(doc_id, 0) + tf

    avgdl = 0.0
    if doc_tf_sum:
        avgdl = sum(doc_tf_sum.values()) / float(len(doc_tf_sum))
    else:
        avgdl = 1.0

    # BM25 parameters
    k1 = 1.2
    b = 0.75

    # score candidates
    scores: dict[int, float] = {}
    for term, doc_id, tf in rows:
        dfi = df.get(term, 1)
        # IDF with smoothing
        idf = max(0.0, ( (N - dfi + 0.5) / (dfi + 0.5) ))
        # ln-ish scaling without importing math.log (optional; you can replace with log)
        # Keep it monotonic: use simple log1p-like approx
        # If you want, replace with: idf = math.log((N - dfi + 0.5)/(dfi + 0.5) + 1)
        idf = idf / (idf + 1.0)

        dl = doc_tf_sum.get(doc_id, 1)
        denom = tf + k1 * (1 - b + b * (dl / (avgdl or 1.0)))
        score = idf * ((tf * (k1 + 1)) / (denom or 1.0))

        scores[doc_id] = scores.get(doc_id, 0.0) + score

    # map doc_id -> chunk_id
    doc_ids = list(scores.keys())
    placeholders = ",".join("?" for _ in doc_ids)
    mapping = {}
    for doc_id, chunk_id in conn.execute(
        f"SELECT doc_id, chunk_id FROM lex_docs WHERE doc_id IN ({placeholders})",
        tuple(doc_ids),
    ).fetchall():
        mapping[int(doc_id)] = str(chunk_id)

    ranked = sorted(((mapping[d], s) for d, s in scores.items() if d in mapping), key=lambda x: x[1], reverse=True)
    return ranked[:k]