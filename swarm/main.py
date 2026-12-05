"""Swarm / Handoff 命令行入口（支持多轮持续交互聊天与 --task 单轮模式）。"""

from __future__ import annotations

import os

import click
from dotenv import load_dotenv

from swarm.demo_agents import create_demo_support_swarm
from swarm.runner import SwarmRunner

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
@click.option(
    "-t",
    "--task",
    default=None,
    help="单轮任务内容（省略则进入多轮持续交互对话模式，体验跨专家无缝交接）。",
)
@click.option("-m", "--model", default=None, help="覆盖 .env 中的 LLM_MODEL 配置。")
@click.option(
    "--entry-agent",
    default="triage",
    show_default=True,
    help="初始持麦入口专家（内置演示可选：triage、billing、tech_support）。",
)
@click.option(
    "--max-turns",
    default=10,
    show_default=True,
    type=click.IntRange(min=1),
    help="单轮用户输入允许的最大内部流转次数。",
)
@click.option(
    "--max-handoffs",
    default=5,
    show_default=True,
    type=click.IntRange(min=0),
    help="单轮允许的最大专家交接次数（防踢皮球熔断）。",
)
def main(
    task: str | None,
    model: str | None,
    entry_agent: str,
    max_turns: int,
    max_handoffs: int,
) -> None:
    """运行最小 Swarm / Handoff（去中心化专家交接）多 Agent 模板。"""
    api_key, base_url, resolved_model = load_llm_config(model_override=model)

    runner = SwarmRunner(
        agents=create_demo_support_swarm(),
        entry_agent=entry_agent,
        model=resolved_model,
        api_key=api_key,
        base_url=base_url,
        max_turns=max_turns,
        max_handoffs=max_handoffs,
    )

    # 单轮非交互模式
    if task:
        result = runner.run_turn(task.strip())
        path = " -> ".join(
            [entry_agent, *(event.to_agent for event in result.handoffs)]
        )
        print("\n" + "=" * 60)
        print(f"🤖 最终答复专家：[{result.final_agent}]（流转路径：{path}）\n")
        print(result.response)
        return

    # 默认多轮持续交互模式（展示去中心化话筒交接的真正威力）
    print("Swarm 多专家交互会话已启动（内置演示订单：ORD-1001 / ORD-1002 / ORD-1003）。")
    print("输入 /reset 重置会话，输入 exit 或 quit 退出。\n")

    while True:
        try:
            user_input = input(f"[{runner.active_agent.name}] 你：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n会话结束。")
            break

        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            print("会话结束。")
            break
        if user_input == "/reset":
            runner.reset()
            print(f"🔄 会话已重置，当前回到入口专家 [{runner.active_agent.name}]。\n")
            continue

        result = runner.run_turn(user_input)
        print(f"\n[{result.final_agent}]：{result.response}\n")


if __name__ == "__main__":
    main()
