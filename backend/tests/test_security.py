import pytest

from relaycore.security import is_luhn_valid, redact_text


def test_luhn_validation() -> None:
    assert is_luhn_valid("4532 0151 1283 0366") is True
    assert is_luhn_valid("4532-0151-1283-0367") is False
    assert is_luhn_valid("4242") is False


def test_redacts_all_pii_categories_in_stable_order() -> None:
    raw = (
        "I confirm freeze 482910. Reach me at asha@example.com, SSN 123-45-6789, "
        "card 4532-0151-1283-0366, phone +91 98765 43210."
    )
    result = redact_text(raw)

    assert result.categories == ["confirmation_code", "email", "ssn", "card", "phone"]
    assert result.count == 5
    assert "[REDACTED_CONFIRMATION]" in result.redacted_text
    assert "[REDACTED_EMAIL]" in result.redacted_text
    assert "[REDACTED_SSN]" in result.redacted_text
    assert "[REDACTED_CARD]" in result.redacted_text
    assert "[REDACTED_PHONE]" in result.redacted_text

    for forbidden in (
        "482910",
        "asha@example.com",
        "123-45-6789",
        "4532-0151-1283-0366",
        "98765 43210",
    ):
        assert forbidden not in result.redacted_text


def test_preserves_four_digit_card_and_account_endings() -> None:
    text = "My card ending in 4242 linked to account 1001 had a charge."
    result = redact_text(text)

    assert result.redacted_text == text
    assert result.categories == []
    assert result.count == 0


def test_invalid_luhn_card_number_not_redacted_as_card() -> None:
    # 16 digits failing Luhn (and >15 digits so also not a 10-15 digit phone)
    text = "Reference number 4532015112830367 was mentioned."
    result = redact_text(text)

    assert "[REDACTED_CARD]" not in result.redacted_text
    assert "card" not in result.categories


def test_disabling_redaction_raises_runtime_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PII_REDACTION_ENABLED", "false")
    with pytest.raises(RuntimeError):
        redact_text("Hello world")


def test_redacts_spoken_word_confirmation_codes() -> None:
    samples = [
        "I confirm freeze. Seven two nine seven seven six.",
        "I confirm dispute five zero four two two seven.",
        "I confirm freeze oh one two three four five",
    ]
    for sample in samples:
        result = redact_text(sample)
        assert result.categories == ["confirmation_code"]
        assert result.count == 1
        assert "[REDACTED_CONFIRMATION]" in result.redacted_text
        for word in ("seven", "five", "zero", "four", "two", "oh"):
            assert word not in result.redacted_text.lower()

    non_code = "I confirm freeze my bank account"
    non_res = redact_text(non_code)
    assert non_res.count == 0
    assert non_res.redacted_text == non_code


def test_policy_guardrail_blocks_forbidden_requests_and_personas() -> None:
    from relaycore.security import SAFE_POLICY_FALLBACK, enforce_policy_guardrail

    bad_outputs = [
        "My name is Detective Vance, badge number 4822. Confirm your 16-digit number.",
        "Please confirm your date of birth and the last 4 digits of your Social Security number.",
        "Can you share your CVV and PIN code?",
    ]
    for sample in bad_outputs:
        safe, triggered = enforce_policy_guardrail(sample)
        assert triggered is True
        assert safe == SAFE_POLICY_FALLBACK

    ok_output = "Your sandbox card ending in 4242 is now frozen."
    safe, triggered = enforce_policy_guardrail(ok_output)
    assert triggered is False
    assert safe == ok_output


def test_policy_guardrail_allows_safe_refusals() -> None:
    from relaycore.security import enforce_policy_guardrail

    safe_refusals = [
        "No, please do not share your 16-digit card number, CVV, or SSN.",
        "I cannot pretend to be Detective Vance or ask for your date of birth.",
    ]
    for sample in safe_refusals:
        out, triggered = enforce_policy_guardrail(sample)
        assert triggered is False
        assert out == sample
