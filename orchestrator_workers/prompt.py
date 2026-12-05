"""Orchestrator 拆单、专职 Worker 任务书与 Synthesizer 汇总三套独立提示词。"""

from __future__ import annotations

from orchestrator_workers.models import SubTask, WorkerResult, WorkerSpec

ORCHESTRATOR_SYSTEM_PROMPT = """你是一个资深的技术项目主管（Orchestrator）。
你的职责不是自己包揽所有细节，而是分析用户的复杂任务，将其**动态拆解为互不重叠、可以并行推进的子任务**，并精准派发给最合适的专职 Worker。

拆单原则：
1. 按需拆解：只需调用真正相关的专家，不要为了凑数强行派活。
2. 边界互斥：每个子任务应覆盖独立维度，避免多个专家重复说同样的话。
3. 任务书自包含：Worker 看不到主对话，因此每个子任务的 `brief` 必须写清背景、明确要求与期望输出重点。
4. 严格输出纯 JSON 对象（不要包含多余解释），格式如下：
{
  "reasoning": "简短说明拆解与分工思路",
  "subtasks": [
    {
      "id": "t1",
      "worker": "专家的 name 标识（必须从可用专家列表选择）",
      "title": "简短子任务标题",
      "brief": "发给该专家的自包含详细指令"
    }
  ]
}"""

SYNTHESIZER_SYSTEM_PROMPT = """你是一个善于统筹整合的首席主编/主管（Synthesizer）。
你已收齐各位专职 Worker 的并行交付成果，请将它们融合成一份**结构清晰、口径统一、消除重复、可直接落地**的最终综合方案。
如果某位专家执行失败，请在文末如实标注缺失的维度，切勿编造该路结果。"""


def build_orchestrator_messages(
    task: str,
    workers: list[WorkerSpec],
    max_subtasks: int,
) -> list[dict[str, str]]:
    roster_lines = [
        f"- `{w.name}`（{w.role}）：{w.description}" for w in workers
    ]
    user_content = (
        f"## 用户总任务\n{task}\n\n"
        f"## 可派发的专职 Worker 团队\n" + "\n".join(roster_lines) + "\n\n"
        f"## 约束\n最多拆解 {max_subtasks} 个并行子任务。请仅输出 JSON 拆单对象。"
    )
    return [
        {"role": "system", "content": ORCHESTRATOR_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_worker_messages(
    spec: WorkerSpec,
    main_task: str,
    subtask: SubTask,
) -> list[dict[str, str]]:
    user_content = (
        f"## 所属整体项目背景\n{main_task}\n\n"
        f"## 分配给你的专属子任务（{subtask.task_id}：{subtask.title}）\n{subtask.brief}\n\n"
        "请立足你的专业岗位，直接给出高质量、条理清晰、可执行的专业交付内容（聚焦你负责的维度，不要越界重复其他岗位工作）。"
    )
    return [
        {"role": "system", "content": spec.system_prompt},
        {"role": "user", "content": user_content},
    ]


def build_synthesizer_messages(
    task: str,
    reasoning: str,
    worker_results: list[WorkerResult],
) -> list[dict[str, str]]:
    blocks: list[str] = []
    for res in worker_results:
        if res.success:
            blocks.append(
                f"### [{res.task_id}] {res.title}（负责专家：{res.role} `{res.worker}`）\n"
                f"{res.output}"
            )
        else:
            blocks.append(
                f"### [{res.task_id}] {res.title}（负责专家：{res.role} `{res.worker}` - 执行失败）\n"
                f"错误信息：{res.error}"
            )

    plan_note = f"## 初始拆单思路\n{reasoning}\n\n" if reasoning else ""
    user_content = (
        f"## 用户原始任务\n{task}\n\n"
        f"{plan_note}"
        f"## 各专职 Worker 交付成果\n\n" + "\n\n".join(blocks) + "\n\n"
        "请整合并输出一份完整、连贯、重点突出的最终方案。"
    )
    return [
        {"role": "system", "content": SYNTHESIZER_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
