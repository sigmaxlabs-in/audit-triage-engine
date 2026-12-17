from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.db import get_mcp_conn
from app.rag import hybrid_search

SLA_WINDOW_DAYS = 30

mcp = MCPServer("AuditTriageTools")


@mcp.tool()
def search_sop_policy(query: str) -> dict:
    """Search SOP policy chunks for procedural guidance; use for policy questions, not ticket duplication checks. Returns up to three matching chunks with SOP IDs, sections, content, and scores."""
    try:
        return {"matches": hybrid_search(query, top_k=3, conn_factory=get_mcp_conn)}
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


@mcp.tool()
def check_duplicate_tickets(service_name: str) -> dict:
    """Find the three newest non-executed tickets for a service. Use before creating or triaging a ticket to check for existing work, not to search SOP policy. Returns matching ticket rows and the service name."""
    try:
        conn = get_mcp_conn()
    except RuntimeError as exc:
        raise ToolError(str(exc)) from exc
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, idempotency_key, service_name, description, status,
                       created_at, COUNT(*) OVER () AS matching_total
                FROM tickets
                WHERE service_name = %s AND status <> 'EXECUTED'
                ORDER BY created_at DESC
                LIMIT 3
                """,
                (service_name,),
            )
            open_tickets = cur.fetchall()
    finally:
        conn.close()

    matching_total = open_tickets[0]["matching_total"] if open_tickets else 0
    for ticket in open_tickets:
        ticket.pop("matching_total")

    return {
        "service_name": service_name,
        "open_tickets": open_tickets,
        "matching_total": matching_total,
    }


if __name__ == "__main__":
    mcp.run()
