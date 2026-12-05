"""CodeAct Agent 与受限有状态 Python 沙箱的本地单元测试（Mock LLM，无需网络与 API Key）。"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from typing import Any

from code_act import (
    CodeActAgent,
    StatefulPythonSandbox,
    create_demo_tools,
)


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


class TestStatefulPythonSandbox(unittest.TestCase):
    def test_stateful_variables_stdout_and_last_expr(self) -> None:
        sandbox = StatefulPythonSandbox(injected_tools=create_demo_tools())

        # 第 1 轮：加载数据并存入持久变量
        out1 = sandbox.execute("orders = get_orders()\nlen(orders)")
        self.assertTrue(out1.success)
        self.assertEqual(out1.result_repr, "20")
        self.assertIn("orders", out1.variables)

        # 第 2 轮：直接复用第 1 轮持久变量做过滤聚合 + import 白名单模块
        out2 = sandbox.execute(
            "import collections\n"
            "totals = collections.Counter()\n"
            "for o in orders:\n"
            "    if o['status'] == 'paid' and o['amount'] > 500:\n"
            "        totals[o['city']] += o['amount']\n"
            "top3 = totals.most_common(3)\n"
            "print(top3)"
        )
        self.assertTrue(out2.success)
        self.assertIn("上海", out2.stdout)
        self.assertIn("top3", out2.variables)

    def test_ast_security_blocks_dangerous_code_timeout_and_denial(self) -> None:
        sandbox = StatefulPythonSandbox(timeout=1)

        # 1. 禁止危险模块导入（os / subprocess / pathlib）
        r_os = sandbox.execute("import os\nos.listdir('.')")
        self.assertFalse(r_os.success)
        self.assertIn("安全校验拦截", r_os.error)

        r_sub = sandbox.execute("from subprocess import run")
        self.assertFalse(r_sub.success)
        self.assertIn("安全校验拦截", r_sub.error)

        # 2. 禁止 open / eval / exec 与 dunder 属性逃逸
        r_open = sandbox.execute("open('/etc/passwd').read()")
        self.assertFalse(r_open.success)
        self.assertIn("安全校验拦截", r_open.error)

        r_dunder = sandbox.execute("().__class__.__base__.__subclasses__()")
        self.assertFalse(r_dunder.success)
        self.assertIn("双下划线", r_dunder.error)

        # 3. 死循环超时保护
        r_timeout = sandbox.execute("while True:\n    pass")
        self.assertFalse(r_timeout.success)
        self.assertIn("超时", r_timeout.error)

        # 4. 人工确认拒绝不执行代码
        denied_box = StatefulPythonSandbox(confirm_callback=lambda _code: False)
        r_denied = denied_box.execute("x = 123")
        self.assertFalse(r_denied.success)
        self.assertIn("拒绝执行", r_denied.error)
        self.assertNotIn("x", denied_box.user_variables)


class TestCodeActAgentLoop(unittest.TestCase):
    def test_multi_turn_stateful_codeact_and_self_correction(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                # Step 1: 故意尝试 import os 触发安全拦截
                _make_response(
                    content="先试试系统模块",
                    tool_calls=[
                        _make_tool_call(
                            "c1",
                            "execute_python",
                            json.dumps({"code": "import os\nprint(1)"}),
                        )
                    ],
                ),
                # Step 2: 收到拦截反馈后自纠错，改用预置函数 get_weather 循环查 3 城并存变量
                _make_response(
                    content="改用沙箱内置 get_weather 查询",
                    tool_calls=[
                        _make_tool_call(
                            "c2",
                            "execute_python",
                            json.dumps(
                                {
                                    "code": (
                                        "temps = {c: get_weather(c)['temp'] "
                                        "for c in ['北京', '上海', '深圳']}\n"
                                        "print(temps)"
                                    )
                                }
                            ),
                        )
                    ],
                ),
                # Step 3: 跨轮复用持久变量 temps 算温差
                _make_response(
                    tool_calls=[
                        _make_tool_call(
                            "c3",
                            "execute_python",
                            json.dumps({"code": "diff = max(temps.values()) - min(temps.values())\ndiff"}),
                        )
                    ]
                ),
                # Step 4: 收尾回答
                _make_response(content="三城最高温为深圳 30℃，最低温为北京 18℃，温差 12℃。"),
            ]
        )

        agent = CodeActAgent(
            model="mock-codeact",
            tools=create_demo_tools(),
            client=mock_client,  # type: ignore[arg-type]
            max_steps=6,
            verbose=False,
        )
        result = agent.run("查询北京、上海、深圳的气温并计算最大温差")

        self.assertEqual(result.steps_used, 4)
        self.assertEqual(len(result.executions), 3)
        self.assertFalse(result.executions[0].success)
        self.assertTrue(result.executions[1].success)
        self.assertTrue(result.executions[2].success)
        self.assertEqual(result.executions[2].result_repr, "12")
        self.assertIn("temps", result.variables)
        self.assertIn("diff", result.variables)
        self.assertIn("温差 12℃", str(result))

    def test_max_steps_circuit_breaker(self) -> None:
        mock_client = MockOpenAIClient(
            responses=[
                _make_response(
                    tool_calls=[_make_tool_call("c1", "execute_python", '{"code": "x = 1"}')]
                ),
                _make_response(
                    tool_calls=[_make_tool_call("c2", "execute_python", '{"code": "x += 1"}')]
                ),
            ]
        )
        agent = CodeActAgent(
            model="mock-codeact",
            client=mock_client,  # type: ignore[arg-type]
            max_steps=2,
            verbose=False,
        )
        result = agent.run("无限计算")
        self.assertIn("最大推理步数限制（2 步）", result.final_answer)
        self.assertEqual(agent.sandbox.namespace["x"], 2)


if __name__ == "__main__":
    unittest.main()
