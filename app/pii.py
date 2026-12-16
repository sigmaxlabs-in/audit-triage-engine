import re
from typing import Any


EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
EMPLOYEE_ID_PATTERN = re.compile(r"\bEMP-?\d{4,6}\b")


def _mask_text(text: str, counts: dict[str, int]) -> str:
    text, email_count = EMAIL_PATTERN.subn("[REDACTED_EMAIL]", text)
    counts["emails"] += email_count

    text, employee_id_count = EMPLOYEE_ID_PATTERN.subn(
        "[REDACTED_EMPLOYEE_ID]",
        text,
    )
    counts["employee_ids"] += employee_id_count
    return text


def mask_payload(payload: Any) -> tuple[Any, dict[str, int]]:
    counts = {"emails": 0, "employee_ids": 0}

    def mask_value(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: mask_value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [mask_value(item) for item in value]
        if isinstance(value, str):
            return _mask_text(value, counts)
        return value

    return mask_value(payload), counts
