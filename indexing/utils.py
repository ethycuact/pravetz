import hashlib
import re
from pathlib import Path


def sha256_bytes(data: bytes) -> str:
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def sha256_text(s: str) -> str:
    return sha256_bytes(s.encode("utf-8", errors="replace"))


def safe_read_text(p: Path) -> str:
    # Keep it simple; you can add chardet/charset detection if needed
    return p.read_text(encoding="utf-8", errors="replace")


def tokenize_for_lexical(text: str) -> list[str]:
    # Very simple tokenizer good enough for BM25 baseline
    # Splits snake_case and CamelCase-ish, keeps identifiers & words
    raw = re.findall(r"[A-Za-z_][A-Za-z_0-9]*", text)
    tokens: list[str] = []
    for t in raw:
        tokens.append(t.lower())
        # split snake_case
        if "_" in t:
            tokens.extend([p.lower() for p in t.split("_") if p])
    return tokens
