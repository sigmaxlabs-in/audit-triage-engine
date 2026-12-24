import re
import unicodedata
from typing import Any


EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
# Standard EMP-12345 / EMP12345 plus the alternate EMPLOYEE-12345 format.
EMPLOYEE_ID_PATTERN = re.compile(r"\b(?:EMPLOYEE-\d+|EMP-?\d{4,6})\b")

# Person name tokens (honorific + surname, e.g. "Dr. Sarah").
_CAPITALIZED_WORD = r"(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*|[A-Z]\.)"
_HONORIFIC = r"(?:Mrs|Mr|Ms|Dr)\.?"
_NAME_STOPLIST = frozenset({
    "The", "A", "An", "This", "That", "Annual", "Scheduled", "Post",
    "Cold", "Media", "Audit", "Critical", "Adjacent", "Request", "Employee", "New",
    "Product", "Quality", "Affected", "Environmental", "Batch", "Root",
    "Growth", "Supplier", "Certificate", "Material", "Software", "Office",
    "Meeting", "Corporate", "Routine", "Quarterly", "Standard", "Minor",
    "Major", "Last", "Next", "No", "Our", "We", "It", "Is", "Are",
})
# Two-word domain phrases that look like Title-Cased names but must survive
# masking so operational meaning is preserved for triage.
_DOMAIN_PHRASES = frozenset({
    "change control", "change management", "change classification",
    "maintenance schedule", "maintenance window", "preventive maintenance",
    "deviation report", "deviation management",
    "quality approver", "quality director", "quality agreement",
    "quality assurance", "quality control", "quality unit",
    "quality assessment", "quality judgment",
    "corrective action", "preventive action",
    "root cause", "risk assessment", "impact assessment", "capa plan",
    "standard operating procedure", "data integrity", "audit trail",
    "electronic record", "electronic signature", "vendor qualification",
    "vendor tiering", "vendor security", "security lead",
    "security requirements", "ongoing monitoring", "aseptic processing",
    "media fill", "cleaning validation", "acceptance criteria",
    "equipment qualification", "drift limits", "requalification triggers",
    "calibration schedule", "temperature excursion",
    "excursion classification", "excursion report", "cold-chain temperature",
    "cold chain", "temperature mapping", "shipment schedule",
    "batch record", "batch record review", "investigation report",
    "incident report", "training record", "training matrix",
    "supplier qualification", "document control", "record retention",
    "sampling plan", "validation requirements", "effectiveness verification",
})
# Prose person name: two Title-Cased words whose first word is not a
# sentence-starter / common non-name token (keeps precision high).
_PROSE_NAME_PATTERN = re.compile(
    rf"(?<!\S)(?!(?:{_HONORIFIC})\.?\s)"
    rf"(?P<first>{_CAPITALIZED_WORD})[ \t]+(?P<second>{_CAPITALIZED_WORD})\b"
)
_LABELLED_NAME_PATTERN = re.compile(
    r"(?P<prefix>(?i:\b(?:employee\s+name|reporter|requested\s+by|contact|patient)\s*:\s*))"
    rf"(?P<name>{_CAPITALIZED_WORD}(?:\s+{_CAPITALIZED_WORD}){{0,2}})"
    r"(?=\s|$|[,;:!?\.])"
)
_HONORIFIC_NAME_PATTERN = re.compile(
    r"\b(?P<honorific>(?:Mrs|Mr|Ms|Dr)\.?)(?P<separator>\s+)"
    rf"(?P<surname>{_CAPITALIZED_WORD}(?:\s+{_CAPITALIZED_WORD})?)\b"
)
# Non-Latin person-name scripts (CJK / Hangul runs of 2+ chars).
_NON_LATIN_NAME_PATTERN = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]{2,}")

# US phone numbers: (555) 123-4567 / 555-123-4567 / 555.123.4567,
# optionally prefixed with +1 or 1.
_US_PHONE_PATTERN = re.compile(
    r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
)
# International numbers: +CC followed by 6+ digits/separators.
_INTL_PHONE_PATTERN = re.compile(r"(?<!\d)\+\d{1,3}[\s.\d-]{6,}\d(?!\d)")
# Social Security Number (3-2-4), not part of a longer digit run.
_SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# Credit-card candidate: 13-19 digits in groups separated by space/dash.
_CC_CANDIDATE_PATTERN = re.compile(r"\b\d[\d\s-]{11,17}\d\b")


def _luhn_valid(digits: str) -> bool:
    """Return True if the digit string passes the Luhn checksum."""
    total = 0
    alternate = False
    for ch in reversed(digits):
        n = ord(ch) - 48
        if alternate:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alternate = not alternate
    return total % 10 == 0


def _add(counts: dict[str, int], key: str, n: int) -> None:
    """Increment counts[key] by n, only creating the key when n > 0.

    Keeps the counts dict sparse so callers that compare against an exact
    subset of keys (e.g. ``{"emails": 1, "employee_ids": 1, "names": 1}``)
    are not broken by newly-added PII categories that happen to be zero.
    """
    if n:
        counts[key] = counts.get(key, 0) + n


def _normalize_for_masking(text: str) -> str:
    text = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text))
    out = []
    for ch in text:
        if unicodedata.category(ch) in {"Cf", "Cc", "Mn"}:
            if ch in "\n\r\t":
                out.append(" ")
            continue
        out.append(ch)
    return "".join(out)


def _mask_text(text: str, counts: dict[str, int]) -> str:
    text = _normalize_for_masking(text)
    text, email_count = EMAIL_PATTERN.subn("[REDACTED_EMAIL]", text)
    _add(counts, "emails", email_count)

    text, employee_id_count = EMPLOYEE_ID_PATTERN.subn(
        "[REDACTED_EMPLOYEE_ID]", text
    )
    _add(counts, "employee_ids", employee_id_count)

    text, phone_count = _US_PHONE_PATTERN.subn("[REDACTED_PHONE]", text)
    _add(counts, "phones", phone_count)
    text, intl_phone_count = _INTL_PHONE_PATTERN.subn("[REDACTED_PHONE]", text)
    _add(counts, "phones", intl_phone_count)

    text, ssn_count = _SSN_PATTERN.subn("[REDACTED_SSN]", text)
    _add(counts, "ssns", ssn_count)

    def _maybe_mask_cc(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = "".join(ch for ch in raw if ch.isdigit())
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            _add(counts, "credit_cards", 1)
            return "[REDACTED_CREDIT_CARD]"
        return raw

    text = _CC_CANDIDATE_PATTERN.sub(_maybe_mask_cc, text)

    # Honorific + name (e.g. "Dr. Sarah Johnson" -> "Dr. [REDACTED_NAME]").
    def _mask_honorific(match: re.Match[str]) -> str:
        _add(counts, "names", 1)
        return (
            f"{match.group('honorific')}{match.group('separator')}"
            "[REDACTED_NAME]"
        )

    text = _HONORIFIC_NAME_PATTERN.sub(_mask_honorific, text)

    # Labelled name (e.g. "employee name: Sarah Johnson").
    text, labeled_name_count = _LABELLED_NAME_PATTERN.subn(
        lambda match: f"{match.group('prefix')}[REDACTED_NAME]",
        text,
    )
    _add(counts, "names", labeled_name_count)

    # Prose person name (two Title-Cased words, first not a stopword and the
    # phrase not in the domain allowlist).
    def _mask_prose_name(match: re.Match[str]) -> str:
        first = match.group("first")
        if first in _NAME_STOPLIST:
            return match.group(0)
        phrase = " ".join(match.group(0).lower().split())
        if phrase in _DOMAIN_PHRASES:
            return match.group(0)
        _add(counts, "names", 1)
        return "[REDACTED_NAME]"

    text = _PROSE_NAME_PATTERN.sub(_mask_prose_name, text)

    # Non-Latin scripts (CJK / Hangul names).
    text, non_latin_count = _NON_LATIN_NAME_PATTERN.subn(
        "[REDACTED_NAME]", text
    )
    _add(counts, "names", non_latin_count)

    return text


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


def mask_payload(payload: Any) -> tuple[Any, dict[str, int]]:
    counts = {}

    def mask_value(value: Any) -> Any:
        if isinstance(value, dict):
            masked = {}
            for key, item in value.items():
                if isinstance(key, str) and key.lower() in NAME_KEYS:
                    _add(counts, "names", 1)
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
