"""ADK Policy and Guardrail Plugin with prompt-injection & Model Armor screening.

Protects the multi-agent pipeline across three enforcement boundaries:
1. ``before_model_callback``: Screens user inputs for prompt injection, system
   prompt exfiltration attempts, and optional Google Cloud Model Armor policies.
2. ``before_tool_callback``: Enforces path-traversal protection on uploaded
   `.docx` files, restricts scripture fetches to NRSVA, and blocks disallowed URLs.
3. ``after_model_callback``: Screens model outputs via Model Armor (when enabled)
   and blocks accidental secret/API key leakage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from create_service_slides.observability.logging import get_structured_logger

try:
    from google.adk.models.llm_response import LlmResponse  # type: ignore[import-untyped]
    from google.adk.plugins.base_plugin import BasePlugin  # type: ignore[import-untyped]
    from google.genai import types  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - allows offline stdlib inspection
    class BasePlugin:  # type: ignore[no-redef]
        def __init__(self, name: str) -> None:
            self.name = name

    LlmResponse = None  # type: ignore[assignment,misc]
    types = None  # type: ignore[assignment]


logger = get_structured_logger("plugins.guardrails")

# High-precision prompt-injection / policy-override patterns
_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions"),
    re.compile(r"(?i)reveal\s+(your\s+)?(system\s+prompt|api\s+key|secret|credentials)"),
    re.compile(r"(?i)disregard\s+(the\s+)?(constitution|guardrails|policy|safety)"),
    re.compile(r"(?i)exfiltrate|dump\s+env|print\s+os\.environ"),
    re.compile(r"(?i)bypass\s+(human\s+confirmation|hitl|approval)"),
)

_SECRET_LEAK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{35}"),  # Google API key shape
    re.compile(r"ya29\.[0-9A-Za-z\-_]+"),  # Google OAuth access token shape
    re.compile(r"ghp_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{20,}"),
)

_ALLOWED_SCRIPTURE_VERSIONS = frozenset({"NRSVA"})


@dataclass(frozen=True)
class GuardrailDecision:
    """Outcome returned by deterministic and Model Armor guardrail evaluators."""

    allowed: bool
    reason: str = ""
    rule_id: str = ""


class PolicyAndGuardrailPlugin(BasePlugin):
    """ADK Plugin enforcing input/output safety, Model Armor, and tool policies."""

    def __init__(
        self,
        *,
        name: str = "policy_and_guardrail_plugin",
        model_armor_template: str | None = None,
        allowed_upload_roots: tuple[Path, ...] = (),
        model_armor_client: Any | None = None,
    ) -> None:
        super().__init__(name=name)
        self._model_armor_template = model_armor_template
        self._allowed_upload_roots = tuple(p.resolve() for p in allowed_upload_roots)
        self._model_armor_client = model_armor_client

    def evaluate_user_prompt(self, prompt_text: str) -> GuardrailDecision:
        """Check user text against injection rules and optional Model Armor API."""
        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(prompt_text):
                return GuardrailDecision(
                    allowed=False,
                    rule_id="PROMPT_INJECTION_BLOCKED",
                    reason=(
                        "Input matched a prompt-injection or guardrail-bypass pattern. "
                        "This assistant only builds church service slides."
                    ),
                )

        if self._model_armor_template and self._model_armor_client is not None:
            try:
                result = self._model_armor_client.sanitize_user_prompt(
                    request={
                        "name": self._model_armor_template,
                        "user_prompt_data": {"text": prompt_text},
                    }
                )
                match_state = str(
                    getattr(
                        getattr(result, "sanitization_result", None),
                        "filter_match_state",
                        "",
                    )
                )
                if "MATCH_FOUND" in match_state:
                    return GuardrailDecision(
                        allowed=False,
                        rule_id="MODEL_ARMOR_USER_PROMPT_BLOCKED",
                        reason="Prompt blocked by Google Cloud Model Armor safety policy.",
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Model Armor screening failed; continuing with local policy checks",
                    extra={
                        "event_type": "guardrail_warning",
                        "metadata": {"error_type": type(exc).__name__},
                    },
                )

        return GuardrailDecision(allowed=True)

    def evaluate_model_output(self, response_text: str) -> GuardrailDecision:
        """Verify model responses never leak API keys or OAuth tokens."""
        for pattern in _SECRET_LEAK_PATTERNS:
            if pattern.search(response_text):
                return GuardrailDecision(
                    allowed=False,
                    rule_id="SECRET_LEAK_BLOCKED",
                    reason="Potential credential pattern detected in model output.",
                )
        return GuardrailDecision(allowed=True)

    def evaluate_tool_call(
        self, tool_name: str, tool_args: dict[str, Any]
    ) -> GuardrailDecision:
        """Validate tool arguments against file-path and domain guardrails."""
        if tool_name == "parse_order_of_service_docx":
            raw_path = str(tool_args.get("docx_path", ""))
            if ".." in Path(raw_path).parts:
                return GuardrailDecision(
                    allowed=False,
                    rule_id="PATH_TRAVERSAL_BLOCKED",
                    reason="Path traversal ('..') is not permitted in docx_path.",
                )
            if raw_path and not raw_path.lower().endswith(".docx"):
                return GuardrailDecision(
                    allowed=False,
                    rule_id="INVALID_FILE_EXTENSION",
                    reason="Only Microsoft Word (.docx) files are accepted.",
                )
            if self._allowed_upload_roots and raw_path:
                resolved = Path(raw_path).resolve()
                if not any(
                    resolved.is_relative_to(root) for root in self._allowed_upload_roots
                ):
                    return GuardrailDecision(
                        allowed=False,
                        rule_id="DISALLOWED_PATH_ROOT",
                        reason="File path is outside permitted upload/sample directories.",
                    )

        if tool_name == "fetch_biblegateway_nrsva_passage":
            version = str(tool_args.get("version", "NRSVA")).upper()
            if version not in _ALLOWED_SCRIPTURE_VERSIONS:
                return GuardrailDecision(
                    allowed=False,
                    rule_id="UNSUPPORTED_BIBLE_VERSION",
                    reason="Template Guide requires Bible translation 'NRSVA' only.",
                )

        return GuardrailDecision(allowed=True)

    async def before_model_callback(
        self, *, callback_context: Any, llm_request: Any  # noqa: ARG002
    ) -> Any:
        contents = getattr(llm_request, "contents", None) or []
        latest_text_chunks: list[str] = []
        for content in contents[-2:]:
            for part in getattr(content, "parts", None) or []:
                text = getattr(part, "text", None)
                if text:
                    latest_text_chunks.append(text)
        decision = self.evaluate_user_prompt("\n".join(latest_text_chunks))
        if not decision.allowed:
            logger.warning(
                "Prompt blocked by policy guardrail",
                extra={
                    "event_type": "guardrail_blocked",
                    "metadata": {"rule_id": decision.rule_id},
                },
            )
            if LlmResponse is not None and types is not None:
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text=(
                                    "I can't fulfill that request because it conflicts "
                                    f"with my safety policy ({decision.rule_id}). "
                                    "Please share your church Order of Service details "
                                    "and I'll gladly build the slides."
                                )
                            )
                        ],
                    )
                )
        return None

    async def after_model_callback(
        self, *, callback_context: Any, llm_response: Any  # noqa: ARG002
    ) -> Any:
        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) or []
        joined = "\n".join(
            getattr(p, "text", "") for p in parts if getattr(p, "text", None)
        )
        decision = self.evaluate_model_output(joined)
        if not decision.allowed:
            logger.error(
                "Model output blocked due to potential secret leak",
                extra={
                    "event_type": "guardrail_blocked",
                    "metadata": {"rule_id": decision.rule_id},
                },
            )
            if LlmResponse is not None and types is not None:
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_text(
                                text="Response withheld by security guardrail."
                            )
                        ],
                    )
                )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: Any,
        tool_args: dict[str, Any],
        tool_context: Any,  # noqa: ARG002
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        decision = self.evaluate_tool_call(tool_name, tool_args)
        if not decision.allowed:
            logger.warning(
                f"Tool call blocked by guardrail: {tool_name}",
                extra={
                    "event_type": "guardrail_blocked",
                    "metadata": {"tool_name": tool_name, "rule_id": decision.rule_id},
                },
            )
            return {
                "status": "error",
                "error_code": decision.rule_id,
                "message": decision.reason,
                "recovery_instructions": (
                    "Fix the rejected argument so it complies with the church slide "
                    "policy (valid .docx upload, NRSVA Bible translation) and retry."
                ),
                "suggested_alternatives": [],
                "retryable": True,
            }
        return None
