"""Token-aware sliding-window history compaction for multi-turn slide editing.

Works alongside ADK's ``EventsCompactionConfig`` and ``ContextCacheConfig`` so
iterative worship-slide planning conversations (multiple `.docx` revisions,
scripture updates, notice additions) never hit context-window bloat.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ChatTurn:
    """Single conversational turn tracked for compaction."""

    role: str
    content: str


@dataclass
class CompactedHistory:
    """Compacted conversation view combining a rolling summary + recent window."""

    rolling_summary: str
    recent_turns: list[ChatTurn] = field(default_factory=list)
    compacted_turn_count: int = 0
    estimated_tokens: int = 0


class SlidingWindowContextCompactor:
    """Compacts older conversation turns when estimated tokens exceed budget."""

    def __init__(
        self,
        *,
        max_token_budget: int = 6000,
        recent_turns_to_keep: int = 6,
        max_summary_chars: int = 1200,
    ) -> None:
        if max_token_budget < 200:
            raise ValueError("max_token_budget must be at least 200 tokens.")
        self.max_token_budget = max_token_budget
        self.recent_turns_to_keep = recent_turns_to_keep
        self.max_summary_chars = max_summary_chars

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Fast deterministic token estimate (~4 characters per token)."""
        return max(1, (len(text) + 3) // 4) if text else 0

    def compact(self, turns: list[ChatTurn]) -> CompactedHistory:
        """Summarize older turns when total tokens exceed ``max_token_budget``."""
        total_tokens = sum(self.estimate_tokens(t.content) for t in turns)
        if total_tokens <= self.max_token_budget or len(turns) <= self.recent_turns_to_keep:
            return CompactedHistory(
                rolling_summary="",
                recent_turns=list(turns),
                compacted_turn_count=0,
                estimated_tokens=total_tokens,
            )

        split_idx = max(1, len(turns) - self.recent_turns_to_keep)
        older = turns[:split_idx]
        recent = list(turns[split_idx:])

        summary_bullets: list[str] = []
        for turn in older:
            snippet = " ".join(turn.content.split())[:140]
            summary_bullets.append(f"- {turn.role}: {snippet}")

        summary = "Earlier session context (compacted):\n" + "\n".join(summary_bullets)
        if len(summary) > self.max_summary_chars:
            summary = summary[: self.max_summary_chars - 3].rstrip() + "..."

        compacted_tokens = self.estimate_tokens(summary) + sum(
            self.estimate_tokens(t.content) for t in recent
        )

        # If recent turns alone still breach budget, trim oldest recent turns conservatively
        while compacted_tokens > self.max_token_budget and len(recent) > 2:
            dropped = recent.pop(0)
            compacted_tokens -= self.estimate_tokens(dropped.content)
            split_idx += 1

        return CompactedHistory(
            rolling_summary=summary,
            recent_turns=recent,
            compacted_turn_count=split_idx,
            estimated_tokens=compacted_tokens,
        )
