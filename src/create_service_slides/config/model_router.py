"""Strategic model routing between fast Flash models and high-reasoning Pro models.

Maps each agent role and task complexity level to the most cost-effective and
capable Gemini model:
- ``gemini-2.5-pro``: Complex coordination, liturgical bold-span disambiguation,
  multi-slide pagination layout, and strict compliance self-evaluation.
- ``gemini-2.5-flash``: Fast deterministic tool orchestration (BibleGateway
  NRSVA fetching, 3-tier hymn lookup, and Google Slides batch execution).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TaskComplexity(str, Enum):
    """Complexity tier driving strategic Gemini model selection."""

    FAST_EXECUTION = "fast_execution"
    DEEP_REASONING = "deep_reasoning"


class AgentRole(str, Enum):
    """Named specialist roles in the Church Service Slide Builder topology."""

    COORDINATOR = "service_slides_coordinator"
    INTAKE = "order_of_service_intake_agent"
    SCRIPTURE_FETCHER = "scripture_fetcher_agent"
    SONG_LOOKUP = "worship_song_lookup_agent"
    LAYOUT_ARCHITECT = "slide_layout_architect_agent"
    COMPLIANCE_REVIEWER = "slide_compliance_reviewer_agent"
    SLIDES_PUBLISHER = "google_slides_publisher_agent"


_ROLE_COMPLEXITY: dict[AgentRole, TaskComplexity] = {
    AgentRole.COORDINATOR: TaskComplexity.DEEP_REASONING,
    AgentRole.INTAKE: TaskComplexity.DEEP_REASONING,
    AgentRole.SCRIPTURE_FETCHER: TaskComplexity.FAST_EXECUTION,
    AgentRole.SONG_LOOKUP: TaskComplexity.FAST_EXECUTION,
    AgentRole.LAYOUT_ARCHITECT: TaskComplexity.DEEP_REASONING,
    AgentRole.COMPLIANCE_REVIEWER: TaskComplexity.DEEP_REASONING,
    AgentRole.SLIDES_PUBLISHER: TaskComplexity.FAST_EXECUTION,
}


@dataclass(frozen=True)
class ModelSelection:
    """Structured record explaining why a model was chosen for an agent role."""

    role: AgentRole
    complexity: TaskComplexity
    model_name: str
    rationale: str


class ModelRouter:
    """Routes ADK agent roles to the optimal Gemini model tier."""

    def __init__(
        self,
        *,
        pro_model: str = "gemini-2.5-pro",
        flash_model: str = "gemini-2.5-flash",
    ) -> None:
        self.pro_model = pro_model
        self.flash_model = flash_model

    def select_for_role(self, role: AgentRole) -> ModelSelection:
        """Select the optimal model for a specific specialist agent role."""
        complexity = _ROLE_COMPLEXITY[role]
        if complexity == TaskComplexity.DEEP_REASONING:
            return ModelSelection(
                role=role,
                complexity=complexity,
                model_name=self.pro_model,
                rationale=(
                    "Requires nuanced liturgical reasoning, multi-turn planning, "
                    "or strict visual/compliance verification."
                ),
            )
        return ModelSelection(
            role=role,
            complexity=complexity,
            model_name=self.flash_model,
            rationale=(
                "High-speed, low-latency retrieval or deterministic tool "
                "orchestration where Flash provides optimal cost and throughput."
            ),
        )

    def select_for_complexity(self, complexity: TaskComplexity) -> str:
        """Return the model name for an arbitrary task complexity level."""
        return (
            self.pro_model
            if complexity == TaskComplexity.DEEP_REASONING
            else self.flash_model
        )

    def summary(self) -> dict[str, str]:
        """Return a mapping of all agent role names to their assigned models."""
        return {role.value: self.select_for_role(role).model_name for role in AgentRole}
