"""可插拔单步执行器协议与默认轻量纯 LLM 执行器。"""

from __future__ import annotations

from typing import Callable

from openai import OpenAI

from plan_and_execute.models import ExecutionRecord, StepExecutionOutcome
from plan_and_execute.prompt import build_executor_messages

StepExecutor = Callable[[str, str, list[ExecutionRecord]], str | StepExecutionOutcome]


class LLMStepExecutor:
    """默认单次 LLM 推理执行器（无工具调用、无 Subagent 开销，适合纯推理与文本拆解）。"""

    def __init__(
        self,
        client: OpenAI,
        model: str,
        *,
        temperature: float = 0.3,
        verbose: bool = True,
    ) -> None:
        self.client = client
        self.model = model
        self.temperature = temperature
        self.verbose = verbose

    def __call__(
        self,
        goal: str,
        current_step: str,
        past_steps: list[ExecutionRecord],
    ) -> StepExecutionOutcome:
        messages = build_executor_messages(goal, current_step, past_steps)
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
        )
        if not response.choices:
            raise RuntimeError("Executor 未返回有效响应（choices 为空）")

        message = response.choices[0].message
        if self.verbose:
            reasoning = getattr(message, "reasoning_content", None) or getattr(
                message, "reasoning", None
            )
            if reasoning:
                print(f"🧠 Executor Reasoning:\n{reasoning}")

        return StepExecutionOutcome(
            output=(message.content or "").strip(),
            executor_type="llm",
            sub_steps=1,
            tool_calls_used=[],
        )
