"""Reflection Agent 命令行入口（支持纯文本自反思与代码测试验证反思双模式）。"""

from __future__ import annotations

import os
from dataclasses import dataclass

import click
from dotenv import load_dotenv
from openai import OpenAI

from reflection.agent import ReflectionAgent
from reflection.prompt import DEFAULT_CODE_RUBRIC, DEFAULT_TEXT_RUBRIC
from reflection.verifiers import PythonCodeVerifier

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openrouter/auto"


@dataclass(frozen=True)
class LLMConfig:
    """主生成模型与可选独立审稿模型的完整连接配置。"""

    api_key: str
    base_url: str
    model: str
    evaluator_api_key: str
    evaluator_base_url: str
    evaluator_model: str

    @property
    def uses_separate_evaluator_client(self) -> bool:
        return (
            self.evaluator_api_key != self.api_key
            or self.evaluator_base_url != self.base_url
        )


def load_llm_config(
    *,
    model_override: str | None = None,
    evaluator_model_override: str | None = None,
    evaluator_base_url_override: str | None = None,
    load_env: bool = True,
) -> LLMConfig:
    """从 .env 或环境变量加载主模型及可选独立审稿模型配置。"""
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

    evaluator_model = (
        (evaluator_model_override or "").strip()
        or os.getenv("LLM_EVALUATOR_MODEL", "").strip()
        or model
    )
    evaluator_base_url = (
        (evaluator_base_url_override or "").strip()
        or os.getenv("LLM_EVALUATOR_BASE_URL", "").strip()
        or base_url
    )
    evaluator_api_key = os.getenv("LLM_EVALUATOR_API_KEY", "").strip() or api_key

    return LLMConfig(
        api_key=api_key,
        base_url=base_url,
        model=model,
        evaluator_api_key=evaluator_api_key,
        evaluator_base_url=evaluator_base_url,
        evaluator_model=evaluator_model,
    )


@click.command()
@click.option(
    "--mode",
    type=click.Choice(["text", "code"], case_sensitive=False),
    default="text",
    show_default=True,
    help="运行模式：text（纯自反思）或 code（Python 子进程验证驱动反思）。",
)
@click.option("-t", "--task", default=None, help="直接指定任务内容（省略则交互输入）。")
@click.option("--rubric", default=None, help="自定义评审标准（省略则使用对应模式默认 Rubric）。")
@click.option(
    "--test-code",
    default="",
    help="仅 code 模式生效：附加到生成代码末尾运行的 Python 断言/测试语句。",
)
@click.option("-m", "--model", default=None, help="覆盖 .env 中的 LLM_MODEL 配置。")
@click.option(
    "--evaluator-model",
    default=None,
    help="指定独立的评审模型 ID（覆盖 LLM_EVALUATOR_MODEL，默认与主模型相同）。",
)
@click.option(
    "--evaluator-base-url",
    default=None,
    help="跨平台审稿时覆盖 LLM_EVALUATOR_BASE_URL（API Key 建议通过 .env 的 LLM_EVALUATOR_API_KEY 设置）。",
)
@click.option(
    "--max-rounds",
    default=3,
    show_default=True,
    type=click.IntRange(min=1),
    help="最大反思优化轮数，防止无限空转。",
)
@click.option(
    "-y",
    "--yes",
    is_flag=True,
    default=False,
    help="仅 code 模式生效：跳过运行生成代码前的交互确认提示。",
)
def main(
    mode: str,
    task: str | None,
    rubric: str | None,
    test_code: str,
    model: str | None,
    evaluator_model: str | None,
    evaluator_base_url: str | None,
    max_rounds: int,
    yes: bool,
) -> None:
    """运行最小 Reflection（反思优化）Agent 模板。"""
    config = load_llm_config(
        model_override=model,
        evaluator_model_override=evaluator_model,
        evaluator_base_url_override=evaluator_base_url,
    )

    normalized_mode = mode.lower()
    if normalized_mode == "code":
        resolved_rubric = rubric or DEFAULT_CODE_RUBRIC
        verifier = PythonCodeVerifier(
            test_code=test_code,
            require_confirmation=not yes,
        )
    else:
        resolved_rubric = rubric or DEFAULT_TEXT_RUBRIC
        verifier = None

    evaluator_client = (
        OpenAI(
            api_key=config.evaluator_api_key,
            base_url=config.evaluator_base_url,
        )
        if config.uses_separate_evaluator_client
        else None
    )

    agent = ReflectionAgent(
        model=config.model,
        evaluator_model=config.evaluator_model,
        rubric=resolved_rubric,
        verifier=verifier,
        api_key=config.api_key,
        base_url=config.base_url,
        evaluator_client=evaluator_client,
        max_rounds=max_rounds,
    )

    user_task = task.strip() if task else input("请输入任务：").strip()
    if not user_task:
        raise click.ClickException("任务内容不能为空。")

    result = agent.run(user_task)

    print("\n" + "=" * 60)
    if result.passed:
        print(f"✅ 反思通过（共 {result.rounds_used} 轮），最终输出：\n")
        print(result.final_output)
    else:
        print(f"⚠️ 已达到最大轮数（{result.rounds_used} 轮）仍未全部通过。")
        print("\n【历史最佳版本】\n")
        print(result.best_output)


if __name__ == "__main__":
    main()
