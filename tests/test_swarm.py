"""Swarm / Handoff 去中心化多 Agent 交接网络的本地单元测试（Mock LLM，无需网络与 API Key）。"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from typing import Any

from swarm import SwarmAgent, SwarmRunner, create_demo_support_swarm


def _make_tool_call(call_id: str, name: str, arguments: str) -> Any:
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _make_response(content: str = "", tool_calls: list[Any] | None = None) -> Any:
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class MockOpenAIClient:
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


class TestSwarmHandoffNetwork(unittest.TestCase):
    def test_handoff_permission_isolation_and_multi_turn_session(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                # === 用户第 1 轮（入口 triage）===
                # 1a: triage 试图越权调用 create_refund -> 应被权限隔离拦截！
                _make_response(
                    tool_calls=[
                        _make_tool_call(
                            "tc_denied",
                            "create_refund",
                            '{"order_id": "ORD-1002", "reason": "买错了"}',
                        )
                    ]
                ),
                # 1b: triage 收到权限提示后，合规调用 transfer_to_billing 交接给 billing
                _make_response(
                    tool_calls=[
                        _make_tool_call(
                            "tc_handoff_1",
                            "transfer_to_billing",
                            '{"reason": "用户需要查询 ORD-1002 并退款"}',
                        )
                    ]
                ),
                # 1c: billing 接手后调用自己专属的 lookup_order 和 create_refund
                _make_response(
                    tool_calls=[
                        _make_tool_call("tc_lookup", "lookup_order", '{"order_id": "ORD-1002"}'),
                        _make_tool_call(
                            "tc_refund",
                            "create_refund",
                            '{"order_id": "ORD-1002", "reason": "买错了"}',
                        ),
                    ]
                ),
                # 1d: billing 直接回复用户
                _make_response(content="已核实订单 ORD-1002 尚未发货，已为你提交全额退款！"),
                # === 用户第 2 轮（此时直接由持麦专家 billing 接听）===
                # 2a: billing 识别到技术故障问题，直接转交给 tech_support
                _make_response(
                    tool_calls=[
                        _make_tool_call(
                            "tc_handoff_2",
                            "transfer_to_tech_support",
                            '{"reason": "用户咨询支付接口 503 故障"}',
                        )
                    ]
                ),
                # 2b: tech_support 接手后调用专属 check_service_status
                _make_response(
                    tool_calls=[
                        _make_tool_call(
                            "tc_status", "check_service_status", '{"service": "payment"}'
                        )
                    ]
                ),
                # 2c: tech_support 直接回复用户
                _make_response(content="支付网关目前偶发 503 抖动，运维正在切换备用通道。"),
            ]
        )

        runner = SwarmRunner(
            agents=create_demo_support_swarm(),
            entry_agent="triage",
            model="mock-swarm",
            client=mock_client,  # type: ignore[arg-type]
            verbose=False,
        )

        # 第 1 轮对话
        res1 = runner.run_turn("帮我查一下订单 ORD-1002 并退款")
        self.assertEqual(res1.final_agent, "billing")
        self.assertEqual(runner.active_agent.name, "billing")
        self.assertEqual(len(res1.handoffs), 1)
        self.assertEqual((res1.handoffs[0].from_agent, res1.handoffs[0].to_agent), ("triage", "billing"))
        self.assertEqual(res1.tool_calls_used, ["lookup_order", "create_refund"])
        self.assertIn("全额退款", str(res1))

        # 验证第 1a 步权限拦截提示写入历史
        denied_msg = next(m for m in runner.history if m.get("tool_call_id") == "tc_denied")
        self.assertIn("无权调用", denied_msg["content"])

        # 验证切换专家后顶部 system prompt 与工具列表真实发生切换
        triage_req = mock_client.recorded_requests[0]
        billing_req = mock_client.recorded_requests[2]
        self.assertIn("前台分诊专员", triage_req["messages"][0]["content"])
        self.assertIn("订单与售后专家", billing_req["messages"][0]["content"])
        triage_tool_names = {t["function"]["name"] for t in triage_req["tools"]}
        billing_tool_names = {t["function"]["name"] for t in billing_req["tools"]}
        self.assertEqual(triage_tool_names, {"transfer_to_billing", "transfer_to_tech_support"})
        self.assertIn("create_refund", billing_tool_names)

        # 第 2 轮对话：直接从 billing 开始，无需重新经过 triage
        res2 = runner.run_turn("你们支付接口为什么报 503？")
        self.assertEqual(res2.final_agent, "tech_support")
        self.assertEqual((res2.handoffs[0].from_agent, res2.handoffs[0].to_agent), ("billing", "tech_support"))
        self.assertEqual(res2.tool_calls_used, ["check_service_status"])
        self.assertIn("503", res2.response)

        # reset 后回到入口专家并清空历史
        runner.reset()
        self.assertEqual(runner.active_agent.name, "triage")
        self.assertEqual(runner.history, [])

    def test_max_handoffs_ping_pong_circuit_breaker(self) -> None:
        agent_a = SwarmAgent(
            name="agent_a",
            description="专家 A",
            instructions="你是 A",
            handoff_targets=["agent_b"],
        )
        agent_b = SwarmAgent(
            name="agent_b",
            description="专家 B",
            instructions="你是 B",
            handoff_targets=["agent_a"],
        )

        mock_client = MockOpenAIClient(
            responses=[
                # 交接 1：A -> B（允许）
                _make_response(
                    tool_calls=[_make_tool_call("h1", "transfer_to_agent_b", '{"reason": "转B"}')]
                ),
                # 交接 2：B -> A（触达 max_handoffs=1 熔断，拒绝再交接！）
                _make_response(
                    tool_calls=[_make_tool_call("h2", "transfer_to_agent_a", '{"reason": "踢回A"}')]
                ),
                # B 看到熔断提示后自己直接回复
                _make_response(content="抱歉，由我（B）直接为你处理。"),
            ]
        )

        runner = SwarmRunner(
            agents=[agent_a, agent_b],
            entry_agent="agent_a",
            model="mock-swarm",
            client=mock_client,  # type: ignore[arg-type]
            max_handoffs=1,
            verbose=False,
        )
        res = runner.run_turn("测试防踢皮球")
        self.assertEqual(res.final_agent, "agent_b")
        self.assertEqual(len(res.handoffs), 1)
        self.assertIn("直接为你处理", res.response)

        h2_obs = next(m for m in runner.history if m.get("tool_call_id") == "h2")
        self.assertIn("防踢皮球熔断", h2_obs["content"])

    def test_invalid_handoff_target_validation(self) -> None:
        bad_agent = SwarmAgent(
            name="solo",
            description="孤立专家",
            instructions="你是 solo",
            handoff_targets=["non_existent"],
        )
        with self.assertRaises(ValueError):
            SwarmRunner(
                agents=[bad_agent],
                entry_agent="solo",
                model="mock",
                client=MockOpenAIClient([]),  # type: ignore[arg-type]
            )


if __name__ == "__main__":
    unittest.main()
