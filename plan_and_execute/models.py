"""Plan-and-Execute 核心数据结构与跨模型强容错解析器。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_LINE_PREFIX_RE = re.compile(
    r"^\s*(?:[-*•]\s+|\d+\s*[.)、:：]\s*|步骤\s*\d+\s*[:：.)]?\s*)"
)


@dataclass(frozen=True)
class StepExecutionOutcome:
    """单步执行器返回的结构化结果（含浓缩输出与 Subagent 可观测统计）。"""

    output: str
    executor_type: str = "custom"
    sub_steps: int = 1
    tool_calls_used: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ExecutionRecord:
    """单步执行完成后的主循环记录（仅向 Planner/Replanner 传递浓缩后的 output）。"""

    step_index: int
    step: str
    output: str
    executor_type: str = "custom"
    sub_steps: int = 1
    tool_calls_used: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReplanDecision:
    """Replanner 的结构化重规划决策。"""

    action: Literal["continue", "finish"]
    remaining_steps: list[str] = field(default_factory=list)
    final_answer: str = ""
    reason: str = ""


@dataclass(frozen=True)
class PlanResult:
    """PlanAndExecuteAgent.run 的结构化返回值。"""

    goal: str
    initial_plan: list[str]
    final_answer: str
    completed: bool
    steps_executed: int
    past_steps: list[ExecutionRecord]
    plan_history: list[list[str]]

    def __str__(self) -> str:
        return self.final_answer


def _extract_json_value(raw_text: str) -> Any | None:
    """容错提取 JSON 对象或数组：依次尝试原文、Markdown 代码块与最外层括号切片。"""
    text = raw_text.strip()
    if not text:
        return None

    candidates = [text]
    fence_match = _JSON_FENCE_RE.search(text)
    if fence_match:
        candidates.append(fence_match.group(1).strip())

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end > start:
            candidates.append(text[start : end + 1])

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    return None


def _normalize_step_list(raw_items: Any, max_steps: int) -> list[str]:
    if not isinstance(raw_items, list):
        return []

    steps: list[str] = []
    for item in raw_items:
        if isinstance(item, str):
            cleaned = item.strip()
        elif isinstance(item, dict):
            cleaned = str(
                item.get("step") or item.get("task") or item.get("description") or ""
            ).strip()
        else:
            cleaned = str(item).strip()

        if cleaned:
            steps.append(cleaned)
        if len(steps) >= max_steps:
            break

    return steps


def parse_plan_steps(raw_text: str, max_steps: int = 8) -> list[str]:
    """将 Planner 的输出稳健解析为有序步骤列表（兼容 JSON 与编号文本列表兜底）。"""
    parsed = _extract_json_value(raw_text)
    if isinstance(parsed, dict):
        steps = _normalize_step_list(
            parsed.get("steps") if "steps" in parsed else parsed.get("plan"),
            max_steps,
        )
        if steps:
            return steps
    elif isinstance(parsed, list):
        steps = _normalize_step_list(parsed, max_steps)
        if steps:
            return steps

    # 降级：兼容弱模型输出的编号或无序列表文本
    fallback_steps: list[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("```"):
            continue
        cleaned = _LINE_PREFIX_RE.sub("", stripped).strip()
        if cleaned:
            fallback_steps.append(cleaned)
        if len(fallback_steps) >= max_steps:
            break

    return fallback_steps


def parse_replan_decision(
    raw_text: str,
    fallback_remaining: list[str],
    max_steps: int = 8,
) -> ReplanDecision:
    """将 Replanner 输出解析为 ReplanDecision（解析失败时安全保留原剩余计划）。"""
    parsed = _extract_json_value(raw_text)
    if not isinstance(parsed, dict):
        return ReplanDecision(
            action="continue",
            remaining_steps=list(fallback_remaining[:max_steps]),
            reason="Replanner 输出非标准 JSON，沿用原剩余计划继续推进。",
        )

    raw_action = str(parsed.get("action", "continue")).strip().lower()
    reason = str(parsed.get("reason", "")).strip()
    final_answer = str(parsed.get("final_answer", "")).strip()

    if raw_action in {"finish", "done", "complete", "completed", "respond"}:
        return ReplanDecision(
            action="finish",
            remaining_steps=[],
            final_answer=final_answer,
            reason=reason or "信息已充足，提前结束规划循环。",
        )

    if "remaining_steps" in parsed:
        next_steps = _normalize_step_list(parsed.get("remaining_steps"), max_steps)
    elif "steps" in parsed:
        next_steps = _normalize_step_list(parsed.get("steps"), max_steps)
    else:
        next_steps = list(fallback_remaining[:max_steps])

    return ReplanDecision(
        action="continue",
        remaining_steps=next_steps,
        reason=reason,
    )
