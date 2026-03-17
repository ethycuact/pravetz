## Pravetz – Codebase Indexing MCP Server

Pravetz is an MCP server that **pre‑indexes a codebase into a SQLite database** and then exposes rich tools for **code discovery, architecture planning, documentation search, and task orchestration** to AI assistants like Cursor.

Instead of repeatedly streaming large repositories into context, Pravetz lets tools query a fast, structured index (files, chunks, symbols, call graph, documentation, tasks, and an architecture diagram).

---

## Goals

- **Code discovery for large repos**: Quickly find relevant files, functions, and code chunks without loading whole files.
- **Architecture‑aware planning**: Maintain a single architecture diagram and call‑graph so planner/architect agents can reason about structure instead of raw text.
- **Persistent knowledge store**: Ingest external documentation or your own notes once and query them later via semantic search.
- **Task pipeline for multi‑agent workflows**: Planner → executor → tester share a persistent task list and statuses.
- **Low‑friction integration with Cursor**: Run as a local MCP server and configure it once in Cursor; after that, tools are just available to agents.

---

## High‑level Architecture

- **Indexer CLI (`pravetz-index` / `main.py`)**
  - Scans a repository on disk.
  - Uses language‑specific parsers (Tree‑sitter) to:
    - Chunk source code into functions/classes/methods.
    - Extract symbol metadata (names, signatures, docstrings).
    - Build a call graph (who calls what, where).
  - Stores everything in a **SQLite** database (`code_index.sqlite`) via `IndexDB`.
  - Skips unchanged files automatically using content hashes, and can force reindex specific paths.

- **MCP Server (`pravetz-server` / `server.py`)**
  - Wraps the index in a `FastMCP` server named `pravetz`.
  - Manages **per‑thread DB connections** for safe concurrent tool calls.
  - Exposes tools grouped into:
    - **Code search / navigation** (`search_code`, `lookup_symbol`, `list_files`, `get_file_chunks`, `get_chunk`).
    - **Index maintenance** (`index_repo`, `force_reindex`).
    - **Call graph** (`find_usages`, `get_callers`, `get_callees`).
    - **Documentation store** (`store_doc`, `fetch_and_store_doc`, `search_docs`, `list_doc_sources`, `delete_doc_source`).
    - **Architecture diagram** (`get_architecture_diagram`, `update_architecture_diagram`).
    - **Task store** (`create_task`, `list_tasks`, `get_task`, `update_task_status`).

- **SQLite database (`code_index.sqlite`)**
  - Tables for:
    - Files and chunks (path, kind, line ranges, text).
    - Symbols and signatures.
    - Call graph usages (caller/callee, line, kind).
    - Lexical search index (BM25) and code chunk embeddings (semantic search).
    - Vector‑search doc store (sentence‑transformers + sqlite‑vec).
    - Architecture diagram (single full‑text record).
    - Tasks (description, plan summary, status, timestamps).

---

## Installation

### Prerequisites

- **Python**: 3.12 or newer.
- **OS**: macOS, Linux, or any environment where Python and SQLite are available.

### 1. Clone the repository

```bash
git clone https://github.com/your-org/pravetz.git
cd pravetz
```

### 2. Create and activate a virtual environment (recommended)

```bash
python3.12 -m venv .venv
source .venv/bin/activate  # macOS/Linux
```

### 3. Install the package in editable mode

```bash
pip install -e .
```

This makes the `pravetz-index` and `pravetz-server` console scripts available in your virtual environment (see `pyproject.toml`).

---

## Indexing a Repository

Pravetz needs a **pre‑built index** before the MCP tools can answer questions. You can index the same repo Pravetz lives in, or any other repo on disk.

### Option A: Using the `pravetz-index` CLI

```bash
# From inside the pravetz virtualenv
pravetz-index /absolute/path/to/your/repo
```

Behavior:

- Creates (or updates) a SQLite database called `code_index.sqlite` in the Pravetz project directory.
- Scans all supported source files under the repo:
  - Python, JavaScript/TypeScript, Go, Rust, C# (via Tree‑sitter grammars).
- Only re‑indexes files whose content has changed since the last run (based on hashes).

### Option B: Using `python main.py`

```bash
python main.py /absolute/path/to/your/repo
```

If you omit the argument, it indexes the Pravetz repo itself:

```bash
python main.py
```

Both flows call `indexing.runner.run_index`, which returns a summary like:

```text
Indexing complete.
  Repository : /absolute/path/to/your/repo
  Scanned    : 123 files
  Updated    : 42 files
  Unchanged  : 81 files (skipped)
  Database   : code_index.sqlite
```

---

## Running the MCP Server

### Basic command

After installation (and activating your virtualenv), you can run:

```bash
pravetz-server
```

or directly:

```bash
python server.py
```

By default the server looks for `code_index.sqlite` next to `server.py`. You can override the path via the `PRAVETZ_DB` environment variable.

```bash
export PRAVETZ_DB=/absolute/path/to/code_index.sqlite
pravetz-server
```

### Example Cursor MCP configuration

In `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "pravetz": {
      "command": "/absolute/path/to/pravetz/.venv/bin/python",
      "args": ["/absolute/path/to/pravetz/server.py"],
      "env": {
        "PRAVETZ_DB": "/absolute/path/to/code_index.sqlite"
      }
    }
  }
}
```

Adjust the paths to your local checkout and virtualenv. Once configured, restart Cursor so it picks up the new MCP server.

---

## Exposed Tools and Typical Workflows

This section focuses on **how to use Pravetz conceptually** from an AI assistant (e.g. Planner/Architect/Executor/Tester agents in Cursor). All of these are MCP tools defined in `server.py`.

### 1. Code search and navigation

- **`search_code(query, k=10)`**: BM25 lexical search over indexed chunks.
  - Use for “find where we validate JWTs”, “Stripe webhook signature verification”, etc.
  - Returns path, line range, kind (function/class/method), optional symbol name, and a code snippet.
- **`search_code_semantic(query, k=10)`**: Semantic (vector) search over code chunks by meaning.
  - Use natural-language queries like “where do we validate user input” or “error handling for HTTP”.
  - Embeddings are built during indexing; re-run `index_repo` to populate if you added this feature later.
- **`lookup_symbol(name, kind=None)`**: Symbol lookup by name (function/class/method).
  - Useful when you know a function like `finalize_order` exists but not where.
- **`list_files()`**: Lists all indexed files with size and chunk counts.
  - Good for initial repo discovery.
- **`get_file_chunks(path)`**: Shows how a file is chunked (line ranges, kinds, symbol names).
  - Use this before fetching a specific chunk.
- **`get_chunk(chunk_id)`**: Retrieve full source for a specific chunk ID (from `search_code` / `get_file_chunks` output).

**Typical usage pattern**:

1. Call `list_files` to see what’s indexed.
2. Call `search_code("session middleware", k=10)` to find relevant areas.
3. For an interesting hit, call `get_chunk(chunk_id)` to see the full function/class.

### 2. Index maintenance

- **`index_repo(repo_path)`**:
  - Run from an agent to index or re‑index a repo (same behavior as the CLI, but driven via MCP).
- **`force_reindex(target_path, repo_path=None)`**:
  - Force re‑parse a specific file or directory, ignoring the hash cache.
  - Useful after large refactors, parser upgrades, or manual DB edits.

### 3. Call graph analysis

- **`find_usages(name, kind=None, k=30)`**:
  - Lists all call sites where a given function/method name is called.
  - Use for impact analysis (“who calls `apply_discount`?”).
- **`get_callers(symbol_name, k=25)`**:
  - Shows which named symbols (functions/methods) call a given symbol.
- **`get_callees(symbol_name)`**:
  - Shows what a symbol calls inside its body.

These tools are ideal for **architecture‑level reasoning**, like understanding dependency directions or identifying high‑fan‑out functions.

### 4. Documentation store (vector search)

Pravetz can store arbitrary documentation and query it with semantic search:

- **`store_doc(name, text, url=None, version=None)`**:
  - Store markdown or plain text under a short name (e.g. `"Stripe API 2025-10"`).
- **`fetch_and_store_doc(name, url=None, path=None, version=None)`**:
  - Fetch from a URL or local file and store in one step (HTML is converted to markdown).
- **`search_docs(query, source_name=None, k=10, parsed_for_model=True)`**:
  - Semantic search across stored docs (using sentence‑transformers + sqlite‑vec).
  - Use for “how do I sign Binance futures requests?”, “rate limits for GitHub REST API”, etc.
- **`list_doc_sources()`** and **`delete_doc_source(name)`**:
  - Manage stored documentation sets.

Typical flow:

1. Ingest docs once with `fetch_and_store_doc` or `store_doc`.
2. During planning or coding, call `search_docs("how to refresh OAuth token", source_name="Provider X")`.

### 5. Architecture diagram

To help Planner/Architect agents produce structure‑aware plans:

- **`get_architecture_diagram()`**:
  - Returns the stored architecture document (markdown).
  - If none exists, returns guidance on creating one.
- **`update_architecture_diagram(text)`**:
  - Store or replace the full architecture diagram.
  - Also keeps a synchronized, searchable copy in the doc store under the name `"Codebase architecture"`.

Suggested sections (already documented in the tool):

- Overview
- Layers / components
- Key files and roles
- Data flow
- Dependencies
- Conventions (config, naming, testing)

### 6. Task pipeline (Planner → Executor → Tester)

Pravetz includes a lightweight task store so multi‑agent workflows can coordinate:

- **`create_task(description, plan_summary, status="pending")`**:
  - Used by the **planner** to create tasks.
  - `status` can be:
    - `draft`: planner WIP, not ready yet.
    - `pending`: ready for executor to pick (default).
- **`list_tasks(status=None, limit=50)`**:
  - Executors filter by `pending` or `returned`.
  - Testers filter by `ready_for_test`.
- **`get_task(task_id)`**:
  - Load full description and plan summary for a specific task.
- **`update_task_status(task_id, status)`**:
  - Executor: `in_progress` → `ready_for_test`.
  - Tester: `done` or `returned`.

This enables a robust loop:

1. Planner analyzes repo via Pravetz tools + architecture diagram and creates tasks.
2. Executor picks tasks, edits code (outside Pravetz), and updates status to `ready_for_test`.
3. Tester runs checks, marks `done` or `returned`, and executor re‑picks returned tasks.

---

## Cursor agents: what each is good for

Pravetz is designed to work with a **four‑agent pipeline** in Cursor: **Architect → Planner → Executor → Tester**. Each agent has a spec in `.cursor/agents/` (`architect.md`, `planner.md`, `executor.md`, `tester.md`). Below is what each agent is good for and when to use it, with examples from a real workflow (adding Kraken Spot support to an infrastructure repo).

### Pipeline order

| Step | Agent      | Role |
|------|------------|------|
| 1    | **Architect** | (Optional, on demand.) Evaluates the codebase and updates the architecture diagram. Does **not** create tasks. Run before planning or after big refactors. |
| 2    | **Planner**   | Reads the architecture and the user request; produces a task graph and **creates tasks** via `create_task` (status `draft` or `pending`). Does **not** implement. |
| 3    | **Executor**  | Picks tasks in `pending` or `returned`; sets `in_progress`, does the work, sets `ready_for_test`. Re‑picks `returned` tasks and reworks until they pass. |
| 4    | **Tester**    | Picks tasks in `ready_for_test`; runs checks; sets `done` (OK) or `returned` (rework). `returned` sends the task back to the executor. |

### What each agent is good for

- **Architect**  
  - **Good for:** First‑time setup of the architecture diagram, or refreshing it after the codebase has changed (new modules, refactors, new exchange/connector).  
  - **Uses:** `get_architecture_diagram`, `index_repo` / `force_reindex`, `list_files`, `search_code`, `lookup_symbol`, `get_callers`, `get_callees`, `update_architecture_diagram`.  
  - **Example:** “We added a new Kraken connector and listeners; update the architecture diagram so the planner knows the new layers and data flow.”

- **Planner**  
  - **Good for:** Breaking a request into ordered, dependency‑aware tasks (merge order, which task blocks which).  
  - **Uses:** `get_architecture_diagram`, `search_code`, `list_files`, `get_callers` / `get_callees`, then `create_task` for each task with a clear `plan_summary` (objective, files, dependencies, acceptance criteria).  
  - **Example:** “Add Kraken Spot support” → Planner produces a task graph: e.g. (1) Backend: add Kraken exchange and CCXT mapping, (2) Infrastructure: Kraken Spot connector, (3) TimeInterval/helpers for Kraken, (4) Kraken Spot listeners (candles, trades, account), (5) Runner config and wiring, (6) Tests and test DTOs — with explicit dependencies and merge order (Task 1 → Task 2 → then 3, 4, 6 in parallel where possible, then 5).

- **Executor**  
  - **Good for:** Implementing one task at a time from the plan: read `get_task`, claim with `in_progress`, implement, then hand off with `ready_for_test`. Also reworking tasks that the tester marked `returned`.  
  - **Uses:** `list_tasks(status="returned")` then `list_tasks(status="pending")`, `get_task`, `update_task_status`.  
  - **Example:** Implements “Task 2 — Kraken Spot connector”: new `KrakenSpotExchange` in the right path, mappers, REST/WS; when done, sets the task to `ready_for_test` so the tester can run the checks.

- **Tester**  
  - **Good for:** Verifying that work meets the plan’s acceptance criteria: run tests/lint, then set `done` or `returned`.  
  - **Uses:** `list_tasks(status="ready_for_test")`, `get_task`, then `update_task_status(task_id, "done")` or `"returned"`.  
  - **Example:** For the Kraken connector task, runs connector tests and exchange‑agnostic tests; if they pass → `done`; if something fails → `returned` so the executor can re‑pick and fix.

### When to re‑invoke which agent

- **Many tasks returned:** Executor reworks them; if the plan is wrong or criteria unclear, re‑invoke the **Planner** to revise (new tasks or clearer acceptance criteria).
- **Architecture stale (e.g. new module or exchange):** Re‑invoke **Architect**, then optionally **Planner** for a fresh plan.
- **New feature request:** Architect (optional) → Planner → then Executor and Tester as tasks move through the pipeline.

---

## Testing (validating that the MCP helps)

A test suite checks that indexing, search, call graph, doc store, tasks, and architecture tools behave correctly so the MCP actually helps agents.

- **Test plan**: See [.cursor/docs/mcp-validation-tests.md](.cursor/docs/mcp-validation-tests.md) for the strategy (what we validate and why).
- **Run tests** (from repo root, with venv activated):
  ```bash
  pip install -e ".[dev]"
  pytest tests/ -v
  ```
- **What’s covered**: Indexing (`run_index`, force_reindex, purge), code search and lookup (BM25, `get_chunk`, `list_files`, `get_file_chunks`, `lookup_symbol`), call graph (`find_usages`, `get_callers`, `get_callees`), doc store (store/search/list/delete with mocked embeddings), task store and architecture diagram roundtrips. The indexed fixture is the pravetz repo itself, so discovery and call-graph tests assert on real symbols (e.g. `run_index`, `bm25_search`).

---

## Configuration Summary

- **Database location**
  - Default: `code_index.sqlite` in the Pravetz project directory.
  - Override: set `PRAVETZ_DB=/absolute/path/to/code_index.sqlite` before starting the server.

- **Python / environment**
  - Ensure the same Python environment that has `pravetz` installed is used in your MCP config.

- **Cursor MCP**
  - Add a `pravetz` entry in `~/.cursor/mcp.json` pointing to `python` and `server.py`, with the correct `PRAVETZ_DB`.
  - Restart Cursor to load the new MCP server.

---

## Typical End‑to‑End Setup

1. **Install Pravetz** (clone repo, create venv, `pip install -e .`).
2. **Index your target repo** with `pravetz-index /path/to/repo` (or `python main.py`).
3. **Configure Cursor MCP** to launch `server.py` with `PRAVETZ_DB` pointing to your `code_index.sqlite`.
4. **Restart Cursor**; confirm the `pravetz` MCP server is available.
5. From agents (Planner/Architect/Executor/Tester), start using:
   - `search_code`, `lookup_symbol`, `list_files`, `get_file_chunks`, `get_chunk`.
   - `find_usages`, `get_callers`, `get_callees` for architecture reasoning.
   - `store_doc` / `search_docs` for external docs.
   - `get_architecture_diagram` / `update_architecture_diagram` for high‑level structure.
   - `create_task`, `list_tasks`, `get_task`, `update_task_status` for the task pipeline.

With this setup, Pravetz becomes a **central, persistent knowledge layer** for both your codebase and documentation, optimized for AI‑driven software engineering workflows.

