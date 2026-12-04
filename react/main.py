"""ReAct Coding Agent 命令行入口。"""

from __future__ import annotations

import os
from pathlib import Path

import click
from dotenv import load_dotenv

from react.agent import ReActAgent
from react.prompt import render_system_prompt
from react.tools import create_coding_tools

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openrouter/auto"


def load_llm_config(model_override: str | None = None) -> tuple[str, str, str]:
    """从 .env 或环境变量加载 LLM 连接配置。"""
    load_dotenv()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        raise click.ClickException(
            "未找到 LLM_API_KEY 环境变量。请先复制 .env.example 为 .env 并填入你的 API Key。"
        )
    base_url = os.getenv("LLM_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    model = (
        model_override
        or os.getenv("LLM_MODEL", DEFAULT_MODEL).strip()
        or DEFAULT_MODEL
    )
    return api_key, base_url, model


@click.command()
@click.argument(
    "workspace",
    default="./workspace",
    type=click.Path(file_okay=False, dir_okay=True),
)
@click.option("-t", "--task", default=None, help="直接指定任务内容（省略则进入交互输入）。")
@click.option("-m", "--model", default=None, help="覆盖 .env 中的 LLM_MODEL 配置。")
@click.option(
    "--max-steps",
    default=20,
    show_default=True,
    type=click.IntRange(min=1),
    help="最大 ReAct 推理步数，防止死循环。",
)
def main(
    workspace: str,
    task: str | None,
    model: str | None,
    max_steps: int,
) -> None:
    """运行基于原生 Tool Calling 的最小 ReAct Coding Agent。"""
    workspace_path = Path(workspace).resolve()
    workspace_path.mkdir(parents=True, exist_ok=True)

    api_key, base_url, resolved_model = load_llm_config(model_override=model)
    tools = create_coding_tools(str(workspace_path))
    system_prompt = render_system_prompt(str(workspace_path))

    agent = ReActAgent(
        tools=tools,
        model=resolved_model,
        system_prompt=system_prompt,
        api_key=api_key,
        base_url=base_url,
        max_steps=max_steps,
    )

    user_task = task.strip() if task else input("请输入任务：").strip()
    if not user_task:
        raise click.ClickException("任务内容不能为空。")

    final_answer = agent.run(user_task)
    print(f"\n✅ Final Answer:\n{final_answer}")


if __name__ == "__main__":
    main()
