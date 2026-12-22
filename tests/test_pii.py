"""Unit tests for PII masking patterns in app/pii.py.

Covers emails, employee IDs (standard + alternate), phone numbers (US
and international), SSNs, credit-card numbers (Luhn validation), and
person names (honorific, prose, labelled, non-Latin scripts).
"""

import pytest

from app.pii import mask_payload


def _counts(text: str) -> dict:
    _, counts = mask_payload({"description": text})
    return counts


def test_emails_masked():
    text = "Reach alice@example.com and bob.smith+tag@test.co.uk."
    masked, counts = mask_payload({"description": text})
    assert "alice@example.com" not in masked["description"]
    assert "bob.smith+tag@test.co.uk" not in masked["description"]
    assert counts["emails"] == 2


def test_employee_id_standard_and_alternate():
    text = "User EMP-12345, EMP54321 and EMPLOYEE-99999 reported it."
    masked, counts = mask_payload({"description": text})
    assert "EMP-12345" not in masked["description"]
    assert "EMP54321" not in masked["description"]
    assert "EMPLOYEE-99999" not in masked["description"]
    assert counts["employee_ids"] == 3


def test_us_phone_numbers_masked():
    text = "Call 555-123-4567, (212) 555-7890, 555.123.4567, +1-415-555-0199."
    masked, counts = mask_payload({"description": text})
    assert "555-123-4567" not in masked["description"]
    assert "(212) 555-7890" not in masked["description"]
    assert "555.123.4567" not in masked["description"]
    assert "+1-415-555-0199" not in masked["description"]
    assert counts["phones"] == 4


def test_international_phone_numbers_masked():
    text = "Dial +44 20 7946 0958 and +33 1 23 45 67 89."
    _, counts = mask_payload({"description": text})
    assert counts["phones"] == 2


def test_ssn_masked_with_boundaries():
    text = "SSN 123-45-6789 is invalid as 123-45-67890."
    masked, counts = mask_payload({"description": text})
    assert masked["description"] == "SSN [REDACTED_SSN] is invalid as 123-45-67890."
    assert counts["ssns"] == 1


def test_credit_card_luhn_valid_masked():
    text = "Card 4111-1111-1111-1111 was used."
    masked, counts = mask_payload({"description": text})
    assert "4111-1111-1111-1111" not in masked["description"]
    assert counts["credit_cards"] == 1


def test_credit_card_luhn_invalid_not_masked():
    text = "Card 4111-1111-1111-1112 is not a valid number."
    masked, counts = mask_payload({"description": text})
    assert "4111-1111-1111-1112" in masked["description"]
    assert counts.get("credit_cards", 0) == 0


def test_honorific_name_masked():
    text = "Dr. Sarah Johnson reviewed the batch."
    masked, counts = mask_payload({"description": text})
    assert "Sarah" not in masked["description"]
    assert "Johnson" not in masked["description"]
    assert counts["names"] >= 1


def test_prose_name_masked():
    text = "Sarah Johnson reviewed the batch record."
    masked, counts = mask_payload({"description": text})
    assert "Sarah Johnson" not in masked["description"]
    assert counts["names"] >= 1


def test_labelled_name_masked():
    text = "employee name: Jane Doe filed the ticket."
    masked, counts = mask_payload({"description": text})
    assert "Jane Doe" not in masked["description"]
    assert counts["names"] >= 1


def test_non_latin_name_masked():
    text = "田中太郎 reviewed the batch."
    masked, counts = mask_payload({"description": text})
    assert "田中太郎" not in masked["description"]
    assert counts["names"] >= 1


def test_stoplist_avoids_non_name_false_positives():
    text = ("Critical Tier 1 vendor not audited; Quality Approver notified; "
            "Adjacent Grade A room exceeded the limit.")
    masked, counts = mask_payload({"description": text})
    assert "Critical Tier" in masked["description"]
    assert "Quality Approver" in masked["description"]
    assert "Adjacent Grade" in masked["description"]
    assert counts.get("names", 0) == 0


def test_domain_phrases_not_masked():
    for phrase in (
        "Change Control request",
        "Maintenance Schedule update",
        "Deviation Report",
        "Quality Approver notified",
    ):
        masked, counts = mask_payload({"description": phrase})
        assert phrase in masked["description"], f"domain phrase redacted: {phrase!r} -> {masked['description']!r}"
        assert counts.get("names", 0) == 0, counts


def test_other_domain_phrases_not_masked():
    text = (
        "Preventive Action plan, Data Integrity review, Deviation Management, "
        "Aseptic Processing, Security Lead and Aseptic Processing."
    )
    masked, counts = mask_payload({"description": text})
    assert masked["description"] == text
    assert counts.get("names", 0) == 0, counts


def test_domain_phrase_and_person_name_in_same_text():
    text = "Sarah Johnson submitted a Change Control request and notified the Quality Approver."
    masked, counts = mask_payload({"description": text})
    assert "Sarah Johnson" not in masked["description"]
    assert "Change Control request" in masked["description"]
    assert "Quality Approver" in masked["description"]
    assert counts["names"] == 1


def test_all_patterns_together():
    text = (
        "Dr. Sarah Johnson (alice@example.com, EMP-12345, 555-123-4567, "
        "SSN 123-45-6789, card 4111-1111-1111-1111) reported it."
    )
    masked, counts = mask_payload({"description": text})
    assert "Sarah" not in masked["description"]
    assert "alice@example.com" not in masked["description"]
    assert "EMP-12345" not in masked["description"]
    assert "555-123-4567" not in masked["description"]
    assert "123-45-6789" not in masked["description"]
    assert "4111-1111-1111-1111" not in masked["description"]
    assert counts["emails"] == 1
    assert counts["employee_ids"] == 1
    assert counts["names"] >= 1
    assert counts["phones"] == 1
    assert counts["ssns"] == 1
    assert counts["credit_cards"] == 1
