"""Plan-and-Execute（含 Subagent 执行器）的本地单元测试（Mock LLM，无需网络与 API Key）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from plan_and_execute import (
    ExecutionRecord,
    PlanAndExecuteAgent,
    SubagentStepExecutor,
    build_default_subagent_tools,
    parse_plan_steps,
    parse_replan_decision,
    safe_calculate,
)
from plan_and_execute.main import load_llm_config


def _make_tool_call(call_id: str, name: str, arguments: str) -> Any:
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _make_response(
    content: str | None = "",
    tool_calls: list[Any] | None = None,
    reasoning_content: str | None = None,
) -> Any:
    msg = SimpleNamespace(
        content=content,
        tool_calls=tool_calls or [],
        reasoning_content=reasoning_content,
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class MockOpenAIClient:
    """按预设响应序列返回的极简 Mock OpenAI 客户端。"""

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


class TestParsingAndSubagentTools(unittest.TestCase):
    def test_parse_plan_steps_json_and_numbered_fallback(self) -> None:
        # 1. 标准 JSON 对象
        steps1 = parse_plan_steps('{"steps": ["步骤A", "步骤B", "步骤C"]}', max_steps=2)
        self.assertEqual(steps1, ["步骤A", "步骤B"])

        # 2. Markdown 代码块包裹的 JSON 数组
        steps2 = parse_plan_steps('规划如下：\n```json\n["查资料", "写总结"]\n```')
        self.assertEqual(steps2, ["查资料", "写总结"])

        # 3. 弱模型纯文本编号列表兜底
        steps3 = parse_plan_steps("1. 明确需求\n2. 拆解模块\n步骤3：编写单测")
        self.assertEqual(steps3, ["明确需求", "拆解模块", "编写单测"])

    def test_parse_replan_decision_continue_finish_and_fallback(self) -> None:
        # 1. continue 并改写剩余步骤
        d1 = parse_replan_decision(
            '{"action": "continue", "reason": "精简步骤", "remaining_steps": ["收尾验证"]}',
            fallback_remaining=["旧步骤1", "旧步骤2"],
        )
        self.assertEqual(d1.action, "continue")
        self.assertEqual(d1.remaining_steps, ["收尾验证"])

        # 2. finish 提前收敛
        d2 = parse_replan_decision(
            '```json\n{"action": "finish", "reason": "已足够", "final_answer": "最终结论"}\n```',
            fallback_remaining=["冗余步骤"],
        )
        self.assertEqual(d2.action, "finish")
        self.assertEqual(d2.remaining_steps, [])
        self.assertEqual(d2.final_answer, "最终结论")

        # 3. 非 JSON 损坏响应时安全保留原剩余计划
        d3 = parse_replan_decision("继续执行吧", fallback_remaining=["原步骤A", "原步骤B"])
        self.assertEqual(d3.action, "continue")
        self.assertEqual(d3.remaining_steps, ["原步骤A", "原步骤B"])

    def test_safe_calculate_and_workspace_sandbox(self) -> None:
        # AST 计算器正常运算与白名单函数
        self.assertEqual(safe_calculate("(128 * 37 + 450) / 2"), "2593.0")
        self.assertEqual(safe_calculate("max(10, abs(-25))"), "25")

        # 拒绝任意代码注入与超大幂运算
        with self.assertRaises(ValueError):
            safe_calculate("__import__('os').system('echo hacked')")
        with self.assertRaises(ValueError):
            safe_calculate("2 ** 5000")

        # 工作目录文件工具与路径越界拦截
        with tempfile.TemporaryDirectory() as tmp:
            tools = {t.name: t for t in build_default_subagent_tools(tmp)}
            self.assertEqual(
                set(tools.keys()),
                {"calculate", "list_files", "read_file", "write_to_file"},
            )

            write_res = tools["write_to_file"].execute(
                {"file_path": "notes/result.txt", "content": "line1\\nliteral"}
            )
            self.assertIn("写入成功", write_res)
            self.assertEqual(
                tools["read_file"].execute({"file_path": "notes/result.txt"}),
                "line1\\nliteral",
            )
            self.assertIn("notes/", tools["list_files"].execute({}))

            # 越界访问必须被阻止
            escape_res = tools["write_to_file"].execute(
                {"file_path": "../outside.txt", "content": "bad"}
            )
            self.assertIn("路径越界", escape_res)
            abs_escape = tools["read_file"].execute({"file_path": "/etc/passwd"})
            self.assertIn("路径越界", abs_escape)


class TestSubagentAndPlanAndExecuteLoop(unittest.TestCase):
    def test_subagent_step_executor_context_isolation_and_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tools = build_default_subagent_tools(tmp)
            mock_client = MockOpenAIClient(
                responses=[
                    # 步骤 1 的 Subagent：调用 calculate -> 汇总返回
                    _make_response(
                        content="用计算器算一下",
                        tool_calls=[
                            _make_tool_call(
                                "tc_calc",
                                "calculate",
                                json.dumps({"expression": "12 * 15"}),
                            )
                        ],
                    ),
                    _make_response(content="计算完成，12 * 15 = 180。"),
                    # 步骤 2 的 Subagent：调用 write_to_file + read_file -> 汇总返回
                    _make_response(
                        tool_calls=[
                            _make_tool_call(
                                "tc_write",
                                "write_to_file",
                                json.dumps({"file_path": "out.txt", "content": "180"}),
                            ),
                            _make_tool_call(
                                "tc_read",
                                "read_file",
                                json.dumps({"file_path": "out.txt"}),
                            ),
                        ]
                    ),
                    _make_response(content="已写入 out.txt 并读取确认内容为 180。"),
                ]
            )

            subagent = SubagentStepExecutor(
                client=mock_client,  # type: ignore[arg-type]
                model="mock-subagent",
                tools=tools,
                max_steps=4,
                verbose=False,
            )

            # 执行步骤 1
            out1 = subagent("计算并保存结果", "计算 12 * 15", [])
            self.assertEqual(out1.executor_type, "subagent")
            self.assertEqual(out1.sub_steps, 2)
            self.assertEqual(out1.tool_calls_used, ["calculate"])
            self.assertIn("180", out1.output)

            # 执行步骤 2（传入步骤 1 浓缩摘要）
            past = [ExecutionRecord(step_index=1, step="计算 12 * 15", output=out1.output)]
            out2 = subagent("计算并保存结果", "将结果写入 out.txt 并核对", past)
            self.assertEqual(out2.tool_calls_used, ["write_to_file", "read_file"])
            self.assertEqual((Path(tmp) / "out.txt").read_text(encoding="utf-8"), "180")

            # 核心验证：步骤 2 首次请求时是全新隔离上下文（只有 system + user，不含步骤 1 的 role="tool" 记录）
            step2_first_req_msgs = mock_client.recorded_requests[2]["messages"]
            self.assertEqual([m["role"] for m in step2_first_req_msgs], ["system", "user"])
            self.assertNotIn("tc_calc", json.dumps(step2_first_req_msgs))

    def test_subagent_max_steps_graceful_summary(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                _make_response(
                    tool_calls=[
                        _make_tool_call("c1", "calculate", '{"expression": "1 + 1"}')
                    ]
                ),
                _make_response(
                    tool_calls=[
                        _make_tool_call("c2", "calculate", '{"expression": "2 + 2"}')
                    ]
                ),
                # 触发内部步数上限后的无工具收敛总结
                _make_response(content="已完成两次计算，分别为 2 和 4。"),
            ]
        )
        subagent = SubagentStepExecutor(
            client=mock_client,  # type: ignore[arg-type]
            model="mock-subagent",
            max_steps=2,
            verbose=False,
        )
        outcome = subagent("算术任务", "反复验算", [])
        self.assertEqual(outcome.sub_steps, 2)
        self.assertEqual(outcome.tool_calls_used, ["calculate", "calculate"])
        self.assertIn("2 和 4", outcome.output)
        # 收敛总结请求不应再携带 tools 参数
        self.assertNotIn("tools", mock_client.recorded_requests[2])

    def test_static_and_dynamic_plan_with_subagent_end_to_end(self) -> None:
        # 1. 静态 Plan-and-Solve（不调用 Replanner）
        static_client = MockOpenAIClient(
            responses=[
                _make_response('{"steps": ["步骤一", "步骤二"]}'),  # Planner
                _make_response("步骤一结果"),                       # Executor 1
                _make_response("步骤二结果"),                       # Executor 2
                _make_response("静态最终汇总答案"),                 # Synthesizer
            ]
        )
        static_agent = PlanAndExecuteAgent(
            model="mock-model",
            client=static_client,  # type: ignore[arg-type]
            enable_replan=False,
            verbose=False,
        )
        static_res = static_agent.run("静态目标")
        self.assertTrue(static_res.completed)
        self.assertEqual(static_res.steps_executed, 2)
        self.assertEqual(str(static_res), "静态最终汇总答案")
        self.assertEqual(len(static_client.recorded_requests), 4)

        # 2. 动态 Plan-and-Execute + 隔离 Subagent（改写计划 + 提前 finish 收敛）
        planner_client = MockOpenAIClient(
            responses=[
                # Planner 初始拆出 3 步
                _make_response('{"steps": ["计算 6*7", "冗余中间步", "写结论"]}'),
                # 第 1 步后的 Replanner：发现第 2 步冗余，改写剩余计划为 1 步
                _make_response(
                    '{"action": "continue", "reason": "跳过冗余步骤", "remaining_steps": ["验证并写结论"]}'
                ),
                # 第 2 步后的 Replanner：直接判定 finish 提前收敛（跳过 Synthesizer）
                _make_response(
                    '{"action": "finish", "reason": "结果已完整", "final_answer": "最终答案是 42。"}'
                ),
            ]
        )
        subagent_client = MockOpenAIClient(
            responses=[
                # Step 1 Subagent 调工具 calculate
                _make_response(
                    tool_calls=[_make_tool_call("t1", "calculate", '{"expression": "6 * 7"}')]
                ),
                _make_response("6*7 等于 42。"),
                # Step 2 Subagent 直接总结
                _make_response("已复核 42 正确无误。"),
            ]
        )
        subagent = SubagentStepExecutor(
            client=subagent_client,  # type: ignore[arg-type]
            model="fast-subagent",
            verbose=False,
        )
        dynamic_agent = PlanAndExecuteAgent(
            model="fast-subagent",
            planner_model="strong-planner",
            executor=subagent,
            client=subagent_client,  # type: ignore[arg-type]
            planner_client=planner_client,  # type: ignore[arg-type]
            enable_replan=True,
            verbose=False,
        )
        dyn_res = dynamic_agent.run("算 6*7 并给出结论")

        self.assertTrue(dyn_res.completed)
        self.assertEqual(dyn_res.steps_executed, 2)
        self.assertEqual(dyn_res.final_answer, "最终答案是 42。")
        self.assertEqual(
            dyn_res.plan_history,
            [["计算 6*7", "冗余中间步", "写结论"], ["验证并写结论"]],
        )
        self.assertEqual(dyn_res.past_steps[0].tool_calls_used, ["calculate"])
        # 验证 Planner 知道 Subagent 工具能力，且 Replanner 没被 Subagent 内部 tool_call_id 污染
        self.assertIn("calculate", planner_client.recorded_requests[0]["messages"][1]["content"])
        self.assertNotIn("t1", json.dumps(planner_client.recorded_requests[1]["messages"]))
        self.assertEqual(planner_client.recorded_requests[0]["model"], "strong-planner")
        self.assertEqual(subagent_client.recorded_requests[0]["model"], "fast-subagent")

    def test_max_executions_circuit_breaker(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                _make_response('{"steps": ["步1"]}'),  # Planner
                _make_response("完成步1"),             # Exec 1
                _make_response('{"action": "continue", "remaining_steps": ["步2"]}'),
                _make_response("完成步2"),             # Exec 2
                _make_response('{"action": "continue", "remaining_steps": ["步3"]}'),
                # 触达 max_executions=2 熔断 -> Synthesizer
                _make_response("已执行前 2 步，第 3 步因步数上限未执行。"),
            ]
        )
        agent = PlanAndExecuteAgent(
            model="mock-model",
            client=mock_client,  # type: ignore[arg-type]
            enable_replan=True,
            max_executions=2,
            verbose=False,
        )
        res = agent.run("不断膨胀的任务")
        self.assertFalse(res.completed)
        self.assertEqual(res.steps_executed, 2)
        self.assertIn("步数上限", res.final_answer)

    def test_custom_step_executor_and_load_llm_config(self) -> None:
        # 1. 验证最简 lambda 自定义 StepExecutor 直接返回 str 也能无缝接入
        planner_client = MockOpenAIClient(
            responses=[
                _make_response('{"steps": ["查版本"]}'),
                _make_response("最终版本为 v1.0"),
            ]
        )
        agent = PlanAndExecuteAgent(
            model="unused",
            planner_client=planner_client,  # type: ignore[arg-type]
            client=planner_client,  # type: ignore[arg-type]
            executor=lambda _goal, step, _past: f"已执行[{step}]: v1.0",
            enable_replan=False,
            verbose=False,
        )
        res = agent.run("检查版本")
        self.assertEqual(res.past_steps[0].output, "已执行[查版本]: v1.0")
        self.assertEqual(res.final_answer, "最终版本为 v1.0")

        # 2. 验证同平台与跨平台 load_llm_config
        with patch.dict(
            "os.environ",
            {
                "LLM_API_KEY": "main-key",
                "LLM_BASE_URL": "https://gateway.example/v1",
                "LLM_MODEL": "fast-exec",
                "LLM_PLANNER_MODEL": "strong-plan",
            },
            clear=True,
        ):
            cfg_same = load_llm_config(load_env=False)
            self.assertEqual(cfg_same.model, "fast-exec")
            self.assertEqual(cfg_same.planner_model, "strong-plan")
            self.assertFalse(cfg_same.uses_separate_planner_client)

        with patch.dict(
            "os.environ",
            {
                "LLM_API_KEY": "lm-studio",
                "LLM_BASE_URL": "http://127.0.0.1:1234/v1",
                "LLM_MODEL": "local-subagent",
                "LLM_PLANNER_API_KEY": "cloud-key",
                "LLM_PLANNER_BASE_URL": "https://cloud.example/v1",
                "LLM_PLANNER_MODEL": "cloud-planner",
            },
            clear=True,
        ):
            cfg_cross = load_llm_config(
                planner_model_override="cli-planner",
                load_env=False,
            )
            self.assertEqual(cfg_cross.model, "local-subagent")
            self.assertEqual(cfg_cross.planner_model, "cli-planner")
            self.assertEqual(cfg_cross.planner_base_url, "https://cloud.example/v1")
            self.assertEqual(cfg_cross.planner_api_key, "cloud-key")
            self.assertTrue(cfg_cross.uses_separate_planner_client)


if __name__ == "__main__":
    unittest.main()
