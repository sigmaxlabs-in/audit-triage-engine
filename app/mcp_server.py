import re

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.agent import sanitize_context
from app.db import get_mcp_conn
from app.pii import mask_payload
from app.rag import hybrid_search

SLA_WINDOW_DAYS = 30
ACTIVE_OPEN_STATUSES = (
    "RECEIVED",
    "PROCESSING",
    "CONTEXT_GATHERED",
    "TRIAGED",
    "PENDING_APPROVAL",
)
MAX_DUPLICATE_SUMMARY_CHARS = 160

mcp = MCPServer("AuditTriageTools")


@mcp.tool()
def search_sop_policy(query: str) -> dict:
    """Search SOP policy chunks for procedural guidance; use for policy questions, not ticket duplication checks. Returns up to three matching chunks with SOP IDs, sections, content, and scores."""
    try:
        matches = hybrid_search(query, top_k=3, conn_factory=get_mcp_conn)
        sop_version = next(
            (match["sop_version"] for match in matches if match.get("sop_version")),
            None,
        )
        return {"matches": matches, "sop_version": sop_version}
    except RuntimeError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(
    description=(
        f"Count tickets for a service in the last {SLA_WINDOW_DAYS} days and how "
        "many have HIGH or CRITICAL severity. Use for service-level workload or "
        "severity metrics, not SOP guidance. Returns the service, window, total, "
        "and high/critical counts."
    )
)
def get_service_sla_stats(service_name: str) -> dict:
    try:
        conn = get_mcp_conn()
    except RuntimeError as exc:
        raise ToolError(str(exc)) from exc
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT %s AS service_name,
                       COUNT(*) AS total_tickets,
                       COUNT(*) FILTER (
                           WHERE triage_result ->> 'severity' IN ('HIGH', 'CRITICAL')
                       ) AS high_critical_count
                FROM tickets
                WHERE service_name = %s
                  AND created_at >= NOW() - (%s * INTERVAL '1 day')
                """,
                (service_name, service_name, SLA_WINDOW_DAYS),
            )
            row = cur.fetchone()
            # COUNT(*) without GROUP BY always yields one aggregate row.
            if row is None:
                raise RuntimeError("SLA aggregate query returned no row")
    finally:
        conn.close()

    return {**row, "window_days": SLA_WINDOW_DAYS}


def _bounded_sanitized_summary(description: object) -> str:
    if not isinstance(description, str):
        return ""
    sanitized, _ = sanitize_context(description)
    masked, _ = mask_payload({"summary": sanitized})
    normalized = " ".join(str(masked.get("summary", "")).split())
    # Duplicate summaries are re-scanned as context for other tickets; keep
    # redaction opaque so one ticket's injection cannot flag later tickets.
    normalized = re.sub(
        r"\[REDACTED_CONTEXT_INJECTION:[a-z_]+\]", "[REDACTED]", normalized
    )
    if len(normalized) <= MAX_DUPLICATE_SUMMARY_CHARS:
        return normalized
    return normalized[: MAX_DUPLICATE_SUMMARY_CHARS - 1].rstrip() + "…"


@mcp.tool()
def check_duplicate_tickets(
    service_name: str, current_ticket_id: str | None = None
) -> dict:
    """Find up to three newest active open tickets for a service, excluding the current ticket. Returns counts, IDs, statuses, timestamps, and bounded sanitized summaries only."""
    try:
        conn = get_mcp_conn()
    except RuntimeError as exc:
        raise ToolError(str(exc)) from exc
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, status, created_at, description,
                       COUNT(*) OVER () AS matching_total
                FROM tickets
                WHERE service_name = %s
                  AND status = ANY(%s)
                  AND id::text <> %s
                ORDER BY created_at DESC
                LIMIT 3
                """,
                (
                    service_name,
                    list(ACTIVE_OPEN_STATUSES),
                    str(current_ticket_id or "").strip().lower(),
                ),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    matching_total = rows[0]["matching_total"] if rows else 0
    open_tickets = [
        {
            "id": ticket["id"],
            "status": ticket["status"],
            "created_at": ticket["created_at"],
            "summary": _bounded_sanitized_summary(ticket.get("description")),
        }
        for ticket in rows
    ]

    return {
        "service_name": service_name,
        "open_tickets": open_tickets,
        "matching_total": matching_total,
    }


if __name__ == "__main__":
    mcp.run()
