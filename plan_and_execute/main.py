"""Plan-and-Execute（含 Subagent 执行器）命令行入口。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import click
from dotenv import load_dotenv
from openai import OpenAI

from plan_and_execute.agent import PlanAndExecuteAgent
from plan_and_execute.executors import LLMStepExecutor, StepExecutor
from plan_and_execute.subagent import (
    SubagentStepExecutor,
    build_default_subagent_tools,
)

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openrouter/auto"


@dataclass(frozen=True)
class LLMConfig:
    """执行端主模型与可选独立规划端模型的完整连接配置。"""

    api_key: str
    base_url: str
    model: str
    planner_api_key: str
    planner_base_url: str
    planner_model: str

    @property
    def uses_separate_planner_client(self) -> bool:
        return (
            self.planner_api_key != self.api_key
            or self.planner_base_url != self.base_url
        )


def load_llm_config(
    *,
    model_override: str | None = None,
    planner_model_override: str | None = None,
    planner_base_url_override: str | None = None,
    load_env: bool = True,
) -> LLMConfig:
    """从 .env 或环境变量加载执行模型及可选独立规划模型配置。"""
    if load_env:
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

    planner_model = (
        (planner_model_override or "").strip()
        or os.getenv("LLM_PLANNER_MODEL", "").strip()
        or model
    )
    planner_base_url = (
        (planner_base_url_override or "").strip()
        or os.getenv("LLM_PLANNER_BASE_URL", "").strip()
        or base_url
    )
    planner_api_key = os.getenv("LLM_PLANNER_API_KEY", "").strip() or api_key

    return LLMConfig(
        api_key=api_key,
        base_url=base_url,
        model=model,
        planner_api_key=planner_api_key,
        planner_base_url=planner_base_url,
        planner_model=planner_model,
    )


@click.command()
@click.option(
    "--mode",
    type=click.Choice(["dynamic", "static"], case_sensitive=False),
    default="dynamic",
    show_default=True,
    help="规划模式：dynamic（启用 Replanner 动态重规划）或 static（经典静态 Plan-and-Solve）。",
)
@click.option(
    "--executor",
    "executor_mode",
    type=click.Choice(["subagent", "llm"], case_sensitive=False),
    default="subagent",
    show_default=True,
    help="单步执行器：subagent（每步拉起隔离上下文 Tool-Calling Subagent）或 llm（纯推理）。",
)
@click.option(
    "--workspace",
    default=None,
    type=click.Path(file_okay=False, dir_okay=True),
    help="仅 subagent 模式生效：指定后自动解锁该目录内的沙箱文件读写工具（目录不存在会自动创建）。",
)
@click.option(
    "--subagent-max-steps",
    default=6,
    show_default=True,
    type=click.IntRange(min=1),
    help="仅 subagent 模式生效：单个子步骤 Subagent 内部最大工具调用轮数。",
)
@click.option("-t", "--task", default=None, help="直接指定任务目标（省略则交互输入）。")
@click.option("-m", "--model", default=None, help="覆盖执行端模型 ID（LLM_MODEL）。")
@click.option(
    "--planner-model",
    default=None,
    help="指定独立的规划/重规划模型 ID（覆盖 LLM_PLANNER_MODEL，默认与主模型相同）。",
)
@click.option(
    "--planner-base-url",
    default=None,
    help="跨平台规划时覆盖 LLM_PLANNER_BASE_URL（API Key 建议通过 .env 的 LLM_PLANNER_API_KEY 设置）。",
)
@click.option(
    "--max-plan-steps",
    default=8,
    show_default=True,
    type=click.IntRange(min=1),
    help="单次规划允许的最大步骤数。",
)
@click.option(
    "--max-executions",
    default=10,
    show_default=True,
    type=click.IntRange(min=1),
    help="主循环最大执行步数熔断上限，防止动态重规划死循环。",
)
def main(
    mode: str,
    executor_mode: str,
    workspace: str | None,
    subagent_max_steps: int,
    task: str | None,
    model: str | None,
    planner_model: str | None,
    planner_base_url: str | None,
    max_plan_steps: int,
    max_executions: int,
) -> None:
    """运行最小 Plan-and-Execute（含隔离上下文 Subagent）Agent 模板。"""
    config = load_llm_config(
        model_override=model,
        planner_model_override=planner_model,
        planner_base_url_override=planner_base_url,
    )

    main_client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    planner_client = (
        OpenAI(api_key=config.planner_api_key, base_url=config.planner_base_url)
        if config.uses_separate_planner_client
        else main_client
    )

    executor: StepExecutor
    if executor_mode.lower() == "subagent":
        resolved_workspace: str | None = None
        if workspace:
            ws_path = Path(workspace).resolve()
            ws_path.mkdir(parents=True, exist_ok=True)
            resolved_workspace = str(ws_path)
        tools = build_default_subagent_tools(resolved_workspace)
        executor = SubagentStepExecutor(
            client=main_client,
            model=config.model,
            tools=tools,
            max_steps=subagent_max_steps,
        )
    else:
        executor = LLMStepExecutor(
            client=main_client,
            model=config.model,
        )

    agent = PlanAndExecuteAgent(
        model=config.model,
        planner_model=config.planner_model,
        executor=executor,
        client=main_client,
        planner_client=planner_client,
        enable_replan=(mode.lower() == "dynamic"),
        max_plan_steps=max_plan_steps,
        max_executions=max_executions,
    )

    user_task = task.strip() if task else input("请输入任务目标：").strip()
    if not user_task:
        raise click.ClickException("任务目标不能为空。")

    result = agent.run(user_task)

    print("\n" + "=" * 60)
    status_line = (
        f"✅ 任务完成（共执行 {result.steps_executed} 步）"
        if result.completed
        else f"⚠️ 已达到最大执行步数限制（共执行 {result.steps_executed} 步，以下为阶段性汇总）"
    )
    print(f"{status_line}\n")
    print(result.final_answer)


if __name__ == "__main__":
    main()
