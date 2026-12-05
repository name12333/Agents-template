"""Reflection Agent 最小实现的本地单元测试（使用 Mock LLM，无需网络与 API Key）。"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from reflection import (
    PythonCodeVerifier,
    ReflectionAgent,
    VerificationResult,
    extract_python_code,
    parse_evaluation_response,
)
from reflection.main import load_llm_config


def _make_response(content: str, reasoning_content: str | None = None) -> Any:
    msg = SimpleNamespace(content=content, reasoning_content=reasoning_content)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class MockOpenAIClient:
    """按预设响应序列返回的极简 Mock OpenAI 客户端，记录每次调用的模型、温度与消息。"""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.recorded_requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create),
        )

    def _create(self, **kwargs: Any) -> Any:
        self.recorded_requests.append(json.loads(json.dumps(kwargs, ensure_ascii=False)))
        if not self._responses:
            raise AssertionError("MockOpenAIClient 的预设响应已耗尽")
        return self._responses.pop(0)


class TestParsingAndVerifiers(unittest.TestCase):
    def test_parse_evaluation_variants(self) -> None:
        # 1. 标准纯 JSON
        r1 = parse_evaluation_response(
            '{"passed": true, "score": 9, "issues": [], "feedback": "结构清晰"}'
        )
        self.assertTrue(r1.passed)
        self.assertEqual(r1.score, 9)
        self.assertEqual(r1.issues, [])
        self.assertEqual(r1.feedback, "结构清晰")

        # 2. Markdown 代码块包裹 + 浮点分数
        r2 = parse_evaluation_response(
            '评审如下：\n```json\n{"passed": "false", "score": 6.4, "issues": ["缺少边界判断"], "feedback": "补全负数处理"}\n```'
        )
        self.assertFalse(r2.passed)
        self.assertEqual(r2.score, 6)
        self.assertEqual(r2.issues, ["缺少边界判断"])
        self.assertEqual(r2.feedback, "补全负数处理")

        # 3. 前后夹带杂文的大括号提取
        r3 = parse_evaluation_response(
            '我认为本次结果还可以：{"passed": true, "score": "8", "feedback": "满足要求"} 谢谢！'
        )
        self.assertTrue(r3.passed)
        self.assertEqual(r3.score, 8)

        # 4. 彻底非 JSON 时的安全降级
        r4 = parse_evaluation_response("写得还行，但没有按 JSON 输出")
        self.assertFalse(r4.passed)
        self.assertIsNone(r4.score)
        self.assertIn("非标准 JSON", r4.issues[0])
        self.assertIn("写得还行", r4.feedback)

    def test_extract_python_code(self) -> None:
        wrapped = "说明文字\n```python\ndef f(x):\n    return x + 1\n```\n结束"
        self.assertEqual(extract_python_code(wrapped), "def f(x):\n    return x + 1")

        plain = "def g():\n    return 42\n"
        self.assertEqual(extract_python_code(plain), "def g():\n    return 42")

    def test_python_verifier_syntax_error_timeout_and_denial(self) -> None:
        # 1. 静态语法错误拦截
        verifier = PythonCodeVerifier(timeout=2)
        res_syntax = verifier("```python\ndef broken(:\n    pass\n```")
        self.assertFalse(res_syntax.passed)
        self.assertIn("语法错误", res_syntax.details)

        # 2. 死循环超时拦截
        verifier_fast = PythonCodeVerifier(timeout=1)
        res_timeout = verifier_fast("import time\ntime.sleep(3)")
        self.assertFalse(res_timeout.passed)
        self.assertIn("执行超时", res_timeout.details)

        # 3. 人工确认拒绝时不执行代码
        denied_called = False

        def deny_callback(_code: str) -> bool:
            nonlocal denied_called
            denied_called = True
            return False

        verifier_confirm = PythonCodeVerifier(confirm_callback=deny_callback)
        res_denied = verifier_confirm("print('should not run')")
        self.assertTrue(denied_called)
        self.assertFalse(res_denied.passed)
        self.assertIn("拒绝执行", res_denied.details)


class TestReflectionAgentLoop(unittest.TestCase):
    def test_pure_reflection_multi_round_convergence(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                # Round 1 Generator
                _make_response("初稿：ReAct 是一种方法。"),
                # Round 1 Evaluator -> 不通过
                _make_response(
                    json.dumps(
                        {
                            "passed": False,
                            "score": 5,
                            "issues": ["缺少生活类比", "未解释行动与观察循环"],
                            "feedback": "补充一个直观生活类比，并说清思考-行动-观察闭环。",
                        },
                        ensure_ascii=False,
                    )
                ),
                # Round 2 Generator
                _make_response("终稿：ReAct 就像查菜谱做菜，边思考、边动手查工具、再看结果调整。"),
                # Round 2 Evaluator -> 通过
                _make_response(
                    json.dumps(
                        {
                            "passed": True,
                            "score": 9,
                            "issues": [],
                            "feedback": "简明生动，完全满足要求。",
                        },
                        ensure_ascii=False,
                    )
                ),
            ]
        )

        agent = ReflectionAgent(
            model="mock-model",
            client=mock_client,  # type: ignore[arg-type]
            max_rounds=3,
            verbose=False,
        )
        result = agent.run("用一句话科普 ReAct，带生活类比")

        self.assertTrue(result.passed)
        self.assertEqual(result.rounds_used, 2)
        self.assertIn("查菜谱做菜", result.final_output)
        self.assertEqual(str(result), result.final_output)
        self.assertEqual(len(mock_client.recorded_requests), 4)

        # 验证 Generator 与 Evaluator 均为独立的 [system, user] 两消息上下文
        for req in mock_client.recorded_requests:
            self.assertEqual([m["role"] for m in req["messages"]], ["system", "user"])

        # 验证第 2 轮 Generator 收到了第 1 轮草稿与评审意见
        gen_round2_user = mock_client.recorded_requests[2]["messages"][1]["content"]
        self.assertIn("初稿：ReAct 是一种方法。", gen_round2_user)
        self.assertIn("缺少生活类比", gen_round2_user)

    def test_grounded_reflection_verifier_veto_and_fix(self) -> None:
        # 真实的外部 Python 子进程断言验证器
        verifier = PythonCodeVerifier(
            test_code="assert add(2, 3) == 5\nassert add(-1, 1) == 0",
            timeout=5,
        )

        mock_client = MockOpenAIClient(
            responses=[
                # Round 1 Generator：故意写出减法 bug
                _make_response("```python\ndef add(a: int, b: int) -> int:\n    return a - b\n```"),
                # Round 1 Evaluator：即便 LLM 误判 passed=True，引擎也必须按外部校验一票否决！
                _make_response(
                    json.dumps(
                        {
                            "passed": True,
                            "score": 9,
                            "issues": [],
                            "feedback": "看起来不错",
                        },
                        ensure_ascii=False,
                    )
                ),
                # Round 2 Generator：收到强制否决与 AssertionError 后修复为加法
                _make_response("```python\ndef add(a: int, b: int) -> int:\n    return a + b\n```"),
                # Round 2 Evaluator：验证通过后正式通过
                _make_response(
                    json.dumps(
                        {
                            "passed": True,
                            "score": 10,
                            "issues": [],
                            "feedback": "测试全部通过，实现简洁正确。",
                        },
                        ensure_ascii=False,
                    )
                ),
            ]
        )

        agent = ReflectionAgent(
            model="mock-code-model",
            verifier=verifier,
            client=mock_client,  # type: ignore[arg-type]
            max_rounds=3,
            verbose=False,
        )
        result = agent.run("实现 add(a, b)")

        self.assertTrue(result.passed)
        self.assertEqual(result.rounds_used, 2)
        self.assertEqual(len(result.history), 2)

        # 第 1 轮虽然 LLM 说了 passed=True，但外部校验失败必须被一票否决
        round1 = result.history[0]
        self.assertIsNotNone(round1.verification)
        assert round1.verification is not None
        self.assertFalse(round1.verification.passed)
        self.assertFalse(round1.evaluation.passed)
        self.assertIn("强制否决", round1.evaluation.issues[0])

        # 第 2 轮外部校验与评审双通过
        round2 = result.history[1]
        assert round2.verification is not None
        self.assertTrue(round2.verification.passed)
        self.assertTrue(round2.evaluation.passed)

    def test_max_rounds_circuit_breaker_and_best_attempt(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                # Round 1: 6 分
                _make_response("草稿 v1"),
                _make_response('{"passed": false, "score": 6, "issues": ["太简略"], "feedback": "展开说明"}'),
                # Round 2: 8 分（历史最佳）
                _make_response("草稿 v2（最佳版本）"),
                _make_response('{"passed": false, "score": 8, "issues": ["结尾略长"], "feedback": "精简结尾"}'),
                # Round 3: 反而改坏了，降为 5 分
                _make_response("草稿 v3（改坏版本）"),
                _make_response('{"passed": false, "score": 5, "issues": ["丢失核心要点"], "feedback": "补回核心要点"}'),
            ]
        )

        agent = ReflectionAgent(
            model="mock-model",
            client=mock_client,  # type: ignore[arg-type]
            max_rounds=3,
            verbose=False,
        )
        result = agent.run("写一段总结")

        self.assertFalse(result.passed)
        self.assertEqual(result.rounds_used, 3)
        self.assertEqual(result.final_output, "草稿 v3（改坏版本）")
        self.assertEqual(result.best_output, "草稿 v2（最佳版本）")

        # 验证第 3 轮 Generator 收到了第 1 轮的避坑摘要
        gen_round3_user = mock_client.recorded_requests[4]["messages"][1]["content"]
        self.assertIn("历史轮次避坑摘要", gen_round3_user)
        self.assertIn("第 1 轮", gen_round3_user)

    def test_heterogeneous_models_and_verifier_exception_safety(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                _make_response("初稿内容"),
                _make_response('{"passed": false, "score": 4, "issues": ["异常"], "feedback": "修复"}'),
            ]
        )

        def buggy_verifier(_draft: str) -> VerificationResult:
            raise RuntimeError("verifier crashed")

        agent = ReflectionAgent(
            model="fast-gen-model",
            evaluator_model="strong-eval-model",
            verifier=buggy_verifier,
            client=mock_client,  # type: ignore[arg-type]
            max_rounds=1,
            generator_temperature=0.8,
            evaluator_temperature=0.0,
            verbose=False,
        )
        result = agent.run("测试异构模型")

        self.assertFalse(result.passed)
        self.assertEqual(mock_client.recorded_requests[0]["model"], "fast-gen-model")
        self.assertEqual(mock_client.recorded_requests[0]["temperature"], 0.8)
        self.assertEqual(mock_client.recorded_requests[1]["model"], "strong-eval-model")
        self.assertEqual(mock_client.recorded_requests[1]["temperature"], 0.0)
        assert result.history[0].verification is not None
        self.assertIn("外部校验器执行异常", result.history[0].verification.details)


class TestLLMConfigLoading(unittest.TestCase):
    def test_same_provider_fallback_and_cross_provider_config(self) -> None:
        # 1. 仅配置主模型与同平台 LLM_EVALUATOR_MODEL -> 复用同一 client
        with patch.dict(
            "os.environ",
            {
                "LLM_API_KEY": "main-key",
                "LLM_BASE_URL": "https://provider-a.example/v1",
                "LLM_MODEL": "fast-model",
                "LLM_EVALUATOR_MODEL": "strong-model",
            },
            clear=True,
        ):
            cfg = load_llm_config(load_env=False)
            self.assertEqual(cfg.model, "fast-model")
            self.assertEqual(cfg.evaluator_model, "strong-model")
            self.assertEqual(cfg.evaluator_base_url, "https://provider-a.example/v1")
            self.assertEqual(cfg.evaluator_api_key, "main-key")
            self.assertFalse(cfg.uses_separate_evaluator_client)

        # 2. 跨平台配置（本地生成 + 云端强模型审稿）-> 启用独立 evaluator_client
        with patch.dict(
            "os.environ",
            {
                "LLM_API_KEY": "lm-studio",
                "LLM_BASE_URL": "http://127.0.0.1:1234/v1",
                "LLM_MODEL": "local-fast-model",
                "LLM_EVALUATOR_API_KEY": "cloud-secret",
                "LLM_EVALUATOR_BASE_URL": "https://cloud.example/v1",
                "LLM_EVALUATOR_MODEL": "cloud-strong-model",
            },
            clear=True,
        ):
            cfg = load_llm_config(
                evaluator_model_override="cli-override-model",
                load_env=False,
            )
            self.assertEqual(cfg.model, "local-fast-model")
            self.assertEqual(cfg.evaluator_model, "cli-override-model")
            self.assertEqual(cfg.evaluator_base_url, "https://cloud.example/v1")
            self.assertEqual(cfg.evaluator_api_key, "cloud-secret")
            self.assertTrue(cfg.uses_separate_evaluator_client)


if __name__ == "__main__":
    unittest.main()
