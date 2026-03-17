"""
Fetch documentation content from URLs or local paths.

Supports HTTP/HTTPS (with optional HTML → markdown conversion) and
local file paths. Used as the first step before parsing and storing docs.
"""

from pathlib import Path
from typing import Tuple

import httpx

try:
    import html2text
except ImportError:
    html2text = None  # type: ignore

DEFAULT_TIMEOUT = 30.0


def fetch_from_url(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    user_agent: str = "PravetzDocFetcher/1.0",
) -> Tuple[str, str | None]:
    """Fetch document content from a URL.

    For HTML responses, converts to markdown when html2text is available;
    otherwise returns stripped plain text.

    Returns:
        (content_text, content_type or None). content_type is the
        response Content-Type (e.g. "text/html", "text/markdown") or None.
    """
    headers = {"User-Agent": user_agent}
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        text = resp.text

    if "text/html" in content_type and text.strip():
        text = _html_to_doc_text(text)
    return text, content_type or None


def _html_to_doc_text(html: str) -> str:
    """Convert HTML to readable doc text (markdown if possible, else plain)."""
    if html2text is not None:
        h2t = html2text.HTML2Text()
        h2t.ignore_links = False
        h2t.ignore_images = True
        h2t.body_width = 0
        return h2t.handle(html)
    # Fallback: strip tags and collapse whitespace
    import re
    text = re.sub(r"<script[^>]*>[\s\S]*?</script>", "", html, flags=re.IGNORECASE)
    text = re.sub(r"<style[^>]*>[\s\S]*?</style>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def fetch_from_path(path: str | Path) -> str:
    """Read document content from a local file path.

    Raises:
        FileNotFoundError: if the path does not exist.
        IsADirectoryError: if the path is a directory.
    """
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"No such file: {path}")
    if p.is_dir():
        raise IsADirectoryError(f"Path is a directory: {path}")
    return p.read_text(encoding="utf-8", errors="replace")
