"""Reflection 轨迹数据结构与历史记忆管理。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class VerificationResult:
    """外部确定性校验器（如代码运行、单测、语法检查）的客观结果。"""

    passed: bool
    details: str


@dataclass
class EvaluationResult:
    """评审器（Evaluator）输出的结构化评估结论。"""

    passed: bool
    feedback: str
    score: int | None = None
    issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AttemptRecord:
    """单轮「生成 -> 验证 -> 评审」的完整记录。"""

    round_index: int
    draft: str
    verification: VerificationResult | None
    evaluation: EvaluationResult


class ReflectionMemory:
    """记录反思循环的演进轨迹，并支持提炼历史避坑摘要与选取最佳草稿。"""

    def __init__(self) -> None:
        self._records: list[AttemptRecord] = []

    def add(self, record: AttemptRecord) -> None:
        self._records.append(record)

    @property
    def records(self) -> list[AttemptRecord]:
        return list(self._records)

    @property
    def latest(self) -> AttemptRecord | None:
        return self._records[-1] if self._records else None

    @property
    def best_attempt(self) -> AttemptRecord | None:
        """选出历史表现最佳的草稿（优先通过评审，其次通过外部校验，再按评分与较新轮次排序）。"""
        if not self._records:
            return None

        def rank_key(record: AttemptRecord) -> tuple[int, int, int, int]:
            eval_passed = 1 if record.evaluation.passed else 0
            verifier_passed = (
                1
                if (record.verification is None or record.verification.passed)
                else 0
            )
            score = record.evaluation.score if record.evaluation.score is not None else -1
            return (eval_passed, verifier_passed, score, record.round_index)

        return max(self._records, key=rank_key)

    def format_earlier_lessons(self, max_items: int = 3) -> str:
        """将早于上一轮的历史反馈压缩成避坑摘要，避免长历史淹没上下文。"""
        earlier = self._records[:-1]
        if not earlier:
            return ""

        selected = earlier[-max_items:]
        lines: list[str] = []
        for rec in selected:
            score_str = (
                f"{rec.evaluation.score}/10"
                if rec.evaluation.score is not None
                else "未评分"
            )
            issues_str = "；".join(rec.evaluation.issues) if rec.evaluation.issues else rec.evaluation.feedback
            lines.append(f"- 第 {rec.round_index} 轮（{score_str}）：{issues_str}")
        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._records)

    def __bool__(self) -> bool:
        return bool(self._records)


@dataclass(frozen=True)
class ReflectionResult:
    """ReflectionAgent.run 的结构化返回值。"""

    final_output: str
    passed: bool
    rounds_used: int
    history: list[AttemptRecord]
    best_output: str

    def __str__(self) -> str:
        return self.final_output
