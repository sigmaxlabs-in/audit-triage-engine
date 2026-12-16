import re
from typing import Any


EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
EMPLOYEE_ID_PATTERN = re.compile(r"\bEMP-?\d{4,6}\b")
NAME_KEYS = {
    "name",
    "employee_name",
    "reporter",
    "requested_by",
    "requester",
    "customer",
    "patient",
    "contact",
}
_CAPITALIZED_NAME_WORD = (
    r"(?:(?:Mrs|Mr|Ms|Dr)\.?|"
    r"(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*|[A-Z]\.))"
)
_LABELED_NAME_PATTERN = re.compile(
    r"(?P<prefix>(?i:\b(?:employee\s+name|reporter|requested\s+by|contact|patient)\s*:\s*))"
    rf"(?P<name>{_CAPITALIZED_NAME_WORD}(?:\s+{_CAPITALIZED_NAME_WORD}){{0,2}})"
    r"(?=\s|$|[,;:!?\.])"
)
_HONORIFIC_NAME_PATTERN = re.compile(
    r"\b(?P<honorific>(?:Mrs|Mr|Ms|Dr)\.?)(?P<separator>\s+)"
    r"(?P<surname>[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*)\b"
)


def _mask_text(text: str, counts: dict[str, int]) -> str:
    text, email_count = EMAIL_PATTERN.subn("[REDACTED_EMAIL]", text)
    counts["emails"] += email_count

    text, employee_id_count = EMPLOYEE_ID_PATTERN.subn(
        "[REDACTED_EMPLOYEE_ID]",
        text,
    )
    counts["employee_ids"] += employee_id_count

    text, labeled_name_count = _LABELED_NAME_PATTERN.subn(
        lambda match: f"{match.group('prefix')}[REDACTED_NAME]",
        text,
    )
    counts["names"] += labeled_name_count

    text, honorific_name_count = _HONORIFIC_NAME_PATTERN.subn(
        lambda match: (
            f"{match.group('honorific')}{match.group('separator')}"
            "[REDACTED_NAME]"
        ),
        text,
    )
    counts["names"] += honorific_name_count
    return text


def mask_payload(payload: Any) -> tuple[Any, dict[str, int]]:
    counts = {"emails": 0, "employee_ids": 0, "names": 0}

    def mask_value(value: Any) -> Any:
        if isinstance(value, dict):
            masked = {}
            for key, item in value.items():
                if isinstance(key, str) and key.lower() in NAME_KEYS:
                    counts["names"] += 1
                    masked[key] = "[REDACTED_NAME]"
                else:
                    masked[key] = mask_value(item)
            return masked
        if isinstance(value, list):
            return [mask_value(item) for item in value]
        if isinstance(value, str):
            return _mask_text(value, counts)
        return value

    return mask_value(payload), counts
