"""Redact configured patterns before constructing a portable event."""
import re

RULE_VERSION = "1"
RULES = [
    # Remove the whole header and labelled secret line, including quoted or spaced values.
    (r"(?im)\b(?:proxy-)?authorization\s*[:=]\s*[^\r\n]*", "[AUTH]"),
    (r"(?i)\b(?:bearer|basic)\s+[a-z0-9._~+/=-]+", "[AUTH]"),
    (r"(?im)\b(?:password|passwd|passcode|otp|one[- ]time(?:\s+(?:password|code))?|verification code|api[-_ ]?key|cvv|cvc|secret(?: key)?|card (?:number|details))\b\s*(?::|=|is\b)?\s*[^\r\n]+", "[SECRET]"),
    (r"(?i)\b(?:sk|pk)[-_](?:live[-_]|test[-_])?[a-z0-9_-]{10,}", "[KEY]"),
    (r"(?i)[a-z0-9.!#$%&'*+/=?^_\x60{|}~-]+@[a-z0-9.-]+\.[a-z]{2,}", "[EMAIL]"),
    (r"(?i)\b(?:acct|account|customer)[ _-]*(?:id|number|no\.?)?\s*(?:[:=#-]|\bis\b)?\s*(?=[a-z0-9_-]*\d)[a-z0-9_-]+", "[ACCOUNT]"),
    (r"(?<!\w)\+?(?:\d[\s().-]*){7,19}(?!\d)", "[NUMBER]"),
    (r"(?<!\w)\d{4,6}(?!\w)", "[CODE]"),
]


def redact(value: str) -> str:
    for pattern, replacement in RULES:
        value = re.sub(pattern, replacement, value)
    return value[:4000]
