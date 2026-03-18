# Architecture diagram template

Use this structure when creating or updating the codebase architecture diagram
(via MCP `update_architecture_diagram` or `store_doc(name="Codebase architecture", text=...)`).
The planner agent reads it with `get_architecture_diagram` to produce detailed task plans.

---

## Overview

One short paragraph: what the codebase does, main entry points, and target users.

## Layers / components

- **Component name** — Responsibility (e.g. "MCP server — exposes tools, dispatches to IndexDB").
- List high-level modules or packages and their role.

## Key files and roles

| Path or module | Purpose |
|----------------|--------|
| `server.py`    | …      |
| `indexing/`    | …      |

## Data flow

How requests or data move (e.g. "User request → MCP → tool → IndexDB → response").
Optional: one or two bullet points or a short paragraph.

## Dependencies

- Which parts depend on which (e.g. "server depends on db, data, indexing").
- Call-graph summary if useful (entry points, critical paths).

## Conventions

- Config location (env vars, files).
- Naming or layout conventions.
- Where tests live and how to run them.
