"""可选外部客观校验器（Grounded Reflection），内置安全的 Python 子进程运行校验器。"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from reflection.memory import VerificationResult

Verifier = Callable[[str], VerificationResult]
ConfirmCodeCallback = Callable[[str], bool]

_PYTHON_FENCE_RE = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_GENERIC_FENCE_RE = re.compile(r"```\s*\n(.*?)```", re.DOTALL)


def extract_python_code(text: str) -> str:
    """从 LLM 输出中提取 Python 代码块；若未包裹 Markdown 围栏则返回原文本。"""
    py_match = _PYTHON_FENCE_RE.search(text)
    if py_match:
        return py_match.group(1).strip()

    generic_match = _GENERIC_FENCE_RE.search(text)
    if generic_match:
        return generic_match.group(1).strip()

    return text.strip()


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return f"{text[:max_chars]}\n...（输出过长，已截断后续 {omitted} 个字符）"


def _default_confirm_code(code: str) -> bool:
    """默认终端交互确认回调，在运行模型生成的代码前征得用户同意。"""
    print("\n⚠️ 即将把以下模型生成的 Python 代码放入临时子进程中执行验证：")
    print("-" * 50)
    print(code.rstrip())
    print("-" * 50)
    answer = input("是否允许执行验证？(y/N): ")
    return answer.strip().lower() in {"y", "yes"}


class PythonCodeVerifier:
    """在临时目录独立子进程中校验 Python 代码的语法、可运行性与可选测试断言。"""

    def __init__(
        self,
        *,
        test_code: str = "",
        timeout: int = 10,
        confirm_callback: ConfirmCodeCallback | None = None,
        require_confirmation: bool = False,
        max_output_chars: int = 4000,
    ) -> None:
        if timeout < 1:
            raise ValueError("timeout 必须大于等于 1 秒")

        self.test_code = test_code.strip()
        self.timeout = timeout
        self.max_output_chars = max_output_chars

        if confirm_callback is not None:
            self._confirm: ConfirmCodeCallback | None = confirm_callback
        elif require_confirmation:
            self._confirm = _default_confirm_code
        else:
            self._confirm = None

    def __call__(self, draft: str) -> VerificationResult:
        code = extract_python_code(draft)
        if not code:
            return VerificationResult(
                passed=False,
                details="未从草稿中提取到任何可执行的 Python 代码。",
            )

        # 1. 静态语法检查（无需启动子进程即可精准定位语法错误）
        try:
            ast.parse(code)
        except SyntaxError as exc:
            return VerificationResult(
                passed=False,
                details=f"生成代码存在语法错误（第 {exc.lineno} 行）：{exc.msg}",
            )

        full_source = (
            f"{code}\n\n# --- 外部验证测试 ---\n{self.test_code}\n"
            if self.test_code
            else f"{code}\n"
        )
        if self.test_code:
            try:
                ast.parse(full_source)
            except SyntaxError as exc:
                return VerificationResult(
                    passed=False,
                    details=f"测试代码存在语法错误（第 {exc.lineno} 行）：{exc.msg}",
                )

        # 2. 可选人工确认护栏
        if self._confirm is not None and not self._confirm(full_source):
            return VerificationResult(
                passed=False,
                details="用户拒绝执行待测代码",
            )

        # 3. 临时目录独立子进程执行（绝不在主进程内 exec）
        with tempfile.TemporaryDirectory(prefix="reflection_verify_") as tmp_dir:
            script_path = Path(tmp_dir) / "solution.py"
            script_path.write_text(full_source, encoding="utf-8")

            try:
                completed = subprocess.run(
                    [sys.executable, str(script_path)],
                    cwd=tmp_dir,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                )
            except subprocess.TimeoutExpired:
                return VerificationResult(
                    passed=False,
                    details=f"代码执行超时（超过 {self.timeout} 秒），可能存在死循环或性能问题。",
                )

        parts = [f"退出码：{completed.returncode}"]
        if completed.stdout:
            parts.append(f"stdout:\n{completed.stdout.rstrip()}")
        if completed.stderr:
            parts.append(f"stderr:\n{completed.stderr.rstrip()}")
        if not completed.stdout and not completed.stderr:
            parts.append("（无输出，执行正常结束）")

        return VerificationResult(
            passed=completed.returncode == 0,
            details=_truncate("\n".join(parts), self.max_output_chars),
        )
