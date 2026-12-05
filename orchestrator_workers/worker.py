"""专职 Worker 封装与内置技术方案评审专家团预设。"""

from __future__ import annotations

import time

from openai import OpenAI

from orchestrator_workers.models import SubTask, WorkerResult, WorkerSpec
from orchestrator_workers.prompt import build_worker_messages


def _format_worker_error(exc: Exception, max_detail_chars: int = 500) -> str:
    """提取详细错误信息（兼容 OpenAI SDK 与 LM Studio 等本地服务的原始 HTTP 错误正文）。"""
    base = f"{type(exc).__name__}: {exc}"
    detail = ""

    body = getattr(exc, "body", None)
    if body:
        detail = str(body).strip()
    else:
        response = getattr(exc, "response", None)
        response_text = getattr(response, "text", None)
        if isinstance(response_text, str) and response_text.strip():
            detail = response_text.strip()

    if detail and detail not in base:
        if len(detail) > max_detail_chars:
            detail = f"{detail[:max_detail_chars]}..."
        return f"{base} | 响应详情: {detail}"
    return base


class SpecialistWorker:
    """运行在完全独立上下文中的单个专职 Worker，带耗时统计与单路异常容错。"""

    def __init__(
        self,
        spec: WorkerSpec,
        client: OpenAI,
        default_model: str,
    ) -> None:
        self.spec = spec
        self.client = client
        self.model = spec.model or default_model

    def execute(self, main_task: str, subtask: SubTask) -> WorkerResult:
        start = time.perf_counter()
        messages = build_worker_messages(self.spec, main_task, subtask)
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=self.spec.temperature,
            )
            if not response.choices:
                raise RuntimeError("模型未返回有效响应（choices 为空）")
            content = (response.choices[0].message.content or "").strip()
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return WorkerResult(
                task_id=subtask.task_id,
                worker=self.spec.name,
                role=self.spec.role,
                title=subtask.title,
                output=content,
                success=True,
                duration_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return WorkerResult(
                task_id=subtask.task_id,
                worker=self.spec.name,
                role=self.spec.role,
                title=subtask.title,
                output="",
                success=False,
                error=_format_worker_error(exc),
                duration_ms=elapsed_ms,
            )


def create_default_review_team() -> list[WorkerSpec]:
    """内置 4 人技术方案评审专家团（适合系统设计、立项评审、技术选型任务）。"""
    return [
        WorkerSpec(
            name="architect",
            role="系统架构专家",
            description="负责整体模块划分、核心数据流、接口与存储选型、可扩展性设计。",
            system_prompt=(
                "你是一位经验丰富的系统架构专家。请聚焦系统边界、核心组件、数据模型、"
                "关键接口与高可用扩展策略，给出清晰简洁的架构设计方案。"
            ),
            temperature=0.3,
        ),
        WorkerSpec(
            name="security",
            role="安全审计专家",
            description="负责鉴权、数据安全、防刷防滥用、注入与越界风险排查及加固措施。",
            system_prompt=(
                "你是一位严谨的安全审计专家。请从威胁建模、身份认证、权限最小化、防滥用限流"
                "与常见漏洞角度识别核心安全风险，并给出具体可落地的防御措施。"
            ),
            temperature=0.2,
        ),
        WorkerSpec(
            name="performance_cost",
            role="性能与成本评估专家",
            description="负责 QPS/容量估算、瓶颈分析、缓存与并发优化，以及云资源/API 成本控制。",
            system_prompt=(
                "你是一位精于量化分析的性能与成本评估专家。请基于业务量级估算吞吐与存储需求，"
                "指出潜在性能瓶颈，并给出务实的缓存、并发和成本控制建议。"
            ),
            temperature=0.2,
        ),
        WorkerSpec(
            name="implementation",
            role="工程落地专家",
            description="负责分阶段研发排期、MVP 切分、测试验收标准与灰度上线/监控策略。",
            system_prompt=(
                "你是一位注重交付效率的工程落地专家。请制定可落地的 MVP 分期实施路线、"
                "关键测试验收指标、可观测性监控点与上线回滚预案。"
            ),
            temperature=0.3,
        ),
    ]
