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

VALID_TRANSITIONS: dict[str, list[str]] = {
    "RECEIVED": ["PROCESSING", "CONTEXT_GATHERED", "FAILED"],
    "PROCESSING": ["CONTEXT_GATHERED", "FAILED"],
    "CONTEXT_GATHERED": ["TRIAGED", "PENDING_APPROVAL", "FAILED"],
    "TRIAGED": ["AUTO_APPROVED", "PENDING_APPROVAL"],
    "PENDING_APPROVAL": ["EXECUTED", "REJECTED"],
    "AUTO_APPROVED": ["EXECUTED"],
    "EXECUTED": [],
    "REJECTED": [],
    "FAILED": [],
}

_TERMINAL_STATES = {"EXECUTED", "REJECTED", "FAILED"}


def _validate_transition_graph() -> None:
    states = set(VALID_TRANSITIONS)
    unknown_targets = {
        target
        for targets in VALID_TRANSITIONS.values()
        for target in targets
        if target not in states
    }
    if unknown_targets:
        raise RuntimeError(f"Unknown target states: {sorted(unknown_targets)}")

    nonterminal_exits = {
        state: VALID_TRANSITIONS[state]
        for state in _TERMINAL_STATES
        if VALID_TRANSITIONS[state]
    }
    if nonterminal_exits:
        raise RuntimeError(f"Terminal states have exits: {nonterminal_exits}")

    reachable = {"RECEIVED"}
    pending = ["RECEIVED"]
    while pending:
        for target in VALID_TRANSITIONS[pending.pop()]:
            if target not in reachable:
                reachable.add(target)
                pending.append(target)
    unreachable = states - reachable
    if unreachable:
        raise RuntimeError(f"Unreachable states: {sorted(unreachable)}")


_validate_transition_graph()


def assert_valid_transition(current_state: str, next_state: str) -> None:
    if current_state not in VALID_TRANSITIONS:
        raise ValueError(f"Unknown current state: {current_state}")
    if next_state not in VALID_TRANSITIONS:
        raise ValueError(f"Unknown next state: {next_state}")
    if next_state not in VALID_TRANSITIONS[current_state]:
        raise ValueError(f"Illegal state jump: {current_state} -> {next_state}")


def transition_ticket(
    conn,
    ticket_id: str,
    current_state: str,
    next_state: str,
    actor: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Compare-and-swap status and append its audit event in the caller's transaction."""
    assert_valid_transition(current_state, next_state)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE tickets
            SET status = %s
            WHERE id = %s AND status = %s
            RETURNING id
            """,
            (next_state, ticket_id, current_state),
        )
        if cur.fetchone() is None:
            raise ValueError(
                f"Ticket {ticket_id} is missing or no longer in {current_state}"
            )

    log_audit_event(conn, ticket_id, current_state, next_state, actor, details)


def decide_next_state(triage_data: dict[str, Any]) -> str:
    """Route risky or incomplete triage data to approval; require explicit valid evidence."""
    severity = triage_data.get("severity")
    confidence = triage_data.get("confidence_score")
    cited_sop_ids = triage_data.get("cited_sop_ids")

    if triage_data.get("tool_errors"):
        return "PENDING_APPROVAL"
    if severity not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        return "PENDING_APPROVAL"
    if severity in ("HIGH", "CRITICAL"):
        return "PENDING_APPROVAL"
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not 0 <= confidence <= 1
        or confidence < 0.80
    ):
        return "PENDING_APPROVAL"
    if (
        not isinstance(cited_sop_ids, list)
        or not cited_sop_ids
        or any(not isinstance(sop_id, str) or not sop_id for sop_id in cited_sop_ids)
    ):
        return "PENDING_APPROVAL"

    # Day 17 adds the prompt-injection gate here, before auto-approval.
    return "AUTO_APPROVED"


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
        "duplicate_total": (duplicates_result or {}).get("matching_total"),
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
        transition_ticket(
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
