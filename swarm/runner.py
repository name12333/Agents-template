"""Swarm 去中心化交接运行引擎：原生 Tool Calling 自动注入交接工具 + 多轮状态保持 + 防踢皮球熔断。"""

from __future__ import annotations

import json
from typing import Any

from openai import OpenAI

from swarm.models import AgentTool, HandoffEvent, SwarmAgent, SwarmResult


class SwarmRunner:
    """管理去中心化专家网络的多轮对话与无缝话筒交接（对标 OpenAI Swarm / Agents SDK Handoffs）。"""

    def __init__(
        self,
        agents: list[SwarmAgent],
        entry_agent: str,
        model: str,
        *,
        client: OpenAI | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        max_turns: int = 10,
        max_handoffs: int = 5,
        verbose: bool = True,
    ) -> None:
        if not agents:
            raise ValueError("agents 列表不能为空")
        if max_turns < 1:
            raise ValueError("max_turns 必须大于等于 1")
        if max_handoffs < 0:
            raise ValueError("max_handoffs 不能为负数")

        self._agents: dict[str, SwarmAgent] = {}
        for agent in agents:
            if agent.name in self._agents:
                raise ValueError(f"存在重复的 Agent 名称：'{agent.name}'")
            self._agents[agent.name] = agent

        if entry_agent not in self._agents:
            raise ValueError(f"入口 Agent '{entry_agent}' 不在已注册列表中")

        for agent in agents:
            for target in agent.handoff_targets:
                if target not in self._agents:
                    raise ValueError(
                        f"Agent '{agent.name}' 声明了不存在的交接目标 '{target}'"
                    )

        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("未提供 client 时，必须传入 api_key")
            self.client = OpenAI(api_key=api_key, base_url=base_url)

        self.default_model = model
        self.entry_agent_name = entry_agent
        self.active_agent: SwarmAgent = self._agents[entry_agent]
        self.max_turns = max_turns
        self.max_handoffs = max_handoffs
        self.verbose = verbose
        self.history: list[dict[str, Any]] = []

    def reset(self, entry_agent: str | None = None) -> None:
        """清空多轮会话历史并回到指定入口专家。"""
        target = entry_agent or self.entry_agent_name
        if target not in self._agents:
            raise ValueError(f"未知入口 Agent：'{target}'")
        self.active_agent = self._agents[target]
        self.history.clear()

    def run_turn(self, user_input: str) -> SwarmResult:
        """处理一轮用户输入：允许期间动态执行专属工具或多次无缝交接，直至当前持麦专家直接回复。"""
        self.history.append({"role": "user", "content": user_input})
        handoffs: list[HandoffEvent] = []
        tool_calls_used: list[str] = []

        for turn in range(1, self.max_turns + 1):
            current = self.active_agent
            active_model = current.model or self.default_model
            openai_tools, tool_map, handoff_map = self._build_tools_for_agent(current)

            if self.verbose:
                print(
                    f"\n--- Turn {turn}/{self.max_turns} | 当前持麦专家："
                    f"[{current.name}] ({active_model}) ---"
                )

            messages = [
                {"role": "system", "content": current.instructions},
                *self.history,
            ]
            message = self._call_model(
                model=active_model,
                messages=messages,
                openai_tools=openai_tools,
                temperature=current.temperature,
            )
            self._display_thought(current.name, message)
            self.history.append(self._serialize_assistant_message(message))

            # 模型未调用任何工具 -> 当前持麦专家直接回复用户
            if not message.tool_calls:
                return SwarmResult(
                    final_agent=current.name,
                    response=(message.content or "").strip(),
                    handoffs=handoffs,
                    tool_calls_used=tool_calls_used,
                    turns_used=turn,
                )

            handed_off_in_batch = False
            for tool_call in message.tool_calls:
                observation, did_handoff = self._handle_tool_call(
                    current_agent=current,
                    tool_call=tool_call,
                    tool_map=tool_map,
                    handoff_map=handoff_map,
                    handoffs=handoffs,
                    tool_calls_used=tool_calls_used,
                    already_handed_off=handed_off_in_batch,
                )
                if did_handoff:
                    handed_off_in_batch = True
                if self.verbose:
                    print(f"  🔍 Observation: {observation}")
                self.history.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": observation,
                    }
                )

        return SwarmResult(
            final_agent=self.active_agent.name,
            response=f"已达到单轮最大内部流转次数（{self.max_turns} 次），请换一种方式描述你的需求。",
            handoffs=handoffs,
            tool_calls_used=tool_calls_used,
            turns_used=self.max_turns,
        )

    def _build_tools_for_agent(
        self,
        agent: SwarmAgent,
    ) -> tuple[list[dict[str, Any]], dict[str, AgentTool], dict[str, SwarmAgent]]:
        openai_tools: list[dict[str, Any]] = []
        tool_map: dict[str, AgentTool] = {}
        handoff_map: dict[str, SwarmAgent] = {}

        for tool in agent.tools:
            tool_map[tool.name] = tool
            openai_tools.append(tool.to_openai_schema())

        for target_name in agent.handoff_targets:
            target = self._agents[target_name]
            handoff_tool_name = f"transfer_to_{target_name}"
            handoff_map[handoff_tool_name] = target
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": handoff_tool_name,
                        "description": (
                            f"将当前对话控制权交接给专家 `{target.name}`。"
                            f"适用职责：{target.description}"
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "reason": {
                                    "type": "string",
                                    "description": "简短说明交接原因与用户诉求要点",
                                }
                            },
                            "required": ["reason"],
                            "additionalProperties": False,
                        },
                    },
                }
            )

        return openai_tools, tool_map, handoff_map

    def _call_model(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        openai_tools: list[dict[str, Any]],
        temperature: float,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if openai_tools:
            kwargs["tools"] = openai_tools
            kwargs["tool_choice"] = "auto"

        response = self.client.chat.completions.create(**kwargs)
        if not response.choices:
            raise RuntimeError("Swarm 模型未返回有效响应（choices 为空）")
        return response.choices[0].message

    def _display_thought(self, agent_name: str, message: Any) -> None:
        if not self.verbose:
            return
        reasoning = getattr(message, "reasoning_content", None) or getattr(
            message, "reasoning", None
        )
        if reasoning:
            print(f"  🧠 [{agent_name}] Reasoning: {reasoning}")
        if message.content and message.tool_calls:
            print(f"  💭 [{agent_name}] Thought: {message.content}")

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
        *,
        current_agent: SwarmAgent,
        tool_call: Any,
        tool_map: dict[str, AgentTool],
        handoff_map: dict[str, SwarmAgent],
        handoffs: list[HandoffEvent],
        tool_calls_used: list[str],
        already_handed_off: bool,
    ) -> tuple[str, bool]:
        tool_name = tool_call.function.name
        try:
            args = json.loads(tool_call.function.arguments or "{}")
        except json.JSONDecodeError as exc:
            return f"工具参数 JSON 解析失败：{exc}。请修正为合法 JSON 后重试。", False

        if not isinstance(args, dict):
            return "工具参数格式错误：arguments 必须是 JSON 对象。", False

        # 1. 优先识别交接工具（Handoff）
        if tool_name in handoff_map:
            if already_handed_off:
                return "本批工具调用已完成一次专家交接，跳过重复交接。", False

            if len(handoffs) >= self.max_handoffs:
                return (
                    f"已触发防踢皮球熔断（本轮交接次数已达上限 {self.max_handoffs} 次），"
                    f"请直接由当前专家 `{current_agent.name}` 回复用户说明情况。"
                ), False

            target_agent = handoff_map[tool_name]
            reason = str(args.get("reason", "")).strip() or "按职责分工转交"
            self.active_agent = target_agent
            handoffs.append(
                HandoffEvent(
                    from_agent=current_agent.name,
                    to_agent=target_agent.name,
                    reason=reason,
                )
            )
            if self.verbose:
                print(
                    f"  🤝 Handoff: [{current_agent.name}] ──► [{target_agent.name}]"
                    f"（原因：{reason}）"
                )
            return (
                f"交接成功：对话控制权已从 `{current_agent.name}` 移交给 `{target_agent.name}`"
                f"（原因：{reason}）。请立即以 `{target_agent.name}` 的身份继续处理用户请求。"
            ), True

        # 2. 执行当前专家专属业务工具（严格权限隔离）
        tool = tool_map.get(tool_name)
        if tool is None:
            return (
                f"权限不足或工具不存在：当前专家 `{current_agent.name}` 无权调用 `{tool_name}`。"
                "如果该请求属于其他专家职责，请调用对应的 transfer_to_* 工具进行交接。"
            ), False

        tool_calls_used.append(tool_name)
        if self.verbose:
            formatted = json.dumps(args, ensure_ascii=False)
            print(f"  🔧 [{current_agent.name}] Tool: {tool_name}({formatted})")
        return tool.execute(args), False
