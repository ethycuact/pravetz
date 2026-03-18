# Task template (shared)

Tasks are created with `create_task(description, plan_summary, status)`. Use this shape so the **planner** produces and the **executor** / **tester** consume the same structure.

---

## MCP fields

| Field | Purpose | Who sets |
|-------|---------|----------|
| **description** | One short line (e.g. for list_tasks). | Planner |
| **plan_summary** | Full plan text; use the structure below. | Planner |
| **status** | draft → pending → in_progress → ready_for_test → done / returned. | Planner, Executor, Tester |

---

## plan_summary structure

Use these sections (markdown or bullets) so executor and tester know what to do and how to verify.

```markdown
**objective** — One clear outcome (what “done” means for this task).

**files likely involved** — Paths or modules to touch (minimal set; avoid overlap with other tasks).

**dependencies** — Task IDs that must complete before this one, or “none”.

**acceptance criteria** — Testable conditions (how the tester decides done vs returned).
```

Optional when useful:

- **scope / out of scope** — What this task does not cover.
- **notes** — Merge order hint, risk, or context for executor.

---

## Example

**description:** `Add validation to login API`

**plan_summary:**
```
**objective** — Request body is validated (email format, required fields); invalid requests return 400 with clear errors.

**files likely involved** — `api/auth.py`, `api/schemas.py`

**dependencies** — none

**acceptance criteria** — (1) Valid payload returns 200. (2) Missing required field returns 400 and error key. (3) Invalid email format returns 400. (4) Existing login tests still pass.
```

---

## Who uses this

- **Planner**: Fill both `description` and `plan_summary` when calling `create_task`; keep tasks small and criteria testable.
- **Architect**: Does not create tasks; can refer to this template when advising on “task-sized” work or when the architecture doc describes boundaries that map to tasks.
- **Executor**: Read `get_task` → use objective, files, dependencies; implement and hand off when criteria are met.
- **Tester**: Read `get_task` → use acceptance criteria to decide **done** vs **returned**.