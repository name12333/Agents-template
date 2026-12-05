"""Orchestrator-Workers 命令行入口（内置 4 人技术评审专家团，支持异构主管模型）。"""

from __future__ import annotations

import os
from dataclasses import dataclass

import click
from dotenv import load_dotenv
from openai import OpenAI

from orchestrator_workers.agent import OrchestratorWorkersAgent
from orchestrator_workers.worker import create_default_review_team

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openrouter/auto"


@dataclass(frozen=True)
class LLMConfig:
    """Worker 端与可选独立主管（Orchestrator）端的完整连接配置。"""

    api_key: str
    base_url: str
    model: str
    orchestrator_api_key: str
    orchestrator_base_url: str
    orchestrator_model: str

    @property
    def uses_separate_orchestrator_client(self) -> bool:
        return (
            self.orchestrator_api_key != self.api_key
            or self.orchestrator_base_url != self.base_url
        )


def load_llm_config(
    *,
    model_override: str | None = None,
    orchestrator_model_override: str | None = None,
    orchestrator_base_url_override: str | None = None,
    load_env: bool = True,
) -> LLMConfig:
    """从 .env 或环境变量加载 Worker 模型及可选独立主管模型配置。"""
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

    orchestrator_model = (
        (orchestrator_model_override or "").strip()
        or os.getenv("LLM_ORCHESTRATOR_MODEL", "").strip()
        or model
    )
    orchestrator_base_url = (
        (orchestrator_base_url_override or "").strip()
        or os.getenv("LLM_ORCHESTRATOR_BASE_URL", "").strip()
        or base_url
    )
    orchestrator_api_key = (
        os.getenv("LLM_ORCHESTRATOR_API_KEY", "").strip() or api_key
    )

    return LLMConfig(
        api_key=api_key,
        base_url=base_url,
        model=model,
        orchestrator_api_key=orchestrator_api_key,
        orchestrator_base_url=orchestrator_base_url,
        orchestrator_model=orchestrator_model,
    )


@click.command()
@click.option("-t", "--task", default=None, help="直接指定任务内容（省略则交互输入）。")
@click.option("-m", "--model", default=None, help="覆盖 Worker 端默认模型 ID（LLM_MODEL）。")
@click.option(
    "--orchestrator-model",
    default=None,
    help="指定独立的主管/汇总模型 ID（覆盖 LLM_ORCHESTRATOR_MODEL，默认与主模型相同）。",
)
@click.option(
    "--orchestrator-base-url",
    default=None,
    help="跨平台主管配置时覆盖 LLM_ORCHESTRATOR_BASE_URL（密钥建议写在 .env 的 LLM_ORCHESTRATOR_API_KEY）。",
)
@click.option(
    "--max-subtasks",
    default=4,
    show_default=True,
    type=click.IntRange(min=1),
    help="主管最多拆解的并行子任务数。",
)
@click.option(
    "--max-concurrency",
    default=4,
    show_default=True,
    type=click.IntRange(min=1),
    help="线程池最大并发 Worker 数量。",
)
def main(
    task: str | None,
    model: str | None,
    orchestrator_model: str | None,
    orchestrator_base_url: str | None,
    max_subtasks: int,
    max_concurrency: int,
) -> None:
    """运行最小 Orchestrator-Workers（中心化并发多 Agent）模板。"""
    config = load_llm_config(
        model_override=model,
        orchestrator_model_override=orchestrator_model,
        orchestrator_base_url_override=orchestrator_base_url,
    )

    worker_client = OpenAI(api_key=config.api_key, base_url=config.base_url)
    orchestrator_client = (
        OpenAI(
            api_key=config.orchestrator_api_key,
            base_url=config.orchestrator_base_url,
        )
        if config.uses_separate_orchestrator_client
        else worker_client
    )

    agent = OrchestratorWorkersAgent(
        model=config.model,
        workers=create_default_review_team(),
        orchestrator_model=config.orchestrator_model,
        client=worker_client,
        orchestrator_client=orchestrator_client,
        max_subtasks=max_subtasks,
        max_concurrency=max_concurrency,
    )

    user_task = task.strip() if task else input("请输入复杂任务：").strip()
    if not user_task:
        raise click.ClickException("任务内容不能为空。")

    result = agent.run(user_task)
    succeeded = sum(1 for r in result.worker_results if r.success)

    print("\n" + "=" * 60)
    print(
        f"✅ 汇总完成（共派发 {len(result.worker_results)} 路 Worker，成功 {succeeded} 路）：\n"
    )
    print(result.final_answer)


if __name__ == "__main__":
    main()
