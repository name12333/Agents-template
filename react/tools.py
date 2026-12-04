"""通用工具注册表（自动生成 OpenAI Tool Calling Schema）与安全化的默认 Coding 工具集。"""

from __future__ import annotations

import inspect
import subprocess
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Union, get_args, get_origin, get_type_hints

_SIMPLE_TYPE_MAP: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
}


def _annotation_to_schema(annotation: Any) -> dict[str, Any]:
    """将常见 Python 类型注解转换为 JSON Schema。"""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return {"type": "string"}

    if annotation in _SIMPLE_TYPE_MAP:
        return {"type": _SIMPLE_TYPE_MAP[annotation]}

    origin = get_origin(annotation)
    args = get_args(annotation)

    # 处理 Optional[T] / T | None
    if origin in (Union, types.UnionType):
        non_none = [arg for arg in args if arg is not type(None)]
        if len(non_none) == 1:
            return _annotation_to_schema(non_none[0])
        return {"type": "string"}

    if origin is list or annotation is list:
        item_schema = _annotation_to_schema(args[0]) if args else {"type": "string"}
        return {"type": "array", "items": item_schema}

    if origin is dict or annotation is dict:
        return {"type": "object"}

    return {"type": "string"}


def build_parameters_schema(func: Callable[..., Any]) -> dict[str, Any]:
    """根据函数签名与类型注解自动构建 OpenAI Function Calling 参数 Schema。"""
    signature = inspect.signature(func)
    try:
        type_hints = get_type_hints(func)
    except Exception:
        type_hints = {}

    properties: dict[str, Any] = {}
    required: list[str] = []

    for param_name, param in signature.parameters.items():
        if param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue

        annotation = type_hints.get(param_name, param.annotation)
        prop_schema = _annotation_to_schema(annotation)
        if param.default is not inspect.Parameter.empty:
            prop_schema["default"] = param.default
        else:
            required.append(param_name)

        properties[param_name] = prop_schema

    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Tool:
    """单个可被 Agent 调用的工具定义。"""

    name: str
    description: str
    func: Callable[..., Any]
    parameters: dict[str, Any]
    requires_confirmation: bool = False

    def to_openai_schema(self) -> dict[str, Any]:
        """导出 OpenAI Chat Completions 兼容的工具定义。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """工具注册与调度容器，使 ReAct 引擎与具体工具解耦。"""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(
        self,
        func: Callable[..., Any] | None = None,
        *,
        name: str | None = None,
        description: str | None = None,
        parameters: dict[str, Any] | None = None,
        requires_confirmation: bool = False,
    ) -> Callable[..., Any]:
        """注册工具函数，支持 `registry.register(fn)` 与 `@registry.register(...)` 两种用法。"""

        def decorator(target: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or target.__name__
            tool_desc = (
                description or inspect.getdoc(target) or f"调用工具 {tool_name}"
            ).strip()
            tool_params = parameters or build_parameters_schema(target)
            self._tools[tool_name] = Tool(
                name=tool_name,
                description=tool_desc,
                func=target,
                parameters=tool_params,
                requires_confirmation=requires_confirmation,
            )
            return target

        if func is not None:
            return decorator(func)
        return decorator

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def to_openai_tools(self) -> list[dict[str, Any]]:
        return [tool.to_openai_schema() for tool in self._tools.values()]

    def execute(self, name: str, arguments: dict[str, Any]) -> str:
        """安全执行已注册工具，将异常转为可读文本供模型自纠错。"""
        tool = self.get(name)
        if tool is None:
            return f"工具执行错误：未知工具 '{name}'"

        try:
            result = tool.func(**arguments)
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
    """将输入路径解析并限制在工作目录内，防止路径越界。"""
    base = base_dir.resolve()
    raw = Path(file_path)
    target = raw.resolve() if raw.is_absolute() else (base / raw).resolve()
    if not target.is_relative_to(base):
        raise ValueError(f"路径越界：'{file_path}' 不在允许的工作目录 '{base}' 内")
    return target


def create_coding_tools(
    project_directory: str,
    *,
    max_output_chars: int = 8000,
) -> ToolRegistry:
    """创建安全化的默认 Coding 三件套工具集（读文件、写文件、执行终端命令）。"""
    base_dir = Path(project_directory).resolve()
    registry = ToolRegistry()

    @registry.register
    def read_file(file_path: str) -> str:
        """读取工作目录内指定文件的内容（支持相对路径或工作目录内的绝对路径）。"""
        target = _resolve_safe_path(base_dir, file_path)
        if not target.exists():
            raise FileNotFoundError(f"文件不存在：{file_path}")
        if not target.is_file():
            raise IsADirectoryError(f"目标不是文件：{file_path}")
        content = target.read_text(encoding="utf-8")
        return _truncate(content, max_output_chars)

    @registry.register
    def write_to_file(file_path: str, content: str) -> str:
        """将内容原样写入工作目录内的指定文件（若父目录不存在会自动创建）。"""
        target = _resolve_safe_path(base_dir, file_path)
        if target.exists() and target.is_dir():
            raise IsADirectoryError(f"目标路径是目录，无法覆盖写入：{file_path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        rel_path = target.relative_to(base_dir)
        return f"写入成功：{rel_path}"

    @registry.register(requires_confirmation=True)
    def run_terminal_command(command: str, timeout: int = 30) -> str:
        """在工作目录内执行终端命令，返回退出码、标准输出与标准错误。"""
        try:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=base_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return f"命令执行超时（超过 {timeout} 秒）：{command}"

        parts = [f"退出码：{completed.returncode}"]
        if completed.stdout:
            parts.append(f"stdout:\n{completed.stdout.rstrip()}")
        if completed.stderr:
            parts.append(f"stderr:\n{completed.stderr.rstrip()}")
        if not completed.stdout and not completed.stderr:
            parts.append("（命令无输出）")

        return _truncate("\n".join(parts), max_output_chars)

    return registry
