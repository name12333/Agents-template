"""Reflection（反思优化）Agent 核心引擎：支持纯自反思与外部验证驱动反思（Grounded Reflection）。"""

from __future__ import annotations

import json
import re
from typing import Any

from openai import OpenAI

from reflection.memory import (
    AttemptRecord,
    EvaluationResult,
    ReflectionMemory,
    ReflectionResult,
    VerificationResult,
)
from reflection.prompt import (
    DEFAULT_TEXT_RUBRIC,
    build_evaluator_messages,
    build_generator_messages,
)
from reflection.verifiers import Verifier

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    """容错提取 JSON 对象：依次尝试原文解析、Markdown 代码块提取、最外层大括号提取。"""
    text = raw_text.strip()
    if not text:
        return None

    candidates = [text]
    fence_match = _JSON_FENCE_RE.search(text)
    if fence_match:
        candidates.append(fence_match.group(1).strip())

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed

    return None


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "pass", "passed", "yes", "1"}
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def _coerce_score(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(1, min(10, int(round(value))))
    if isinstance(value, str):
        try:
            return max(1, min(10, int(round(float(value.strip())))))
        except ValueError:
            return None
    return None


def parse_evaluation_response(raw_text: str) -> EvaluationResult:
    """将 Evaluator 的文本响应稳健解析为 EvaluationResult（解析失败时安全降级）。"""
    data = _extract_json_dict(raw_text)
    if data is None:
        fallback_feedback = raw_text.strip() or "评审器未返回有效内容。"
        return EvaluationResult(
            passed=False,
            score=None,
            issues=["评审输出非标准 JSON，已按未通过降级处理"],
            feedback=fallback_feedback,
        )

    passed = _coerce_bool(data.get("passed", False))
    score = _coerce_score(data.get("score"))

    raw_issues = data.get("issues", [])
    if isinstance(raw_issues, list):
        issues = [str(item).strip() for item in raw_issues if str(item).strip()]
    elif isinstance(raw_issues, str) and raw_issues.strip():
        issues = [raw_issues.strip()]
    else:
        issues = []

    feedback = str(data.get("feedback", "")).strip()
    if not feedback:
        feedback = "；".join(issues) if issues else ("评审通过。" if passed else "请根据评审标准改进。")

    return EvaluationResult(
        passed=passed,
        score=score,
        issues=issues,
        feedback=feedback,
    )


class ReflectionAgent:
    """通用 Reflection Agent 引擎：Generator/Evaluator 上下文隔离 + 可选外部 Verifier 一票否决。"""

    def __init__(
        self,
        model: str,
        *,
        rubric: str = DEFAULT_TEXT_RUBRIC,
        evaluator_model: str | None = None,
        verifier: Verifier | None = None,
        client: OpenAI | None = None,
        evaluator_client: OpenAI | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        max_rounds: int = 3,
        generator_temperature: float = 0.7,
        evaluator_temperature: float = 0.1,
        verbose: bool = True,
    ) -> None:
        if max_rounds < 1:
            raise ValueError("max_rounds 必须大于等于 1")

        if client is not None:
            self.client = client
        else:
            if not api_key:
                raise ValueError("未提供 client 时，必须传入 api_key")
            self.client = OpenAI(api_key=api_key, base_url=base_url)

        self.evaluator_client = evaluator_client or self.client
        self.model = model
        self.evaluator_model = evaluator_model or model
        self.rubric = rubric
        self.verifier = verifier
        self.max_rounds = max_rounds
        self.generator_temperature = generator_temperature
        self.evaluator_temperature = evaluator_temperature
        self.verbose = verbose
        self.last_memory: ReflectionMemory | None = None

    def run(self, task: str) -> ReflectionResult:
        """执行「生成/修订 -> 可选客观验证 -> 独立评审 -> 收敛或熔断」闭环。"""
        memory = ReflectionMemory()
        self.last_memory = memory

        for round_idx in range(1, self.max_rounds + 1):
            if self.verbose:
                print(
                    f"\n=== Round {round_idx}/{self.max_rounds}："
                    f"Generator ({self.model}) 正在生成 ==="
                )

            gen_messages = build_generator_messages(task, self.rubric, memory)
            draft = self._call_llm(
                client=self.client,
                model=self.model,
                messages=gen_messages,
                temperature=self.generator_temperature,
                role_label="Generator",
            )
            if self.verbose:
                print(f"\n📝 Draft (Round {round_idx}):\n{draft}")

            verification = self._run_verifier(draft)
            if self.verbose and verification is not None:
                badge = "✅ 通过" if verification.passed else "❌ 未通过"
                print(f"\n🧪 Verifier ({badge}):\n{verification.details}")

            if self.verbose:
                print(f"\n🔎 Evaluator ({self.evaluator_model}) 正在独立评审...")

            eval_messages = build_evaluator_messages(
                task, self.rubric, draft, verification
            )
            raw_eval = self._call_llm(
                client=self.evaluator_client,
                model=self.evaluator_model,
                messages=eval_messages,
                temperature=self.evaluator_temperature,
                role_label="Evaluator",
            )
            evaluation = self._merge_with_verification(
                parse_evaluation_response(raw_eval),
                verification,
            )

            if self.verbose:
                status = "✅ PASS" if evaluation.passed else "🔁 NEEDS REVISION"
                score_str = (
                    f" | 评分: {evaluation.score}/10"
                    if evaluation.score is not None
                    else ""
                )
                print(f"📊 Evaluation: {status}{score_str}\n反馈：{evaluation.feedback}")

            memory.add(
                AttemptRecord(
                    round_index=round_idx,
                    draft=draft,
                    verification=verification,
                    evaluation=evaluation,
                )
            )

            if evaluation.passed:
                return ReflectionResult(
                    final_output=draft,
                    passed=True,
                    rounds_used=round_idx,
                    history=memory.records,
                    best_output=draft,
                )

        latest = memory.latest
        best = memory.best_attempt
        assert latest is not None and best is not None
        return ReflectionResult(
            final_output=latest.draft,
            passed=False,
            rounds_used=self.max_rounds,
            history=memory.records,
            best_output=best.draft,
        )

    def _run_verifier(self, draft: str) -> VerificationResult | None:
        if self.verifier is None:
            return None
        try:
            return self.verifier(draft)
        except Exception as exc:
            return VerificationResult(
                passed=False,
                details=f"外部校验器执行异常：{type(exc).__name__}: {exc}",
            )

    @staticmethod
    def _merge_with_verification(
        evaluation: EvaluationResult,
        verification: VerificationResult | None,
    ) -> EvaluationResult:
        """强制执行外部客观验证一票否决权：外部校验未通过时绝不允许判为通过。"""
        if verification is None or verification.passed:
            return evaluation

        issues = list(evaluation.issues)
        feedback = evaluation.feedback
        if evaluation.passed:
            issues.insert(0, "外部客观验证未通过（引擎强制否决）")
            feedback = (
                f"外部客观验证未通过，请根据以下真实运行报错修复代码：\n"
                f"{verification.details}\n\n审稿补充意见：{feedback}"
            )

        return EvaluationResult(
            passed=False,
            score=evaluation.score,
            issues=issues,
            feedback=feedback,
        )

    def _call_llm(
        self,
        *,
        client: OpenAI,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        role_label: str,
    ) -> str:
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
        )
        if not response.choices:
            raise RuntimeError(f"{role_label} 未返回有效响应（choices 为空）")

        message = response.choices[0].message
        if self.verbose:
            reasoning = getattr(message, "reasoning_content", None) or getattr(
                message, "reasoning", None
            )
            if reasoning:
                print(f"🧠 {role_label} Reasoning:\n{reasoning}")

        return (message.content or "").strip()
