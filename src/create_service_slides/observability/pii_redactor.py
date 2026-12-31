"""Active PII redaction pipeline for structured logging and memory persistence.

Supports Google Cloud Sensitive Data Protection (Cloud DLP API) when enabled
via ``ENABLE_CLOUD_DLP=true`` and ``GCP_PROJECT_ID``, layered with an always-on
deterministic local scrubber covering:
- Email addresses
- Phone numbers (UK & international formats)
- UK bank sort codes (``XX-XX-XX``) and 8-digit bank account numbers
- Payment card numbers
- Personal member names attached to birthdays, Bible readers, or prayer notes
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Deterministic PII regex patterns applied before logs & long-term memory writes
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_UK_SORT_CODE_RE = re.compile(r"(?i)\b(sort\s*code[:\s-]*)?(\d{2}-\d{2}-\d{2})\b")
_ACCOUNT_NUM_RE = re.compile(r"(?i)(account\s*(?:number|no\.?|#)?[:\s-]*)(\d{8,12})\b")
_CARD_NUM_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-]?(?:\(0?\d{1,4}\)|\d{2,5})[\s.-]?\d{3,4}(?:[\s.-]?\d{3,4})?|\b0\d{2,4}[\s.-]?\d{3,4}[\s.-]?\d{3,4}|\(\d{3}\)[\s.-]?\d{3}[\s.-]?\d{4})\b"
)
_BIRTHDAY_INLINE_RE = re.compile(
    r"(?i)\b(birthdays?\s*:\s*)([^\n.]+)"
)
_BIRTHDAY_BULLET_RE = re.compile(
    r"(?im)^(\s*[-*]\s*)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})(\s*\([^)\n]+\))"
)
_LABELED_PERSON_RE = re.compile(
    r"(?i)\b(read\s+by|led\s+by|pray\s+for|birthday\s+for)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})"
)

# Dictionary keys whose values are always redacted when logged or persisted to memory
_SENSITIVE_KEYS = frozenset(
    {
        "email",
        "phone",
        "password",
        "api_key",
        "token",
        "secret",
        "authorization",
        "sort_code",
        "account_number",
        "bank_details",
        "birthdays",
        "birthday_names",
        "bible_reader",
    }
)


@dataclass
class RedactionResult:
    """Result returned by ``PIIRedactor.redact_text`` with redaction audit counts."""

    redacted_text: str
    redaction_count: int
    used_cloud_dlp: bool = False


class PIIRedactor:
    """Scrubs sensitive PII from text and nested JSON payloads before storage."""

    def __init__(
        self,
        *,
        project_id: str = "",
        enable_cloud_dlp: bool = False,
        dlp_client: Any | None = None,
    ) -> None:
        self._project_id = project_id
        self._enable_cloud_dlp = enable_cloud_dlp and bool(project_id)
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if not self._enable_cloud_dlp:
            return None
        if self._dlp_client is not None:
            return self._dlp_client
        try:
            from google.cloud import dlp_v2  # type: ignore[import-untyped]
        except ImportError:
            return None
        self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _redact_with_cloud_dlp(self, text: str) -> str | None:
        """Invoke Google Cloud DLP deidentify_content when enabled."""
        client = self._get_dlp_client()
        if client is None:
            return None
        parent = f"projects/{self._project_id}/locations/global"
        inspect_config = {
            "info_types": [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "PERSON_NAME"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "UK_NATIONAL_INSURANCE_NUMBER"},
                {"name": "IBAN_CODE"},
            ]
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        try:
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return str(response.item.value)
        except Exception:  # noqa: BLE001
            # Fail safely back to deterministic regex scrubbing without dropping redaction
            return None

    def redact_text(self, text: str) -> RedactionResult:
        """Scrub PII from a free-form string using Cloud DLP + deterministic regexes."""
        if not text:
            return RedactionResult(redacted_text=text, redaction_count=0)

        used_dlp = False
        working = text
        count = 0

        if self._enable_cloud_dlp:
            dlp_result = self._redact_with_cloud_dlp(working)
            if dlp_result is not None:
                if dlp_result != working:
                    count += 1
                working = dlp_result
                used_dlp = True

        # Always apply deterministic local regex passes (defense in depth)
        working, n = _EMAIL_RE.subn("[REDACTED_EMAIL]", working)
        count += n

        working, n = _UK_SORT_CODE_RE.subn(
            lambda m: f"{m.group(1) or ''}[REDACTED_SORT_CODE]", working
        )
        count += n

        working, n = _ACCOUNT_NUM_RE.subn(
            lambda m: f"{m.group(1)}[REDACTED_ACCOUNT_NUMBER]", working
        )
        count += n

        working, n = _CARD_NUM_RE.subn("[REDACTED_CARD_NUMBER]", working)
        count += n

        working, n = _PHONE_RE.subn("[REDACTED_PHONE]", working)
        count += n

        working, n = _BIRTHDAY_INLINE_RE.subn(
            lambda m: f"{m.group(1)}[REDACTED_BIRTHDAYS]", working
        )
        count += n

        working, n = _BIRTHDAY_BULLET_RE.subn(
            lambda m: f"{m.group(1)}[REDACTED_PERSON] ([REDACTED_DATE])", working
        )
        count += n

        working, n = _LABELED_PERSON_RE.subn(
            lambda m: f"{m.group(1)} [REDACTED_PERSON]", working
        )
        count += n

        return RedactionResult(
            redacted_text=working,
            redaction_count=count,
            used_cloud_dlp=used_dlp,
        )

    def redact_value(self, value: Any, *, key_name: str | None = None) -> Any:
        """Recursively scrub PII from strings, dicts, and lists before logging/storage."""
        if key_name and key_name.lower() in _SENSITIVE_KEYS:
            if isinstance(value, list):
                return f"[REDACTED_{key_name.upper()}:count={len(value)}]"
            return f"[REDACTED_{key_name.upper()}]"

        if isinstance(value, str):
            return self.redact_text(value).redacted_text
        if isinstance(value, dict):
            return {
                str(k): self.redact_value(v, key_name=str(k))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.redact_value(item) for item in value]
        if isinstance(value, tuple):
            return [self.redact_value(item) for item in value]
        return value


_DEFAULT_REDACTOR: PIIRedactor | None = None


def get_pii_redactor(
    *, project_id: str = "", enable_cloud_dlp: bool = False
) -> PIIRedactor:
    """Return a shared ``PIIRedactor`` instance."""
    global _DEFAULT_REDACTOR
    if _DEFAULT_REDACTOR is None or enable_cloud_dlp:
        _DEFAULT_REDACTOR = PIIRedactor(
            project_id=project_id, enable_cloud_dlp=enable_cloud_dlp
        )
    return _DEFAULT_REDACTOR
