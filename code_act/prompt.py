"""CodeAct 系统提示词渲染：自动反射注入沙箱的 Python 函数签名与允许模块列表。"""

from __future__ import annotations

import inspect
from typing import Any, Callable

CODEACT_SYSTEM_PROMPT = """你是一个遵循 CodeAct（以可执行 Python 代码作为统一行动）范式的智能助手。

工作原则：
1. 用代码组合完成复杂逻辑：当任务需要批量查询、循环统计、筛选排序或精确计算时，请调用 `execute_python` 工具编写简洁的 Python 代码，**不要心算或逐条手动处理**。
2. 善用有状态 REPL：你在上一轮代码里创建的变量会持久保存在命名空间中，下一轮可以直接继续引用，无需重复加载。
3. 精简输出：只用 `print()` 打印你关心的聚合结果或关键摘要，避免打印海量原始数据撑爆上下文。
4. 遇到报错自我修正：如果代码抛出异常或触发安全限制，阅读报错信息修改代码后重试。
5. 及时收尾：拿到所需结果后，停止调用 `execute_python`，直接用清晰自然的中文给出最终回答。

Python 沙箱中已预置的可直接调用函数（无需 import）：
{tool_docs}

允许导入的标准库模块：
{allowed_modules}
"""


def format_injected_tools(tools: dict[str, Callable[..., Any]]) -> str:
    if not tools:
        return "（无额外预置函数，可直接使用 Python 标准语法与允许模块）"

    lines: list[str] = []
    for name, func in tools.items():
        try:
            sig = str(inspect.signature(func))
        except (TypeError, ValueError):
            sig = "(...)"
        doc = (inspect.getdoc(func) or "无说明").splitlines()[0]
        lines.append(f"- `{name}{sig}`: {doc}")
    return "\n".join(lines)


def render_codeact_system_prompt(
    tools: dict[str, Callable[..., Any]],
    allowed_modules: frozenset[str],
) -> str:
    return CODEACT_SYSTEM_PROMPT.format(
        tool_docs=format_injected_tools(tools),
        allowed_modules=", ".join(sorted(allowed_modules)),
    )
