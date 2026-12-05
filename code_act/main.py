"""CodeAct Agent 命令行入口。"""

from __future__ import annotations

import os

import click
from dotenv import load_dotenv

from code_act.agent import CodeActAgent
from code_act.demo_tools import create_demo_tools

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openrouter/auto"


def load_llm_config(model_override: str | None = None) -> tuple[str, str, str]:
    """从 .env 或环境变量加载主模型配置。"""
    load_dotenv()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        raise click.ClickException(
            "未找到 LLM_API_KEY 环境变量。请先复制 .env.example 为 .env 并填入你的 API Key。"
        )
    base_url = os.getenv("LLM_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    model = (
        (model_override or "").strip()
        or os.getenv("LLM_MODEL", DEFAULT_MODEL).strip()
        or DEFAULT_MODEL
    )
    return api_key, base_url, model


@click.command()
@click.option("-t", "--task", default=None, help="直接指定任务内容（省略则交互输入）。")
@click.option("-m", "--model", default=None, help="覆盖 .env 中的 LLM_MODEL 配置。")
@click.option(
    "--max-steps",
    default=8,
    show_default=True,
    type=click.IntRange(min=1),
    help="最大 CodeAct 推理步数。",
)
@click.option(
    "--timeout",
    default=5,
    show_default=True,
    type=click.IntRange(min=1),
    help="单次 Python 代码执行超时时间（秒）。",
)
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    default=False,
    help="跳过每次执行生成代码前的交互确认提示。",
)
def main(
    task: str | None,
    model: str | None,
    max_steps: int,
    timeout: int,
    yes: bool,
) -> None:
    """运行最小 CodeAct（有状态受限 Python REPL）Agent 模板。"""
    api_key, base_url, resolved_model = load_llm_config(model_override=model)

    agent = CodeActAgent(
        model=resolved_model,
        tools=create_demo_tools(),
        api_key=api_key,
        base_url=base_url,
        max_steps=max_steps,
        timeout=timeout,
        require_confirmation=not yes,
    )

    user_task = task.strip() if task else input("请输入任务：").strip()
    if not user_task:
        raise click.ClickException("任务内容不能为空。")

    result = agent.run(user_task)

    print("\n" + "=" * 60)
    print(
        f"✅ Final Answer（共 {result.steps_used} 步，执行代码 {len(result.executions)} 次）：\n"
    )
    print(result.final_answer)


if __name__ == "__main__":
    main()
