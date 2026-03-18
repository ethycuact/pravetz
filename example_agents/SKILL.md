---
name: create-task
description: Use when creating tasks (e.g. as planner), when defining task structure for the pipeline, or when the user asks how to format tasks. Tells the model the required structure for description and plan_summary so executor and tester can use them.
---
# Create task (task structure for the pipeline)

When creating tasks via MCP `create_task(description, plan_summary, status)`, use this structure so the **executor** and **tester** can implement and verify consistently.

## MCP call

- **description** — One short line (for list_tasks and quick reference). Example: `Add validation to login API`.
- **plan_summary** — Full plan text with the **required sections** below. No free-form blob.
- **status** — Usually `"pending"` when ready for executor; `"draft"` while still refining.

## Required sections in plan_summary

Include these four in every task (markdown or bullets):

1. **objective** — One clear outcome (what “done” means for this task).
2. **files likely involved** — Paths or modules to touch; minimal set; avoid overlap with other tasks.
3. **dependencies** — Task IDs that must complete before this one, or “none”.
4. **acceptance criteria** — Testable conditions (how the tester decides done vs returned).

Optional when useful: **scope / out of scope**, **notes** (merge order, risk, context).

## Example

**description:** `Add validation to login API`

**plan_summary:**
```
**objective** — Request body is validated (email format, required fields); invalid requests return 400 with clear errors.

**files likely involved** — api/auth.py, api/schemas.py

**dependencies** — none

**acceptance criteria** — (1) Valid payload returns 200. (2) Missing required field returns 400 and error key. (3) Invalid email format returns 400. (4) Existing login tests still pass.
```

## Rules

- Keep tasks small enough for one executor. Acceptance criteria must be testable.
- Prefer non-overlapping files across tasks; if overlap is needed, state merge order in notes.
- Full template and “who uses this” are in `.cursor/docs/task-template.md`.
