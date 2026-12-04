"""基于 OpenAI 兼容原生 Tool Calling 的 ReAct Agent 最小核心引擎。"""

from __future__ import annotations

import json
from typing import Any, Callable

from openai import OpenAI

from react.tools import ToolRegistry

ConfirmCallback = Callable[[str, dict[str, Any]], bool]


def _default_confirm(tool_name: str, arguments: dict[str, Any]) -> bool:
    """默认终端交互确认回调（输入 y/yes 才允许执行）。"""
    formatted_args = json.dumps(arguments, ensure_ascii=False)
    answer = input(f"\n⚠️ 工具 `{tool_name}` 需要确认，参数：{formatted_args}\n是否允许执行？(y/N): ")
    return answer.strip().lower() in {"y", "yes"}


class ReActAgent:
    """通用 ReAct Agent 引擎（完全与具体工具解耦）。"""

    def __init__(
        self,
        tools: ToolRegistry,
        model: str,
        system_prompt: str,
        *,
        client: OpenAI | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        max_steps: int = 20,
        confirm_callback: ConfirmCallback | None = None,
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

        self.tools = tools
        self.model = model
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.confirm_callback = confirm_callback or _default_confirm
        self.verbose = verbose
        self.last_messages: list[dict[str, Any]] = []

    def run(self, user_input: str) -> str:
        """执行 ReAct 循环：思考 -> 调用工具 -> 观察结果 -> 直到输出最终答案或触发步数熔断。"""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_input},
        ]
        self.last_messages = messages
        openai_tools = self.tools.to_openai_tools()

        for step in range(1, self.max_steps + 1):
            if self.verbose:
                print(f"\n--- Step {step}/{self.max_steps}：正在请求模型 ({self.model}) ---")

            message = self._call_model(messages, openai_tools)
            self._display_thought(message)
            messages.append(self._serialize_assistant_message(message))

            # 模型未发起任何工具调用 -> 任务完成，直接返回最终答案
            if not message.tool_calls:
                return (message.content or "").strip()

            # 依次执行本轮模型请求的所有工具调用（天然支持并行多工具调用）
            for tool_call in message.tool_calls:
                observation = self._handle_tool_call(tool_call)
                if self.verbose:
                    print(f"🔍 Observation:\n{observation}")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": observation,
                    }
                )

        return f"已达到最大推理步数限制（{self.max_steps} 步），任务未完成。"

    def _call_model(
        self,
        messages: list[dict[str, Any]],
        openai_tools: list[dict[str, Any]],
    ) -> Any:
        request_kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if openai_tools:
            request_kwargs["tools"] = openai_tools
            request_kwargs["tool_choice"] = "auto"

        response = self.client.chat.completions.create(**request_kwargs)
        if not response.choices:
            raise RuntimeError("模型未返回有效响应（choices 为空）")
        return response.choices[0].message

    def _display_thought(self, message: Any) -> None:
        if not self.verbose:
            return

        # 兼容部分推理模型返回的 reasoning_content / reasoning 字段
        reasoning = getattr(message, "reasoning_content", None) or getattr(
            message, "reasoning", None
        )
        if reasoning:
            print(f"🧠 Reasoning:\n{reasoning}")

        if message.content and message.tool_calls:
            print(f"💭 Thought:\n{message.content}")

    @staticmethod
    def _serialize_assistant_message(message: Any) -> dict[str, Any]:
        """构造干净的 assistant 消息字典，避免不同 OpenAI 兼容平台因多余字段报错。"""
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

    def _handle_tool_call(self, tool_call: Any) -> str:
        tool_name = tool_call.function.name
        raw_args = tool_call.function.arguments or "{}"

        try:
            parsed_args = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            return f"工具参数 JSON 解析失败：{exc}。请修正为合法的 JSON 对象后重试。"

        if not isinstance(parsed_args, dict):
            return "工具参数格式错误：arguments 必须是 JSON 对象。"

        if self.verbose:
            formatted_args = json.dumps(parsed_args, ensure_ascii=False)
            print(f"🔧 Action: {tool_name}({formatted_args})")

        tool = self.tools.get(tool_name)
        if tool is None:
            return f"工具执行错误：未知工具 '{tool_name}'"

        if tool.requires_confirmation and not self.confirm_callback(
            tool_name, parsed_args
        ):
            return "用户拒绝执行该操作"

        return self.tools.execute(tool_name, parsed_args)
