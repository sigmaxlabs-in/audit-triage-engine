from prometheus_client import Counter, Gauge, Histogram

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

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "route", "status"],
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
)

llm_validation_retries_total = Counter(
    "llm_validation_retries_total",
    "Total LLM self-correction retries during triage validation",
)

llm_provider_failovers_total = Counter(
    "llm_provider_failovers_total",
    "Total failovers from the primary LLM provider to a fallback provider",
)

triage_abandoned_total = Counter(
    "triage_abandoned_total",
    "Total tickets abandoned without a validated decision",
    ["reason"],
)

worker_heartbeat_timestamp_seconds = Gauge(
    "worker_heartbeat_timestamp_seconds",
    "Unix timestamp of the last successful triage worker loop heartbeat",
)

worker_queue_depth = Gauge(
    "worker_queue_depth",
    "Tickets currently waiting in the triage queue",
)

worker_processing_depth = Gauge(
    "worker_processing_depth",
    "Tickets currently in the triage processing list",
)