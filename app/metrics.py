from prometheus_client import Counter, Histogram

tickets_total = Counter(
    "tickets_total",
    "Total tickets routed to a final state",
    ["final_status", "severity"],
)

triage_duration_seconds = Histogram(
    "triage_duration_seconds",
    "Time from context-ready to validated triage decision",
    buckets=[0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 15.0, 20.0],
)

llm_validation_retries_total = Counter(
    "llm_validation_retries_total",
    "Total LLM self-correction retries during triage validation",
)

llm_provider_failovers_total = Counter(
    "llm_provider_failovers_total",
    "Total failovers from the primary LLM provider to OpenRouter",
)

triage_abandoned_total = Counter(
    "triage_abandoned_total",
    "Total tickets abandoned without a validated decision",
    ["reason"],
)