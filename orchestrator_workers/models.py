"""Orchestrator-Workers 核心数据结构与容错拆单 JSON 解析器。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class WorkerSpec:
    """单个专职 Worker 的角色画像与独立参数配置。"""

    name: str
    role: str
    description: str
    system_prompt: str
    model: str | None = None
    temperature: float = 0.3


@dataclass(frozen=True)
class SubTask:
    """主管动态拆解并派发给指定 Worker 的自包含子任务单。"""

    task_id: str
    worker: str
    title: str
    brief: str


@dataclass(frozen=True)
class OrchestrationPlan:
    """Orchestrator 拆单结果。"""

    reasoning: str
    subtasks: list[SubTask] = field(default_factory=list)


@dataclass(frozen=True)
class WorkerResult:
    """单个 Worker 执行子任务后的交付记录（支持单路失败隔离）。"""

    task_id: str
    worker: str
    role: str
    title: str
    output: str
    success: bool = True
    error: str = ""
    duration_ms: int = 0


@dataclass(frozen=True)
class OrchestratorResult:
    """OrchestratorWorkersAgent.run 的结构化返回值。"""

    task: str
    reasoning: str
    subtasks: list[SubTask]
    worker_results: list[WorkerResult]
    final_answer: str

    def __str__(self) -> str:
        return self.final_answer


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    text = raw_text.strip()
    if not text:
        return None

    candidates = [text]
    fence_match = _JSON_FENCE_RE.search(text)
    if fence_match:
        candidates.append(fence_match.group(1).strip())

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed

    return None


def parse_orchestration_plan(
    raw_text: str,
    valid_workers: list[str],
    max_subtasks: int,
    fallback_task: str,
) -> OrchestrationPlan:
    """将 Orchestrator 输出的 JSON 稳健解析为 OrchestrationPlan（未知专家名自动回退）。"""
    if not valid_workers:
        raise ValueError("valid_workers 不能为空")

    default_worker = valid_workers[0]
    valid_set = set(valid_workers)
    data = _extract_json_dict(raw_text)

    if data is None:
        return OrchestrationPlan(
            reasoning="Orchestrator 输出非标准 JSON，已降级为单子任务执行。",
            subtasks=[
                SubTask(
                    task_id="t1",
                    worker=default_worker,
                    title="主任务分析",
                    brief=fallback_task,
                )
            ],
        )

    reasoning = str(data.get("reasoning", "")).strip()
    raw_subtasks = data.get("subtasks") or data.get("tasks") or []
    subtasks: list[SubTask] = []

    if isinstance(raw_subtasks, list):
        for idx, item in enumerate(raw_subtasks, 1):
            if len(subtasks) >= max_subtasks:
                break
            if not isinstance(item, dict):
                continue

            brief = str(item.get("brief") or item.get("description") or "").strip()
            title = str(item.get("title") or f"子任务 {idx}").strip()
            if not brief:
                brief = title
            if not brief:
                continue

            requested_worker = str(item.get("worker") or "").strip()
            chosen_worker = (
                requested_worker if requested_worker in valid_set else default_worker
            )
            task_id = str(item.get("id") or f"t{idx}").strip()

            subtasks.append(
                SubTask(
                    task_id=task_id,
                    worker=chosen_worker,
                    title=title,
                    brief=brief,
                )
            )

    if not subtasks:
        subtasks = [
            SubTask(
                task_id="t1",
                worker=default_worker,
                title="主任务分析",
                brief=fallback_task,
            )
        ]

    return OrchestrationPlan(reasoning=reasoning, subtasks=subtasks)
