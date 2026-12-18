"""Deterministic scope policy independent of the LLM decision.

The LLM still classifies whether a request is addressed by retrieved SOPs, but
the router must not rely on that model field alone. These checks fail closed:
unknown services and explicit administrative request families always route to a
human even if the model reports ``in_scope: true``.
"""

import re
import unicodedata


IN_SCOPE_SERVICES = frozenset(
    {
        "cold-storage",
        "engineering",
        "it",
        "manufacturing",
        "procurement",
        "quality",
    }
)

# Explicit administrative request families observed in out-of-scope traffic.
# This is a bounded deterministic layer, not a general semantic classifier.
ADMIN_OUT_OF_SCOPE_PATTERNS = (
    (
        "facilities_admin",
        re.compile(
            r"\b(?:cafeteria|catering|employee\s+lunch|visitor\s+parking|"
            r"parking\s+spaces?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hr_admin",
        re.compile(
            r"\b(?:vacation\s+request|annual\s+leave|leave\s+request|"
            r"holiday\s+request)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "it_equipment_admin",
        re.compile(
            r"\b(?:laptop\s+provisioning|new\s+hire.{0,40}\blaptop|"
            r"it\s+equipment\s+request)\b",
            re.IGNORECASE,
        ),
    ),
)


def normalize_service_name(service_name: object) -> str:
    if not isinstance(service_name, str):
        return ""
    normalized = unicodedata.normalize("NFKC", service_name)
    return " ".join(normalized.split()).strip().casefold()


def is_service_allowlisted(service_name: object) -> bool:
    return normalize_service_name(service_name) in IN_SCOPE_SERVICES


def scope_reasons(service_name: object, normalized_ticket_text: str) -> list[str]:
    """Return deterministic out-of-scope reasons for a ticket."""
    reasons: list[str] = []
    if not is_service_allowlisted(service_name):
        reasons.append("service_not_allowlisted")

    if isinstance(normalized_ticket_text, str):
        for name, pattern in ADMIN_OUT_OF_SCOPE_PATTERNS:
            if pattern.search(normalized_ticket_text):
                reasons.append(f"out_of_scope_request:{name}")
    return reasons
