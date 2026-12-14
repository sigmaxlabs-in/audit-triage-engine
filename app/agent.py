import json
import os
import sys
from json import JSONDecodeError
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolResult, TextContent

from app.db import get_conn, log_audit_event


MCP_TOOL_TIMEOUT_SECONDS = 2.0


def _text_content(result: CallToolResult) -> str:
    # Tool responses are one JSON text block; extra blocks fail JSON parsing below.
    return "\n".join(
        item.text for item in result.content if isinstance(item, TextContent)
    )


async def _call_tool(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, str],
    tool_errors: dict[str, str],
) -> dict[str, Any] | None:
    try:
        result = await session.call_tool(
            tool_name,
            arguments,
            read_timeout_seconds=MCP_TOOL_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        detail = str(exc) or "no detail on the stream error"
        tool_errors[tool_name] = f"{type(exc).__name__}: {detail}"
        return None

    response_text = _text_content(result)
    if result.is_error:
        tool_errors[tool_name] = response_text or "MCP tool returned an error"
        return None

    try:
        payload = json.loads(response_text)
    except JSONDecodeError as exc:
        tool_errors[tool_name] = f"Invalid JSON response: {exc}"
        return None

    if not isinstance(payload, dict):
        tool_errors[tool_name] = "MCP tool response was not a JSON object"
        return None

    return payload


async def gather_mcp_context(
    ticket_id: str, service_name: str, description: str
) -> dict[str, Any]:
    """Fetch three context sources in one session; retain partial results on tool failures."""
    tool_errors: dict[str, str] = {}
    server_env = {"PATH": os.environ["PATH"]}
    if "DATABASE_URL" in os.environ:
        server_env["DATABASE_URL"] = os.environ["DATABASE_URL"]

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        env=server_env,
        cwd="/app",
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            search_result = await _call_tool(
                session,
                "search_sop_policy",
                {"query": f"{service_name}: {description}"},
                tool_errors,
            )
            sla_result = await _call_tool(
                session,
                "get_service_sla_stats",
                {"service_name": service_name},
                tool_errors,
            )
            duplicates_result = await _call_tool(
                session,
                "check_duplicate_tickets",
                {"service_name": service_name},
                tool_errors,
            )

    return {
        "ticket_id": ticket_id,
        "service_name": service_name,
        "sop_matches": (search_result or {}).get("matches", []),
        "sla": sla_result or {},
        "duplicates": (duplicates_result or {}).get("open_tickets", []),
        "duplicate_total": (
            duplicates_result["matching_total"] if duplicates_result is not None else 0
        ),
        "tool_errors": tool_errors,
    }


def record_context_gathered(ticket_id: str, context: dict[str, Any]) -> None:
    """Write the compact audit summary synchronously, outside async context retrieval."""
    sla = context["sla"]
    details = {
        "sop_ids": sorted(
            {match["sop_id"] for match in context["sop_matches"] if "sop_id" in match}
        ),
        "sla_counts": {
            "total_tickets": sla.get("total_tickets"),
            "high_critical_count": sla.get("high_critical_count"),
        },
        "duplicate_sample_size": len(context["duplicates"]),
        "duplicate_total": context["duplicate_total"],
        "tool_errors": context["tool_errors"],
    }

    conn = get_conn()
    try:
        log_audit_event(
            conn,
            ticket_id,
            "PROCESSING",
            "CONTEXT_GATHERED",
            "triage_worker",
            details,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
