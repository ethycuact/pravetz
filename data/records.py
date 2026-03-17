from dataclasses import dataclass
from typing import Optional




@dataclass(frozen=True)
class FileRecord:
    path: str  # repo-relative path
    abs_path: str  # absolute path
    mtime: float
    size: int
    sha256: str  # file content hash


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    path: str
    start_line: int
    end_line: int
    kind: str  # "header", "function", "class", "method"
    symbol: Optional[str]
    text: str
    content_hash: str


@dataclass(frozen=True)
class Symbol:
    symbol_id: str
    name: str  # e.g. "apply_discount", "BillingService.total"
    kind: str  # function/class/method
    path: str
    line: int
    signature: str  # best-effort
    doc: str


@dataclass(frozen=True)
class CallRef:
    usage_id: str        # sha256(caller_path + callee_name + str(line) + kind)
    callee_name: str     # bare function/method name being called, e.g. "finalize"
    caller_path: str     # repo-relative path of the calling file
    caller_chunk_id: str # chunk that contains this call site (empty string if unknown)
    line: int            # 1-indexed line of the call
    kind: str            # "call" | "new"
