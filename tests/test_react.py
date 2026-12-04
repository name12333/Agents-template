"""ReAct Agent 最小实现的本地单元测试（使用 Mock LLM，无需网络与 API Key）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from react import ReActAgent, ToolRegistry, create_coding_tools, render_system_prompt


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
        # 深拷贝消息快照，便于断言每轮发出的历史上下文
        self.recorded_requests.append(json.loads(json.dumps(kwargs, ensure_ascii=False)))
        if not self._responses:
            raise AssertionError("MockOpenAIClient 的预设响应已耗尽")
        return self._responses.pop(0)


class TestToolRegistryAndCodingTools(unittest.TestCase):
    def test_schema_generation_from_type_hints(self) -> None:
        registry = ToolRegistry()

        @registry.register
        def sample_tool(
            query: str,
            limit: int = 5,
            tags: list[str] | None = None,
            strict: bool = False,
        ) -> str:
            """示例检索工具。"""
            return f"{query}:{limit}:{tags}:{strict}"

        schemas = registry.to_openai_tools()
        self.assertEqual(len(schemas), 1)

        fn = schemas[0]["function"]
        self.assertEqual(fn["name"], "sample_tool")
        self.assertEqual(fn["description"], "示例检索工具。")

        params = fn["parameters"]
        self.assertEqual(params["required"], ["query"])
        self.assertEqual(params["properties"]["query"]["type"], "string")
        self.assertEqual(params["properties"]["limit"]["type"], "integer")
        self.assertEqual(params["properties"]["limit"]["default"], 5)
        self.assertEqual(params["properties"]["tags"]["type"], "array")
        self.assertEqual(params["properties"]["tags"]["items"]["type"], "string")
        self.assertEqual(params["properties"]["strict"]["type"], "boolean")

    def test_coding_tools_path_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = create_coding_tools(tmp)

            # 相对路径与工作目录内绝对路径均允许
            ok_rel = registry.execute(
                "write_to_file", {"file_path": "inside.txt", "content": "ok"}
            )
            self.assertIn("写入成功", ok_rel)

            abs_inside = str(Path(tmp) / "abs_inside.txt")
            ok_abs = registry.execute(
                "write_to_file", {"file_path": abs_inside, "content": "ok2"}
            )
            self.assertIn("写入成功", ok_abs)

            # 相对路径穿越与工作目录外绝对路径必须拒绝
            err_rel = registry.execute(
                "write_to_file", {"file_path": "../escape.txt", "content": "bad"}
            )
            self.assertIn("路径越界", err_rel)

            err_abs = registry.execute("read_file", {"file_path": "/etc/passwd"})
            self.assertIn("路径越界", err_abs)

    def test_write_and_read_preserves_literal_escapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = create_coding_tools(tmp)
            source_code = 'def greet():\n    print("hello\\nworld")\n'

            write_res = registry.execute(
                "write_to_file",
                {"file_path": "nested/pkg/demo.py", "content": source_code},
            )
            self.assertIn("写入成功", write_res)

            read_res = registry.execute("read_file", {"file_path": "nested/pkg/demo.py"})
            self.assertEqual(read_res, source_code)

    def test_run_terminal_command_returns_stdout_and_handles_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = create_coding_tools(tmp)

            ok_res = registry.execute(
                "run_terminal_command",
                {"command": f'"{sys.executable}" -c "print(\'hello_react\')"'},
            )
            self.assertIn("退出码：0", ok_res)
            self.assertIn("hello_react", ok_res)

            fail_res = registry.execute(
                "run_terminal_command",
                {
                    "command": (
                        f'"{sys.executable}" -c '
                        '"import sys; print(\'boom\', file=sys.stderr); sys.exit(2)"'
                    )
                },
            )
            self.assertIn("退出码：2", fail_res)
            self.assertIn("boom", fail_res)

            timeout_res = registry.execute(
                "run_terminal_command",
                {
                    "command": f'"{sys.executable}" -c "import time; time.sleep(3)"',
                    "timeout": 1,
                },
            )
            self.assertIn("命令执行超时", timeout_res)


class TestReActAgentLoop(unittest.TestCase):
    def test_multi_step_loop_and_self_correction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = create_coding_tools(tmp)
            mock_client = MockOpenAIClient(
                responses=[
                    # Step 1: 故意返回非法 JSON 参数，验证引擎不崩溃并反馈错误供模型自纠错
                    _make_response(
                        content="先尝试写入文件",
                        tool_calls=[
                            _make_tool_call("call_1", "write_to_file", "{bad json")
                        ],
                    ),
                    # Step 2: 模型根据错误观察自我修正，并发起写入 + 读取两个并行调用
                    _make_response(
                        content="上次 JSON 格式有误，现在修正参数并验证",
                        tool_calls=[
                            _make_tool_call(
                                "call_2",
                                "write_to_file",
                                json.dumps({"file_path": "a.txt", "content": "42"}),
                            ),
                            _make_tool_call(
                                "call_3",
                                "read_file",
                                json.dumps({"file_path": "a.txt"}),
                            ),
                        ],
                    ),
                    # Step 3: 输出最终答案
                    _make_response(content="文件 a.txt 已写入，内容为 42。"),
                ]
            )

            agent = ReActAgent(
                tools=registry,
                model="mock-model",
                system_prompt=render_system_prompt(tmp),
                client=mock_client,  # type: ignore[arg-type]
                max_steps=5,
                verbose=False,
            )

            answer = agent.run("写一个 a.txt 内容为 42 并确认")
            self.assertEqual(answer, "文件 a.txt 已写入，内容为 42。")
            self.assertEqual(len(mock_client.recorded_requests), 3)

            # 校验 tool_call_id 与 role='tool' 严格配对
            tool_messages = [m for m in agent.last_messages if m["role"] == "tool"]
            self.assertEqual(
                [m["tool_call_id"] for m in tool_messages],
                ["call_1", "call_2", "call_3"],
            )
            self.assertIn("JSON 解析失败", tool_messages[0]["content"])
            self.assertIn("写入成功", tool_messages[1]["content"])
            self.assertEqual(tool_messages[2]["content"], "42")

    def test_confirmation_denied_feeds_observation_without_execution(self) -> None:
        executed = False
        registry = ToolRegistry()

        @registry.register(requires_confirmation=True)
        def dangerous_op(target: str) -> str:
            """危险操作。"""
            nonlocal executed
            executed = True
            return f"deleted {target}"

        mock_client = MockOpenAIClient(
            responses=[
                _make_response(
                    tool_calls=[
                        _make_tool_call(
                            "call_danger",
                            "dangerous_op",
                            json.dumps({"target": "prod"}),
                        )
                    ]
                ),
                _make_response(content="好的，已尊重你的决定，未执行该危险操作。"),
            ]
        )

        agent = ReActAgent(
            tools=registry,
            model="mock-model",
            system_prompt=render_system_prompt(),
            client=mock_client,  # type: ignore[arg-type]
            confirm_callback=lambda _name, _args: False,
            verbose=False,
        )

        answer = agent.run("删除 prod")
        self.assertFalse(executed)
        self.assertIn("未执行", answer)

        tool_messages = [m for m in agent.last_messages if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(tool_messages[0]["tool_call_id"], "call_danger")
        self.assertEqual(tool_messages[0]["content"], "用户拒绝执行该操作")

    def test_max_steps_circuit_breaker(self) -> None:
        registry = ToolRegistry()

        @registry.register
        def ping() -> str:
            """返回 pong。"""
            return "pong"

        endless_responses = [
            _make_response(tool_calls=[_make_tool_call(f"c_{i}", "ping", "{}")])
            for i in range(5)
        ]
        mock_client = MockOpenAIClient(responses=endless_responses)

        agent = ReActAgent(
            tools=registry,
            model="mock-model",
            system_prompt=render_system_prompt(),
            client=mock_client,  # type: ignore[arg-type]
            max_steps=3,
            verbose=False,
        )

        answer = agent.run("一直 ping")
        self.assertIn("最大推理步数限制（3 步）", answer)
        self.assertEqual(len(mock_client.recorded_requests), 3)


if __name__ == "__main__":
    unittest.main()
