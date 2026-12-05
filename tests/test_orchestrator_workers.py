"""Orchestrator-Workers 多 Agent 并发编排的本地单元测试（Mock LLM，无需网络与 API Key）。"""

from __future__ import annotations

import json
import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from orchestrator_workers import (
    OrchestratorWorkersAgent,
    WorkerSpec,
    create_default_review_team,
    parse_orchestration_plan,
)
from orchestrator_workers.main import load_llm_config


def _make_response(content: str) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


class ThreadSafeMockClient:
    """线程安全的 Mock OpenAI 客户端，支持按回调路由不同 Worker 响应并模拟单路异常。"""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self.recorded_requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create),
        )

    def _create(self, **kwargs: Any) -> Any:
        snapshot = json.loads(json.dumps(kwargs, ensure_ascii=False))
        with self._lock:
            self.recorded_requests.append(snapshot)
        return self._handler(snapshot)


class TestOrchestrationParsingAndConfig(unittest.TestCase):
    def test_parse_orchestration_plan_variants_and_fallback(self) -> None:
        valid = ["architect", "security"]

        # 1. 正常 JSON + 未知专家名自动回退到首个有效专家
        plan1 = parse_orchestration_plan(
            json.dumps(
                {
                    "reasoning": "按架构与安全拆分",
                    "subtasks": [
                        {"id": "t1", "worker": "architect", "title": "架构", "brief": "画架构"},
                        {"id": "t2", "worker": "unknown_role", "title": "其他", "brief": "补充"},
                        {"id": "t3", "worker": "security", "title": "超上限被截断", "brief": "忽略"},
                    ],
                },
                ensure_ascii=False,
            ),
            valid_workers=valid,
            max_subtasks=2,
            fallback_task="总任务",
        )
        self.assertEqual(len(plan1.subtasks), 2)
        self.assertEqual(plan1.subtasks[0].worker, "architect")
        self.assertEqual(plan1.subtasks[1].worker, "architect")  # 回退默认专家

        # 2. 非法 JSON 降级为单子任务
        plan2 = parse_orchestration_plan(
            "不是 JSON",
            valid_workers=valid,
            max_subtasks=3,
            fallback_task="兜底任务",
        )
        self.assertEqual(len(plan2.subtasks), 1)
        self.assertEqual(plan2.subtasks[0].brief, "兜底任务")

    def test_load_llm_config_same_and_cross_provider(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "LLM_API_KEY": "shared-key",
                "LLM_BASE_URL": "https://gateway.example/v1",
                "LLM_MODEL": "fast-worker",
                "LLM_ORCHESTRATOR_MODEL": "strong-boss",
            },
            clear=True,
        ):
            cfg_same = load_llm_config(load_env=False)
            self.assertEqual(cfg_same.model, "fast-worker")
            self.assertEqual(cfg_same.orchestrator_model, "strong-boss")
            self.assertFalse(cfg_same.uses_separate_orchestrator_client)

        with patch.dict(
            "os.environ",
            {
                "LLM_API_KEY": "lm-studio",
                "LLM_BASE_URL": "http://127.0.0.1:1234/v1",
                "LLM_MODEL": "local-worker",
                "LLM_ORCHESTRATOR_API_KEY": "cloud-key",
                "LLM_ORCHESTRATOR_BASE_URL": "https://cloud.example/v1",
                "LLM_ORCHESTRATOR_MODEL": "cloud-boss",
            },
            clear=True,
        ):
            cfg_cross = load_llm_config(
                orchestrator_model_override="cli-boss",
                load_env=False,
            )
            self.assertEqual(cfg_cross.orchestrator_model, "cli-boss")
            self.assertEqual(cfg_cross.orchestrator_base_url, "https://cloud.example/v1")
            self.assertTrue(cfg_cross.uses_separate_orchestrator_client)


class TestOrchestratorWorkersExecution(unittest.TestCase):
    def test_concurrent_dispatch_fault_isolation_and_heterogeneous_models(self) -> None:
        orchestrator_calls = {"count": 0}

        def orchestrator_handler(_req: dict[str, Any]) -> Any:
            orchestrator_calls["count"] += 1
            if orchestrator_calls["count"] == 1:
                # 阶段 1：拆成 3 个并行子任务，其中 security 路将会模拟报错
                return _make_response(
                    json.dumps(
                        {
                            "reasoning": "从架构、安全与性能三路并行设计短链系统",
                            "subtasks": [
                                {"id": "t1", "worker": "architect", "title": "核心架构", "brief": "设计短链发号器与存储"},
                                {"id": "t2", "worker": "security", "title": "安全防刷", "brief": "分析恶意跳转风险"},
                                {"id": "t3", "worker": "performance_cost", "title": "容量估算", "brief": "估算 QPS 与缓存"},
                            ],
                        },
                        ensure_ascii=False,
                    )
                )
            # 阶段 3：Synthesizer 汇总
            return _make_response("综合短链系统方案（含架构与容量，并标注安全评审待补跑）。")

        active_threads: set[int] = set()
        lock = threading.Lock()

        def worker_handler(req: dict[str, Any]) -> Any:
            sys_prompt = req["messages"][0]["content"]
            with lock:
                active_threads.add(threading.get_ident())
            time.sleep(0.05)  # 短暂模拟并发 I/O
            if "安全审计专家" in sys_prompt:
                raise RuntimeError("模拟安全专家网络超时")
            if "系统架构专家" in sys_prompt:
                return _make_response("采用 Base62 + Redis + MySQL 架构。")
            return _make_response("峰值 3000 QPS，单机 Redis 即可承压。")

        orch_client = ThreadSafeMockClient(orchestrator_handler)
        worker_client = ThreadSafeMockClient(worker_handler)

        agent = OrchestratorWorkersAgent(
            model="fast-worker-model",
            orchestrator_model="strong-orchestrator-model",
            workers=create_default_review_team(),
            client=worker_client,  # type: ignore[arg-type]
            orchestrator_client=orch_client,  # type: ignore[arg-type]
            max_subtasks=4,
            max_concurrency=3,
            verbose=False,
        )

        result = agent.run("设计一个高可用短链系统")

        # 校验结果顺序、单路异常隔离与异构模型分离
        self.assertEqual(len(result.worker_results), 3)
        self.assertEqual([r.task_id for r in result.worker_results], ["t1", "t2", "t3"])
        self.assertTrue(result.worker_results[0].success)
        self.assertFalse(result.worker_results[1].success)
        self.assertIn("模拟安全专家网络超时", result.worker_results[1].error)
        self.assertTrue(result.worker_results[2].success)

        # 验证确实使用多线程并发执行（至少 2 个不同线程）
        self.assertGreaterEqual(len(active_threads), 2)

        # 验证主管端与 Worker 端模型严格分离，且 Synthesizer 看到了失败标记
        self.assertEqual(orch_client.recorded_requests[0]["model"], "strong-orchestrator-model")
        self.assertEqual(orch_client.recorded_requests[1]["model"], "strong-orchestrator-model")
        for w_req in worker_client.recorded_requests:
            self.assertEqual(w_req["model"], "fast-worker-model")

        synth_prompt = orch_client.recorded_requests[1]["messages"][1]["content"]
        self.assertIn("执行失败", synth_prompt)
        self.assertIn("Base62", synth_prompt)
        self.assertIn("综合短链系统方案", str(result))

    def test_worker_level_model_override(self) -> None:
        worker_specs = [
            WorkerSpec(
                name="specialist",
                role="专职专家",
                description="专用模型测试",
                system_prompt="你是专家",
                model="custom-specialist-model",
            )
        ]
        calls = {"n": 0}

        def handler(_req: dict[str, Any]) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                return _make_response(
                    '{"subtasks": [{"id": "t1", "worker": "specialist", "title": "测试", "brief": "干活"}]}'
                )
            if calls["n"] == 2:
                return _make_response("专家交付")
            return _make_response("最终汇总")

        client = ThreadSafeMockClient(handler)
        agent = OrchestratorWorkersAgent(
            model="default-model",
            workers=worker_specs,
            client=client,  # type: ignore[arg-type]
            verbose=False,
        )
        res = agent.run("测试专属模型")
        self.assertEqual(res.final_answer, "最终汇总")
        self.assertEqual(client.recorded_requests[1]["model"], "custom-specialist-model")

    def test_worker_error_includes_http_response_body_details(self) -> None:
        class FakeBadRequestError(Exception):
            def __init__(self) -> None:
                super().__init__("Error code: 400")
                self.body = None
                self.response = SimpleNamespace(
                    text='{"error": "Context length exceeded for concurrent slot"}'
                )

        spec = WorkerSpec(
            name="architect",
            role="架构专家",
            description="架构",
            system_prompt="你是架构专家",
        )
        calls = {"n": 0}

        def handler(_req: dict[str, Any]) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                return _make_response(
                    '{"subtasks": [{"id": "t1", "worker": "architect", "title": "架构", "brief": "干活"}]}'
                )
            if calls["n"] == 2:
                raise FakeBadRequestError()
            return _make_response("已记录失败详情")

        client = ThreadSafeMockClient(handler)
        agent = OrchestratorWorkersAgent(
            model="mock-model",
            workers=[spec],
            client=client,  # type: ignore[arg-type]
            verbose=False,
        )
        res = agent.run("测试 400 正文提取")
        self.assertFalse(res.worker_results[0].success)
        self.assertIn("Error code: 400", res.worker_results[0].error)
        self.assertIn("Context length exceeded for concurrent slot", res.worker_results[0].error)


if __name__ == "__main__":
    unittest.main()
