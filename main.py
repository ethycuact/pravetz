"""CLI entry point: index a repository from the command line."""

import sys
from pathlib import Path

from db.index_db import IndexDB
from indexing.runner import run_index

DB_PATH = "code_index.sqlite"
REPO_PATH = Path(__file__).parent.resolve()

if __name__ == "__main__":
    repo = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else REPO_PATH
    db = IndexDB(DB_PATH)
    result = run_index(repo, db, db_path=DB_PATH, verbose=True)
    db.close()
    print(result)
