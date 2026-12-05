"""上下文隔离的临时 Subagent 执行器与自包含安全工具集。"""

from __future__ import annotations

import ast
import json
import operator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from openai import OpenAI

from plan_and_execute.models import ExecutionRecord, StepExecutionOutcome
from plan_and_execute.prompt import build_subagent_messages

_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
}

_IGNORED_NAMES = {".git", "__pycache__", ".venv", ".pytest_cache"}


def _eval_ast_node(node: ast.AST) -> int | float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        raise ValueError("仅支持整数或浮点数常量")

    if isinstance(node, ast.BinOp):
        op_func = _BIN_OPS.get(type(node.op))
        if op_func is None:
            raise ValueError(f"不支持的二元运算符：{type(node.op).__name__}")
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("幂运算指数过大，已拒绝计算")
        return op_func(left, right)

    if isinstance(node, ast.UnaryOp):
        unary_func = _UNARY_OPS.get(type(node.op))
        if unary_func is None:
            raise ValueError(f"不支持的一元运算符：{type(node.op).__name__}")
        return unary_func(_eval_ast_node(node.operand))

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise ValueError("仅支持调用安全数学函数：abs、round、min、max")
        fn = _SAFE_FUNCS.get(node.func.id)
        if fn is None:
            raise ValueError(f"不允许调用函数：{node.func.id}")
        args = [_eval_ast_node(arg) for arg in node.args]
        return fn(*args)

    raise ValueError(f"不允许的表达式节点：{type(node).__name__}")


def safe_calculate(expression: str) -> str:
    """使用 AST 白名单安全计算算术表达式（杜绝 eval 代码注入风险）。"""
    expr = expression.strip()
    if not expr:
        raise ValueError("表达式不能为空")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"表达式语法错误：{exc.msg}") from exc
    result = _eval_ast_node(tree)
    return str(result)


@dataclass(frozen=True)
class SubagentTool:
    """Subagent 内部使用的单个工具定义。"""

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


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return f"{text[:max_chars]}\n...（输出过长，已截断后续 {omitted} 个字符）"


def _resolve_safe_path(base_dir: Path, file_path: str) -> Path:
    base = base_dir.resolve()
    raw = Path(file_path)
    target = raw.resolve() if raw.is_absolute() else (base / raw).resolve()
    if not target.is_relative_to(base):
        raise ValueError(f"路径越界：'{file_path}' 不在允许的工作目录 '{base}' 内")
    return target


def build_default_subagent_tools(
    workspace: str | None = None,
    *,
    max_output_chars: int = 4000,
) -> list[SubagentTool]:
    """构建自包含的安全 Subagent 工具集（默认含安全计算器；指定 workspace 后解锁沙箱文件读写）。"""
    tools: list[SubagentTool] = [
        SubagentTool(
            name="calculate",
            description="安全计算算术表达式，支持 + - * / // % ** () 与 abs/round/min/max。",
            func=safe_calculate,
            parameters={
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "待计算的数学表达式，例如 '(128 * 37 + 450) / 2'",
                    }
                },
                "required": ["expression"],
                "additionalProperties": False,
            },
        )
    ]

    if workspace is None:
        return tools

    base_dir = Path(workspace).resolve()

    def list_files() -> str:
        if not base_dir.exists():
            return "（工作目录尚未创建）"
        entries = sorted(
            (p for p in base_dir.iterdir() if p.name not in _IGNORED_NAMES),
            key=lambda p: (not p.is_dir(), p.name.lower()),
        )
        if not entries:
            return "（空目录）"
        return ", ".join(f"{p.name}/" if p.is_dir() else p.name for p in entries)

    def read_file(file_path: str) -> str:
        target = _resolve_safe_path(base_dir, file_path)
        if not target.exists():
            raise FileNotFoundError(f"文件不存在：{file_path}")
        if not target.is_file():
            raise IsADirectoryError(f"目标不是文件：{file_path}")
        return _truncate(target.read_text(encoding="utf-8"), max_output_chars)

    def write_to_file(file_path: str, content: str) -> str:
        target = _resolve_safe_path(base_dir, file_path)
        if target.exists() and target.is_dir():
            raise IsADirectoryError(f"目标路径是目录，无法覆盖写入：{file_path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"写入成功：{target.relative_to(base_dir)}"

    tools.extend(
        [
            SubagentTool(
                name="list_files",
                description="列出当前工作目录中的文件与子目录。",
                func=list_files,
                parameters={
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                },
            ),
            SubagentTool(
                name="read_file",
                description="读取工作目录内指定文件的文本内容。",
                func=read_file,
                parameters={
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "工作目录内的相对路径或绝对路径",
                        }
                    },
                    "required": ["file_path"],
                    "additionalProperties": False,
                },
            ),
            SubagentTool(
                name="write_to_file",
                description="将内容原样写入工作目录内的指定文件（自动创建缺失父目录）。",
                func=write_to_file,
                parameters={
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "工作目录内的相对路径或绝对路径",
                        },
                        "content": {
                            "type": "string",
                            "description": "要写入的完整文件内容",
                        },
                    },
                    "required": ["file_path", "content"],
                    "additionalProperties": False,
                },
            ),
        ]
    )
    return tools


class SubagentStepExecutor:
    """为每个计划步骤拉起独立隔离上下文的临时 Tool-Calling Subagent，执行完仅返回浓缩结论。"""

    def __init__(
        self,
        client: OpenAI,
        model: str,
        tools: list[SubagentTool] | None = None,
        *,
        max_steps: int = 6,
        temperature: float = 0.2,
        verbose: bool = True,
    ) -> None:
        if max_steps < 1:
            raise ValueError("subagent max_steps 必须大于等于 1")

        self.client = client
        self.model = model
        self._tools = {
            tool.name: tool
            for tool in (
                tools if tools is not None else build_default_subagent_tools()
            )
        }
        self.max_steps = max_steps
        self.temperature = temperature
        self.verbose = verbose

    @property
    def tool_names(self) -> list[str]:
        return list(self._tools.keys())

    def __call__(
        self,
        goal: str,
        current_step: str,
        past_steps: list[ExecutionRecord],
    ) -> StepExecutionOutcome:
        # 每次调用新建全新局部 messages，函数返回后内部工具轨迹自动丢弃，实现上下文隔离
        messages: list[dict[str, Any]] = build_subagent_messages(
            goal, current_step, past_steps
        )
        openai_tools = [tool.to_openai_schema() for tool in self._tools.values()]
        tool_calls_used: list[str] = []
        steps_used = 0

        for sub_step in range(1, self.max_steps + 1):
            steps_used = sub_step
            if self.verbose:
                print(
                    f"  🤖 [Subagent {sub_step}/{self.max_steps}] "
                    f"正在执行步骤（{self.model}）..."
                )

            message = self._call_model(messages, openai_tools)
            self._display_thought(message)
            messages.append(self._serialize_assistant_message(message))

            if not message.tool_calls:
                return StepExecutionOutcome(
                    output=(message.content or "").strip(),
                    executor_type="subagent",
                    sub_steps=steps_used,
                    tool_calls_used=tool_calls_used,
                )

            for tool_call in message.tool_calls:
                tool_name = tool_call.function.name
                tool_calls_used.append(tool_name)
                observation = self._execute_tool_call(tool_call)
                if self.verbose:
                    print(f"    🔍 Observation: {observation}")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": observation,
                    }
                )

        # 触达内部步数上限时，做一次不带工具的收敛总结，把已知结果交给主循环
        if self.verbose:
            print(
                f"  ⚠️ [Subagent] 达到内部最大步数（{self.max_steps} 步），正在收敛总结..."
            )
        messages.append(
            {
                "role": "user",
                "content": (
                    "你已达到本步骤内部工具调用步数上限。请不要再调用工具，"
                    "直接用简洁文字总结目前已完成的结果和遗留问题。"
                ),
            }
        )
        final_message = self._call_model(messages, openai_tools=[])
        return StepExecutionOutcome(
            output=(final_message.content or "").strip()
            or f"Subagent 达到最大步数（{self.max_steps} 步）但未生成总结。",
            executor_type="subagent",
            sub_steps=steps_used,
            tool_calls_used=tool_calls_used,
        )

    def _call_model(
        self,
        messages: list[dict[str, Any]],
        openai_tools: list[dict[str, Any]],
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if openai_tools:
            kwargs["tools"] = openai_tools
            kwargs["tool_choice"] = "auto"

        response = self.client.chat.completions.create(**kwargs)
        if not response.choices:
            raise RuntimeError("Subagent 未返回有效响应（choices 为空）")
        return response.choices[0].message

    def _display_thought(self, message: Any) -> None:
        if not self.verbose:
            return
        reasoning = getattr(message, "reasoning_content", None) or getattr(
            message, "reasoning", None
        )
        if reasoning:
            print(f"    🧠 Subagent Reasoning: {reasoning}")
        if message.content and message.tool_calls:
            print(f"    💭 Subagent Thought: {message.content}")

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

    def _execute_tool_call(self, tool_call: Any) -> str:
        tool_name = tool_call.function.name
        raw_args = tool_call.function.arguments or "{}"

        try:
            parsed_args = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            return f"工具参数 JSON 解析失败：{exc}。请修正为合法 JSON 对象后重试。"

        if not isinstance(parsed_args, dict):
            return "工具参数格式错误：arguments 必须是 JSON 对象。"

        if self.verbose:
            formatted = json.dumps(parsed_args, ensure_ascii=False)
            print(f"    🔧 Subagent Tool: {tool_name}({formatted})")

        tool = self._tools.get(tool_name)
        if tool is None:
            return f"工具执行错误：未知工具 '{tool_name}'"

        return tool.execute(parsed_args)
