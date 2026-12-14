import json
import os
import sys
from json import JSONDecodeError
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, TextContent

from app.db import get_conn, log_audit_event


MCP_SERVER_ENV = {
    "DATABASE_URL": os.environ["DATABASE_URL"],
    "PATH": os.environ["PATH"],
}


def _text_content(result: CallToolResult) -> str:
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
        result = await session.call_tool(tool_name, arguments)
    except (MCPError, OSError, TimeoutError) as exc:
        tool_errors[tool_name] = str(exc)
        return None

    response_text = _text_content(result)
    if result.is_error:
        if not MCP_SERVER_ENV.get("DATABASE_URL"):
            reason = "DATABASE_URL is missing from the MCP subprocess environment"
            response_text = f"{response_text}; {reason}" if response_text else reason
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
    tool_errors: dict[str, str] = {}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server"],
        env=MCP_SERVER_ENV,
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
        "tool_errors": tool_errors,
    }


def record_context_gathered(ticket_id: str, context: dict[str, Any]) -> None:
    sla = context["sla"]
    details = {
        "sop_ids": sorted(
            {match["sop_id"] for match in context["sop_matches"] if "sop_id" in match}
        ),
        "sla_counts": {
            "total_tickets": sla.get("total_tickets"),
            "high_critical_count": sla.get("high_critical_count"),
        },
        "duplicate_count": len(context["duplicates"]),
        "tool_errors": context["tool_errors"],
    }

    with get_conn() as conn:
        log_audit_event(
            conn,
            ticket_id,
            "PROCESSING",
            "CONTEXT_GATHERED",
            "triage_worker",
            details,
        )
