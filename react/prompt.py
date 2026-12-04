"""ReAct 系统提示词模板与环境上下文渲染。"""

from __future__ import annotations

import platform
from pathlib import Path

REACT_SYSTEM_PROMPT = """你是一个遵循 ReAct（思考-行动-观察）范式的智能助手，能够通过调用可用工具逐步完成用户的任务。

工作原则：
1. 先思考再行动：在调用工具前，先简明梳理你的判断和下一步计划，再发起工具调用。
2. 基于真实观察推进：严格依据工具返回的真实结果进行后续决策；如果工具报错，请分析错误原因并自我修正，严禁凭空编造结果。
3. 路径规范：文件操作默认基于当前工作目录，可使用相对路径或工作目录内的绝对路径，禁止访问工作目录之外的路径。
4. 及时收尾：当你已经完成目标或收集到足够信息时，停止调用工具，直接给出清晰、简洁的最终回答。

当前环境信息：
- 操作系统：{operating_system}
- 工作目录：{project_directory}
- 当前目录文件列表：{file_list}
"""

GENERIC_SYSTEM_PROMPT = """你是一个遵循 ReAct（思考-行动-观察）范式的智能助手，能够通过调用可用工具逐步完成用户的任务。

工作原则：
1. 先思考再行动：在调用工具前，先简明梳理你的判断和下一步计划，再发起工具调用。
2. 基于真实观察推进：严格依据工具返回的真实结果进行后续决策；如果工具报错，请分析错误原因并自我修正，严禁凭空编造结果。
3. 及时收尾：当你已经完成目标或收集到足够信息时，停止调用工具，直接给出清晰、简洁的最终回答。

当前环境信息：
- 操作系统：{operating_system}
"""

_IGNORED_NAMES = {".git", "__pycache__", ".venv", ".pytest_cache"}


def get_operating_system_name() -> str:
    os_map = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}
    return os_map.get(platform.system(), platform.system() or "Unknown")


def list_workspace_files(project_directory: str, max_entries: int = 100) -> str:
    """列出工作目录顶层条目（忽略常见噪声目录）。"""
    base_dir = Path(project_directory).resolve()
    if not base_dir.exists():
        return "（目录尚未创建）"

    entries = sorted(
        (p for p in base_dir.iterdir() if p.name not in _IGNORED_NAMES),
        key=lambda p: (not p.is_dir(), p.name.lower()),
    )
    if not entries:
        return "（空目录）"

    formatted = [f"{p.name}/" if p.is_dir() else p.name for p in entries[:max_entries]]
    if len(entries) > max_entries:
        formatted.append(f"...（其余 {len(entries) - max_entries} 项已省略）")
    return ", ".join(formatted)


def render_system_prompt(
    project_directory: str | None = None,
    template: str | None = None,
) -> str:
    """渲染系统提示词，可选注入工作目录与文件列表上下文。"""
    os_name = get_operating_system_name()
    if project_directory is None:
        chosen_template = template or GENERIC_SYSTEM_PROMPT
        return chosen_template.format(operating_system=os_name)

    resolved_dir = str(Path(project_directory).resolve())
    chosen_template = template or REACT_SYSTEM_PROMPT
    return chosen_template.format(
        operating_system=os_name,
        project_directory=resolved_dir,
        file_list=list_workspace_files(resolved_dir),
    )
