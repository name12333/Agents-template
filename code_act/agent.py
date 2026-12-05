"""CodeAct 核心引擎：通过唯一原生工具 `execute_python` 驱动有状态沙箱循环。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from openai import OpenAI

from code_act.prompt import render_codeact_system_prompt
from code_act.sandbox import (
    ConfirmCodeCallback,
    ExecutionOutput,
    StatefulPythonSandbox,
)

_EXECUTE_PYTHON_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "execute_python",
        "description": (
            "在有状态的受限 Python 沙箱中执行一段 Python 代码。"
            "上一轮创建的变量会在命名空间中持久保留，可直接调用环境预置的业务函数。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "要执行的纯 Python 代码（不要包含 Markdown ``` 围栏）",
                }
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class CodeActResult:
    """CodeActAgent.run 的结构化返回值。"""

    final_answer: str
    steps_used: int
    executions: list[ExecutionOutput] = field(default_factory=list)
    variables: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return self.final_answer


class CodeActAgent:
    """以有状态受限 Python REPL 为唯一行动空间的 CodeAct Agent 引擎。"""

    def __init__(
        self,
        model: str,
        *,
        tools: dict[str, Callable[..., Any]] | None = None,
        sandbox: StatefulPythonSandbox | None = None,
        client: OpenAI | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        max_steps: int = 8,
        timeout: int = 5,
        temperature: float = 0.2,
        confirm_callback: ConfirmCodeCallback | None = None,
        require_confirmation: bool = False,
        verbose: bool = True,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps 必须大于等于 1")

        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("未提供 client 时，必须传入 api_key")
            self.client = OpenAI(api_key=api_key, base_url=base_url)

        self.model = model
        self.max_steps = max_steps
        self.temperature = temperature
        self.verbose = verbose

        self.sandbox = sandbox or StatefulPythonSandbox(
            injected_tools=tools,
            timeout=timeout,
            confirm_callback=confirm_callback,
            require_confirmation=require_confirmation,
        )
        self.system_prompt = render_codeact_system_prompt(
            self.sandbox.injected_tools,
            self.sandbox.allowed_modules,
        )
        self.last_messages: list[dict[str, Any]] = []

    def run(self, user_input: str) -> CodeActResult:
        """执行 CodeAct 循环：思考 -> 生成 Python 代码执行 -> 观察结果 -> 收尾。"""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_input},
        ]
        self.last_messages = messages
        executions: list[ExecutionOutput] = []

        for step in range(1, self.max_steps + 1):
            if self.verbose:
                print(f"\n--- Step {step}/{self.max_steps}：请求 CodeAct 模型 ({self.model}) ---")

            message = self._call_model(messages)
            self._display_thought(message)
            messages.append(self._serialize_assistant_message(message))

            if not message.tool_calls:
                return CodeActResult(
                    final_answer=(message.content or "").strip(),
                    steps_used=step,
                    executions=executions,
                    variables=self.sandbox.user_variables,
                )

            for tool_call in message.tool_calls:
                observation = self._handle_tool_call(tool_call, executions)
                if self.verbose:
                    print(f"🔍 Observation:\n{observation}")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": observation,
                    }
                )

        return CodeActResult(
            final_answer=f"已达到最大推理步数限制（{self.max_steps} 步），任务未完成。",
            steps_used=self.max_steps,
            executions=executions,
            variables=self.sandbox.user_variables,
        )

    def _call_model(self, messages: list[dict[str, Any]]) -> Any:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            tools=[_EXECUTE_PYTHON_SCHEMA],
            tool_choice="auto",
            temperature=self.temperature,
        )
        if not response.choices:
            raise RuntimeError("CodeAct 模型未返回有效响应（choices 为空）")
        return response.choices[0].message

    def _display_thought(self, message: Any) -> None:
        if not self.verbose:
            return
        reasoning = getattr(message, "reasoning_content", None) or getattr(
            message, "reasoning", None
        )
        if reasoning:
            print(f"🧠 Reasoning:\n{reasoning}")
        if message.content and message.tool_calls:
            print(f"💭 Thought:\n{message.content}")

    @staticmethod
    def _serialize_assistant_message(message: Any) -> dict[str, Any]:
        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": message.content or "",
        }
        if message.tool_calls:
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments or "{}",
                    },
                }
                for tc in message.tool_calls
            ]
        return assistant_msg

    def _handle_tool_call(
        self,
        tool_call: Any,
        executions: list[ExecutionOutput],
    ) -> str:
        tool_name = tool_call.function.name
        if tool_name != "execute_python":
            return (
                f"工具调用错误：本环境仅提供唯一工具 `execute_python(code)`，"
                f"请将 `{tool_name}` 写入 Python 代码中直接调用。"
            )

        try:
            args = json.loads(tool_call.function.arguments or "{}")
        except json.JSONDecodeError as exc:
            return f"工具参数 JSON 解析失败：{exc}。请修正后重试。"

        if not isinstance(args, dict) or not isinstance(args.get("code"), str):
            return "工具参数错误：需要包含字符串字段 `code`。"

        code = args["code"]
        if self.verbose:
            print(f"🐍 Code Action:\n```python\n{code.rstrip()}\n```")

        output = self.sandbox.execute(code)
        executions.append(output)
        return output.format_observation()
