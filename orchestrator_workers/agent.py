"""Orchestrator-Workers 核心编排引擎：动态拆单 -> 线程池并发执行 -> 验收汇总。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from openai import OpenAI

from orchestrator_workers.models import (
    OrchestratorResult,
    SubTask,
    WorkerResult,
    WorkerSpec,
    parse_orchestration_plan,
)
from orchestrator_workers.prompt import (
    build_orchestrator_messages,
    build_synthesizer_messages,
)
from orchestrator_workers.worker import SpecialistWorker


class OrchestratorWorkersAgent:
    """中心化主管-工人多 Agent 编排引擎（支持真实并发、单路容错与异构主管模型）。"""

    def __init__(
        self,
        model: str,
        workers: list[WorkerSpec],
        *,
        orchestrator_model: str | None = None,
        client: OpenAI | None = None,
        orchestrator_client: OpenAI | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        max_subtasks: int = 5,
        max_concurrency: int = 4,
        orchestrator_temperature: float = 0.2,
        verbose: bool = True,
    ) -> None:
        if not workers:
            raise ValueError("workers 列表不能为空，至少需要注册 1 个专职 Worker")
        if max_subtasks < 1:
            raise ValueError("max_subtasks 必须大于等于 1")
        if max_concurrency < 1:
            raise ValueError("max_concurrency 必须大于等于 1")

        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("未提供 client 时，必须传入 api_key")
            self.client = OpenAI(api_key=api_key, base_url=base_url)

        self.orchestrator_client = orchestrator_client or self.client
        self.model = model
        self.orchestrator_model = orchestrator_model or model
        self.max_subtasks = max_subtasks
        self.max_concurrency = max_concurrency
        self.orchestrator_temperature = orchestrator_temperature
        self.verbose = verbose

        self.worker_specs = list(workers)
        self._workers: dict[str, SpecialistWorker] = {
            spec.name: SpecialistWorker(spec=spec, client=self.client, default_model=self.model)
            for spec in self.worker_specs
        }

    def run(self, task: str) -> OrchestratorResult:
        """执行「主管动态拆单 -> 并发派发专职 Workers -> 主管验收汇总」三段闭环。"""
        # 阶段 1：主管动态拆解子任务并分配专职专家
        if self.verbose:
            print(
                f"\n=== 阶段 1：Orchestrator ({self.orchestrator_model}) 正在分析任务并动态派单 ==="
            )

        raw_plan = self._call_orchestrator(
            build_orchestrator_messages(task, self.worker_specs, self.max_subtasks),
            role_label="Orchestrator",
        )
        plan = parse_orchestration_plan(
            raw_plan,
            valid_workers=list(self._workers.keys()),
            max_subtasks=self.max_subtasks,
            fallback_task=task,
        )

        if self.verbose:
            if plan.reasoning:
                print(f"🧭 分工思路：{plan.reasoning}")
            print(f"📋 共拆解 {len(plan.subtasks)} 个并行子任务：")
            for st in plan.subtasks:
                role = self._workers[st.worker].spec.role
                print(f"  - [{st.task_id}] {st.title} → {role} (`{st.worker}`)")

        # 阶段 2：并发派发给各专职 Worker（单路异常独立隔离，保持原任务顺序汇总）
        if self.verbose:
            print(
                f"\n=== 阶段 2：并发执行 {len(plan.subtasks)} 个专职 Worker"
                f"（最大并发数 {min(self.max_concurrency, len(plan.subtasks))}）==="
            )

        worker_results = self._dispatch_concurrently(task, plan.subtasks)

        if self.verbose:
            for res in worker_results:
                badge = "✅ 成功" if res.success else "❌ 失败"
                detail = (
                    f"{len(res.output)} 字"
                    if res.success
                    else f"错误：{res.error}"
                )
                print(
                    f"  • [{res.task_id}] {res.role} (`{res.worker}`) {badge}"
                    f" | {res.duration_ms}ms | {detail}"
                )

        # 阶段 3：主管验收并整合为统一口径的最终交付物
        if self.verbose:
            print(
                f"\n=== 阶段 3：Synthesizer ({self.orchestrator_model}) 正在汇总验收 ==="
            )

        final_answer = self._call_orchestrator(
            build_synthesizer_messages(task, plan.reasoning, worker_results),
            role_label="Synthesizer",
        )

        return OrchestratorResult(
            task=task,
            reasoning=plan.reasoning,
            subtasks=plan.subtasks,
            worker_results=worker_results,
            final_answer=final_answer,
        )

    def _dispatch_concurrently(
        self,
        main_task: str,
        subtasks: list[SubTask],
    ) -> list[WorkerResult]:
        if len(subtasks) == 1:
            st = subtasks[0]
            return [self._workers[st.worker].execute(main_task, st)]

        pool_size = min(self.max_concurrency, len(subtasks))
        with ThreadPoolExecutor(max_workers=pool_size) as pool:
            futures = [
                pool.submit(self._workers[st.worker].execute, main_task, st)
                for st in subtasks
            ]
            return [future.result() for future in futures]

    def _call_orchestrator(
        self,
        messages: list[dict[str, str]],
        *,
        role_label: str,
    ) -> str:
        response = self.orchestrator_client.chat.completions.create(
            model=self.orchestrator_model,
            messages=messages,
            temperature=self.orchestrator_temperature,
        )
        if not response.choices:
            raise RuntimeError(f"{role_label} 未返回有效响应（choices 为空）")

        message = response.choices[0].message
        if self.verbose:
            reasoning = getattr(message, "reasoning_content", None) or getattr(
                message, "reasoning", None
            )
            if reasoning:
                print(f"🧠 {role_label} Reasoning:\n{reasoning}")

        return (message.content or "").strip()
