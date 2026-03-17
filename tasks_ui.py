#!/usr/bin/env python3
"""
Small webserver to observe tasks stored in the Pravetz index DB.

Usage:
  PRAVETZ_DB=/path/to/code_index.sqlite python tasks_ui.py
  # or from project root with default DB:
  python tasks_ui.py

Then open http://127.0.0.1:8765 in a browser.
"""

import os
import sqlite3
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_ROOT = Path(__file__).parent.resolve()
_DEFAULT_DB = str(_ROOT / "code_index.sqlite")


def get_db_path() -> str:
    return os.environ.get("PRAVETZ_DB", _DEFAULT_DB)


def fetch_tasks(db_path: str, status_filter: str | None = None) -> tuple[list[tuple] | None, str | None]:
    """Return (rows, None) or (None, error_message). rows are (task_id, description, plan_summary, status, created_at, updated_at)."""
    if not os.path.exists(db_path):
        return None, f"Database not found: {db_path}"
    conn = sqlite3.connect(db_path)
    try:
        if status_filter:
            rows = conn.execute(
                "SELECT task_id, description, plan_summary, status, created_at, updated_at "
                "FROM tasks WHERE status = ? ORDER BY created_at DESC",
                (status_filter,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT task_id, description, plan_summary, status, created_at, updated_at "
                "FROM tasks ORDER BY created_at DESC"
            ).fetchall()
        return rows, None
    except sqlite3.OperationalError as e:
        return None, str(e)
    finally:
        conn.close()


def format_ts(ts: float) -> str:
    if ts:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    return "—"


def html_escape(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_page(db_path: str, status_filter: str | None = None) -> str:
    rows, err = fetch_tasks(db_path, status_filter=status_filter)
    if err is not None:
        return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Tasks</title></head><body>
        <h1>Tasks</h1><p style="color:red">DB error: {html_escape(err)}</p>
        <p>Using DB: {html_escape(db_path)}</p>
        <p>If the tasks table is missing, run the Pravetz MCP server once to initialize the schema.</p>
        </body></html>"""
    assert rows is not None

    statuses = ["draft", "pending", "in_progress", "ready_for_test", "done", "returned"]
    filter_links = " | ".join(
        f'<a href="/?status={s}">{s}</a>' if s != status_filter else f"<strong>{s}</strong>"
        for s in statuses
    )
    all_link = '<a href="/">all</a>' if status_filter else "<strong>all</strong>"

    lines = [
        "<!DOCTYPE html>",
        "<html><head><meta charset=\"utf-8\"><title>Tasks</title>",
        "<style>",
        "body { font-family: system-ui, sans-serif; max-width: 900px; margin: 1rem auto; padding: 0 1rem; }",
        "h1 { font-size: 1.25rem; }",
        ".filter { margin-bottom: 1rem; color: #666; }",
        ".filter a { margin-right: 0.5rem; }",
        "table { width: 100%; border-collapse: collapse; }",
        "th, td { text-align: left; padding: 0.4rem 0.6rem; border-bottom: 1px solid #eee; }",
        "th { color: #666; font-weight: 600; }",
        "tr:hover { background: #f8f8f8; }",
        ".task-id { font-family: monospace; font-size: 0.85em; }",
        ".status { font-weight: 500; }",
        ".plan { white-space: pre-wrap; font-size: 0.9em; color: #444; max-height: 8em; overflow-y: auto; }",
        ".meta { font-size: 0.85em; color: #888; }",
        "</style>",
        "</head><body>",
        "<h1>Tasks</h1>",
        f"<p class=\"filter\">Show: {all_link} | {filter_links}</p>",
        f"<p class=\"meta\">DB: {html_escape(db_path)} — {len(rows)} task(s)</p>",
        "<table>",
        "<thead><tr><th>Task ID</th><th>Status</th><th>Description</th><th>Created</th><th>Updated</th></tr></thead>",
        "<tbody>",
    ]

    for task_id, description, plan_summary, status, created_at, updated_at in rows:
        desc_short = (description[:80] + "…") if len(description) > 80 else description
        plan_snippet = (plan_summary[:500] + "…") if len(plan_summary) > 500 else plan_summary
        lines.append(
            "<tr>"
            f"<td class=\"task-id\">{html_escape(task_id)}</td>"
            f"<td class=\"status\">{html_escape(status)}</td>"
            f"<td>{html_escape(desc_short)}</td>"
            f"<td class=\"meta\">{format_ts(created_at)}</td>"
            f"<td class=\"meta\">{format_ts(updated_at)}</td>"
            "</tr>"
        )
        if plan_summary.strip():
            lines.append(
                f"<tr><td colspan=\"5\" class=\"plan\"><strong>Plan:</strong> {html_escape(plan_snippet)}</td></tr>"
            )

    lines.extend(["</tbody></table>", "</body></html>"])
    return "\n".join(lines)


class TasksHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path != "/":
            self.send_error(404)
            return
        qs = parse_qs(parsed.query)
        status_filter = qs.get("status", [None])[0] if qs else None
        if status_filter == "":
            status_filter = None

        db_path = get_db_path()
        body = render_page(db_path, status_filter=status_filter).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        print(format % args)


def main():
    host = "127.0.0.1"
    port = 8765
    db_path = get_db_path()
    print(f"Tasks UI: http://{host}:{port}")
    print(f"DB: {db_path}")
    server = HTTPServer((host, port), TasksHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()
