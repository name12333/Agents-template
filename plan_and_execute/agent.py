"""Plan-and-Execute 核心引擎：支持静态 Plan-and-Solve、动态 Replanner 与可插拔 Subagent 执行器。"""

from __future__ import annotations

from openai import OpenAI

from plan_and_execute.executors import LLMStepExecutor, StepExecutor
from plan_and_execute.models import (
    ExecutionRecord,
    PlanResult,
    StepExecutionOutcome,
    parse_plan_steps,
    parse_replan_decision,
)
from plan_and_execute.prompt import (
    build_planner_messages,
    build_replanner_messages,
    build_synthesizer_messages,
)


class PlanAndExecuteAgent:
    """战略规划与战术执行解耦的 Plan-and-Execute 最小引擎。"""

    def __init__(
        self,
        model: str,
        *,
        planner_model: str | None = None,
        executor: StepExecutor | None = None,
        client: OpenAI | None = None,
        planner_client: OpenAI | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        enable_replan: bool = True,
        max_plan_steps: int = 8,
        max_executions: int = 10,
        planner_temperature: float = 0.1,
        executor_temperature: float = 0.3,
        verbose: bool = True,
    ) -> None:
        if max_plan_steps < 1:
            raise ValueError("max_plan_steps 必须大于等于 1")
        if max_executions < 1:
            raise ValueError("max_executions 必须大于等于 1")

        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("未提供 client 时，必须传入 api_key")
            self.client = OpenAI(api_key=api_key, base_url=base_url)

        self.planner_client = planner_client or self.client
        self.model = model
        self.planner_model = planner_model or model
        self.enable_replan = enable_replan
        self.max_plan_steps = max_plan_steps
        self.max_executions = max_executions
        self.planner_temperature = planner_temperature
        self.executor_temperature = executor_temperature
        self.verbose = verbose

        self.executor: StepExecutor = executor or LLMStepExecutor(
            client=self.client,
            model=self.model,
            temperature=self.executor_temperature,
            verbose=self.verbose,
        )

    def run(self, goal: str) -> PlanResult:
        """执行「初始规划 -> 逐步执行（可选隔离 Subagent）-> 可选动态重规划 -> 汇总」闭环。"""
        available_tools = getattr(self.executor, "tool_names", None)

        if self.verbose:
            print(f"\n=== 阶段 1：Planner ({self.planner_model}) 正在制定初始计划 ===")

        raw_plan = self._call_planner(
            build_planner_messages(
                goal,
                self.max_plan_steps,
                available_tools=available_tools if isinstance(available_tools, list) else None,
            ),
            role_label="Planner",
        )
        initial_plan = parse_plan_steps(raw_plan, max_steps=self.max_plan_steps)
        if not initial_plan:
            initial_plan = [goal]

        if self.verbose:
            print("📋 初始计划：")
            for idx, step in enumerate(initial_plan, 1):
                print(f"  {idx}. {step}")

        remaining_steps = list(initial_plan)
        past_steps: list[ExecutionRecord] = []
        plan_history: list[list[str]] = [list(initial_plan)]

        while remaining_steps and len(past_steps) < self.max_executions:
            step_index = len(past_steps) + 1
            current_step = remaining_steps.pop(0)

            if self.verbose:
                print(
                    f"\n=== 执行第 {step_index}/{self.max_executions} 步："
                    f"{current_step} ==="
                )

            outcome = self._normalize_outcome(
                self.executor(goal, current_step, past_steps)
            )
            record = ExecutionRecord(
                step_index=step_index,
                step=current_step,
                output=outcome.output,
                executor_type=outcome.executor_type,
                sub_steps=outcome.sub_steps,
                tool_calls_used=list(outcome.tool_calls_used),
            )
            past_steps.append(record)

            if self.verbose:
                meta = f"执行器: {record.executor_type}"
                if record.executor_type == "subagent":
                    tools_desc = ", ".join(record.tool_calls_used) or "无"
                    meta += f" | 内部轮数: {record.sub_steps} | 调用工具: {tools_desc}"
                print(f"📌 本步摘要（{meta}）：\n{record.output}")

            if not self.enable_replan:
                continue

            if self.verbose:
                print(f"\n🔄 Replanner ({self.planner_model}) 正在复盘并检查剩余计划...")

            raw_replan = self._call_planner(
                build_replanner_messages(
                    goal,
                    past_steps,
                    remaining_steps,
                    self.max_plan_steps,
                ),
                role_label="Replanner",
            )
            decision = parse_replan_decision(
                raw_replan,
                fallback_remaining=remaining_steps,
                max_steps=self.max_plan_steps,
            )

            if self.verbose:
                print(f"🧭 Replan 决策：{decision.action}（{decision.reason}）")

            if decision.action == "finish":
                if decision.final_answer:
                    return PlanResult(
                        goal=goal,
                        initial_plan=initial_plan,
                        final_answer=decision.final_answer,
                        completed=True,
                        steps_executed=len(past_steps),
                        past_steps=past_steps,
                        plan_history=plan_history,
                    )
                remaining_steps = []
                break

            if decision.remaining_steps != remaining_steps:
                plan_history.append(list(decision.remaining_steps))
                if self.verbose:
                    if decision.remaining_steps:
                        print("📋 更新后的剩余计划：")
                        for idx, step in enumerate(decision.remaining_steps, 1):
                            print(f"  {idx}. {step}")
                    else:
                        print("📋 剩余计划已清空，进入最终汇总。")

            remaining_steps = list(decision.remaining_steps)

        completed = len(remaining_steps) == 0

        if self.verbose:
            print(f"\n=== 阶段 3：Synthesizer ({self.planner_model}) 正在汇总最终答复 ===")

        final_answer = self._call_planner(
            build_synthesizer_messages(goal, past_steps, completed=completed),
            role_label="Synthesizer",
        )

        return PlanResult(
            goal=goal,
            initial_plan=initial_plan,
            final_answer=final_answer,
            completed=completed,
            steps_executed=len(past_steps),
            past_steps=past_steps,
            plan_history=plan_history,
        )

    @staticmethod
    def _normalize_outcome(
        raw_outcome: str | StepExecutionOutcome,
    ) -> StepExecutionOutcome:
        if isinstance(raw_outcome, StepExecutionOutcome):
            return raw_outcome
        return StepExecutionOutcome(output=str(raw_outcome).strip())

    def _call_planner(
        self,
        messages: list[dict[str, str]],
        *,
        role_label: str,
    ) -> str:
        response = self.planner_client.chat.completions.create(
            model=self.planner_model,
            messages=messages,
            temperature=self.planner_temperature,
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
