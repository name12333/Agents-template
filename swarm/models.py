"""Swarm / Handoff 核心数据结构：AgentTool、SwarmAgent、HandoffEvent 与 SwarmResult。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

_AGENT_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class AgentTool:
    """绑定到单个专家 Agent 的专属业务工具。"""

    name: str
    description: str
    func: Callable[..., Any]
    parameters: dict[str, Any]

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def execute(self, arguments: dict[str, Any]) -> str:
        try:
            result = self.func(**arguments)
        except Exception as exc:
            return f"工具执行错误：{type(exc).__name__}: {exc}"
        if result is None:
            return "执行完成（无返回值）"
        return str(result)


@dataclass(frozen=True)
class SwarmAgent:
    """去中心化网络中的单个专家 Agent（拥有独立指令、隔离工具集与可交接目标）。"""

    name: str
    description: str
    instructions: str
    tools: list[AgentTool] = field(default_factory=list)
    handoff_targets: list[str] = field(default_factory=list)
    model: str | None = None
    temperature: float = 0.3

    def __post_init__(self) -> None:
        if not _AGENT_NAME_RE.match(self.name):
            raise ValueError(
                f"无效的 Agent 名称 '{self.name}'：必须以字母开头，仅含字母、数字和下划线"
            )


@dataclass(frozen=True)
class HandoffEvent:
    """单次专家交接事件记录。"""

    from_agent: str
    to_agent: str
    reason: str = ""


@dataclass(frozen=True)
class SwarmResult:
    """单轮用户输入处理完成后的结构化结果。"""

    final_agent: str
    response: str
    handoffs: list[HandoffEvent] = field(default_factory=list)
    tool_calls_used: list[str] = field(default_factory=list)
    turns_used: int = 1

    def __str__(self) -> str:
        return self.response
