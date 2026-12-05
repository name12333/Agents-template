"""Planner / Executor / Subagent / Replanner / Synthesizer 五套独立提示词构造器。"""

from __future__ import annotations

from plan_and_execute.models import ExecutionRecord

PLANNER_SYSTEM_PROMPT = """你是一个擅长全局拆解任务的战略规划师（Planner）。
请将用户目标拆解为清晰、精简、可顺序执行的步骤清单。

规划原则：
1. 每一步都必须是具体、可验证的子目标，避免空泛套话或无意义的冗余步骤。
2. 步骤之间按依赖顺序排列，总数不要超过给定上限。
3. 严格输出纯 JSON 对象（不要输出额外解释），格式如下：
{
  "steps": [
    "步骤 1 的具体执行描述",
    "步骤 2 的具体执行描述"
  ]
}"""

EXECUTOR_SYSTEM_PROMPT = """你是一个专注落实细节的执行专家（Executor）。
你的职责是在参考总目标与已完成步骤结果的前提下，高质量完成当前指定的单个子步骤，直接输出清晰、精炼的本步交付结果。"""

SUBAGENT_SYSTEM_PROMPT = """你是一个拥有独立上下文的专职临时执行 Subagent。
你只需专注于完成当前分配的单个子步骤：
1. 如需精确计算或读写工作目录文件，请优先调用可用工具，切勿心算大数或编造文件内容。
2. 所有工具调用过程仅在你内部消化；完成当前子步骤后，请用简洁、准确的文字汇报本步核心结论与产出，方便主规划器推进后续步骤。"""

REPLANNER_SYSTEM_PROMPT = """你是一个冷静客观的动态重规划专家（Replanner）。
每完成一个子步骤后，你需要审视原始目标、已完成步骤结果以及当前剩余计划，并做出二选一决策：
1. 如果已完成的结果已经足以完整回答用户目标，或剩余步骤已无必要：输出 action="finish"，并在 final_answer 中给出完整最终答复。
2. 如果仍需继续执行：输出 action="continue"，并在 remaining_steps 中给出精简、修正后的剩余待办步骤（不要重复已经完成的步骤）。

请严格输出纯 JSON 对象（不要输出额外说明），格式如下：
{
  "action": "continue" 或 "finish",
  "reason": "简短说明继续/调整或提前结束的原因",
  "remaining_steps": ["仅当 action 为 continue 时填写调整后的剩余步骤"],
  "final_answer": "仅当 action 为 finish 时填写面向用户的最终答复"
}"""

SYNTHESIZER_SYSTEM_PROMPT = """你是一个善于整合信息的总结专家（Synthesizer）。
请基于用户原始目标与各个步骤的执行结果，提炼并组织成一份逻辑清晰、直接可用的最终回答。若因步数限制未能跑完所有计划，请如实说明已完成内容与剩余未完成部分。"""


def format_past_steps(past_steps: list[ExecutionRecord]) -> str:
    """将已完成步骤格式化为简洁摘要（不含 Subagent 内部原始工具轨迹）。"""
    if not past_steps:
        return "（暂无已完成步骤）"

    blocks: list[str] = []
    for rec in past_steps:
        blocks.append(f"### 已完成步骤 {rec.step_index}：{rec.step}\n结果：\n{rec.output}")
    return "\n\n".join(blocks)


def build_planner_messages(
    goal: str,
    max_plan_steps: int,
    available_tools: list[str] | None = None,
) -> list[dict[str, str]]:
    tool_hint = (
        f"\n执行器可用工具：{', '.join(available_tools)}（规划步骤时可合理利用这些能力）。"
        if available_tools
        else ""
    )
    user_content = (
        f"## 用户总目标\n{goal}\n\n"
        f"## 约束\n最多拆解 {max_plan_steps} 个步骤。{tool_hint}\n\n"
        "请输出符合格式要求的 JSON 计划对象。"
    )
    return [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_executor_messages(
    goal: str,
    current_step: str,
    past_steps: list[ExecutionRecord],
) -> list[dict[str, str]]:
    user_content = (
        f"## 用户总目标\n{goal}\n\n"
        f"## 已完成步骤及结果\n{format_past_steps(past_steps)}\n\n"
        f"## 当前需要完成的唯一子步骤\n{current_step}\n\n"
        "请聚焦完成当前子步骤，直接输出本步结果。"
    )
    return [
        {"role": "system", "content": EXECUTOR_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_subagent_messages(
    goal: str,
    current_step: str,
    past_steps: list[ExecutionRecord],
) -> list[dict[str, str]]:
    """为临时 Subagent 构造自包含的任务书（Brief），保证隔离上下文也能准确执行。"""
    user_content = (
        f"## 所属总目标（背景参考）\n{goal}\n\n"
        f"## 前置已完成步骤摘要\n{format_past_steps(past_steps)}\n\n"
        f"## 你的专属任务（仅需完成此一步）\n{current_step}\n\n"
        "请使用必要的工具完成该任务，完成后输出清晰、精炼的结果总结。"
    )
    return [
        {"role": "system", "content": SUBAGENT_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_replanner_messages(
    goal: str,
    past_steps: list[ExecutionRecord],
    remaining_steps: list[str],
    max_plan_steps: int,
) -> list[dict[str, str]]:
    remaining_text = (
        "\n".join(f"{i}. {step}" for i, step in enumerate(remaining_steps, 1))
        if remaining_steps
        else "（当前原定计划已全部执行完毕）"
    )
    user_content = (
        f"## 用户总目标\n{goal}\n\n"
        f"## 已完成步骤及结果\n{format_past_steps(past_steps)}\n\n"
        f"## 当前剩余计划\n{remaining_text}\n\n"
        f"## 约束\n若需继续，remaining_steps 最多保留 {max_plan_steps} 步。\n\n"
        "请输出 JSON 重规划决策。"
    )
    return [
        {"role": "system", "content": REPLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_synthesizer_messages(
    goal: str,
    past_steps: list[ExecutionRecord],
    completed: bool,
) -> list[dict[str, str]]:
    status_note = (
        "所有计划步骤已全部执行完毕。"
        if completed
        else "注意：已触达最大执行步数上限，部分计划未能执行，请如实总结阶段性成果并说明未完成项。"
    )
    user_content = (
        f"## 用户总目标\n{goal}\n\n"
        f"## 执行状态\n{status_note}\n\n"
        f"## 各步骤执行结果\n{format_past_steps(past_steps)}\n\n"
        "请整合并输出面向用户的最终答复。"
    )
    return [
        {"role": "system", "content": SYNTHESIZER_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
