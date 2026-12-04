"""Generator 与 Evaluator 分离的提示词模板及内置评审标准（Rubric）。"""

from __future__ import annotations

from reflection.memory import ReflectionMemory, VerificationResult

DEFAULT_TEXT_RUBRIC = """1. 准确性：内容事实准确、概念清晰，无明显错误或自相矛盾。
2. 完整性：完整覆盖用户任务中的所有要求（包括字数、格式、要点等约束）。
3. 逻辑与结构：条理清晰、层次分明，读者能轻松理解核心观点。
4. 简洁自然：表达精炼、无冗余套话。"""

DEFAULT_CODE_RUBRIC = """1. 正确性：准确满足任务需求，若存在外部测试验证则必须 100% 通过。
2. 健壮性：妥善处理常见边界条件（如空输入、负数、0、非法参数等）。
3. 可读性：Python 代码规范清晰、命名合理、包含必要类型注解或注释。
4. 输出格式：请直接输出完整可运行的 Python 代码（可使用 ```python 代码块包裹），不要夹杂多余闲聊。"""

GENERATOR_SYSTEM_PROMPT = """你是一个精益求精的内容与代码创作者（Generator）。
你的职责是根据用户任务与评审标准给出高质量回答；如果收到审稿人的反馈或外部测试报错，请针对每一个问题认真定点修改，直接输出修订后的完整成品，不要输出“好的，我已修改”等寒暄或自我辩解。"""

EVALUATOR_SYSTEM_PROMPT = """你是一个严格、客观、独立的审稿专家（Evaluator）。
你的职责是逐条对照评审标准（以及客观验证结果，如有），检查待审草稿是否存在真实缺陷。

评审铁律：
1. 客观克制：只有存在明确、可指出的缺陷或未满足约束时才判为不通过（passed=false）；若已达到高标准请果断判为通过（passed=true），不要吹毛求疵。
2. 外部验证优先：如果提供了“外部客观验证结果”且显示未通过，你必须判为 passed=false，并结合报错信息指出根本原因与修复方向。
3. 严格输出纯 JSON 对象（不要使用多余说明），字段格式如下：
{
  "passed": true 或 false,
  "score": 1 到 10 的整数,
  "issues": ["问题1（通过时可为空数组 []）"],
  "feedback": "面向作者的具体、可执行修改建议；通过时可简述通过理由"
}"""


def build_generator_messages(
    task: str,
    rubric: str,
    memory: ReflectionMemory,
) -> list[dict[str, str]]:
    """构造 Generator 的独立消息上下文（首轮生成 vs 后续定点修订）。"""
    latest = memory.latest
    if latest is None:
        user_content = (
            f"## 用户任务\n{task}\n\n"
            f"## 评审标准\n{rubric}\n\n"
            "请直接输出符合上述全部标准的初稿。"
        )
        return [
            {"role": "system", "content": GENERATOR_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

    sections = [
        f"## 用户任务\n{task}",
        f"## 评审标准\n{rubric}",
    ]

    earlier_lessons = memory.format_earlier_lessons()
    if earlier_lessons:
        sections.append(f"## 历史轮次避坑摘要（请避免重犯）\n{earlier_lessons}")

    sections.append(f"## 上一轮草稿（第 {latest.round_index} 轮）\n{latest.draft}")

    if latest.verification is not None:
        status = "通过" if latest.verification.passed else "未通过"
        sections.append(
            f"## 外部客观验证结果（{status}）\n{latest.verification.details}"
        )

    issues_text = (
        "\n".join(f"- {item}" for item in latest.evaluation.issues)
        if latest.evaluation.issues
        else "（无单独列项，请参考下方评审意见）"
    )
    sections.append(
        f"## 审稿人反馈\n问题列表：\n{issues_text}\n\n修改建议：\n{latest.evaluation.feedback}"
    )
    sections.append("请严格修复上述问题，直接输出修订后的完整成品。")

    return [
        {"role": "system", "content": GENERATOR_SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(sections)},
    ]


def build_evaluator_messages(
    task: str,
    rubric: str,
    draft: str,
    verification: VerificationResult | None = None,
) -> list[dict[str, str]]:
    """构造 Evaluator 的完全独立评审上下文（不混入 Generator 历史对话）。"""
    sections = [
        f"## 原始任务\n{task}",
        f"## 评审标准\n{rubric}",
        f"## 待审草稿\n{draft}",
    ]

    if verification is not None:
        status = "通过" if verification.passed else "未通过"
        sections.append(
            f"## 外部客观验证结果（真实运行结果，具有最高优先级：{status}）\n{verification.details}"
        )

    sections.append("请仅输出符合格式要求的 JSON 评审对象。")
    return [
        {"role": "system", "content": EVALUATOR_SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(sections)},
    ]
