"""受限有状态 Python REPL 沙箱：AST 白名单门禁 + 跨轮变量持久化 + 超时中断 + 人工确认。"""

from __future__ import annotations

import ast
import builtins
import contextlib
import io
import signal
import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

ConfirmCodeCallback = Callable[[str], bool]

ALLOWED_MODULES: frozenset[str] = frozenset(
    {
        "collections",
        "csv",
        "datetime",
        "decimal",
        "functools",
        "io",
        "itertools",
        "json",
        "math",
        "random",
        "re",
        "statistics",
    }
)

BANNED_NAMES: frozenset[str] = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "dir",
        "eval",
        "exec",
        "getattr",
        "globals",
        "help",
        "input",
        "locals",
        "memoryview",
        "object",
        "open",
        "setattr",
        "type",
        "vars",
    }
)


class SandboxSecurityError(ValueError):
    """AST 安全检查未通过时抛出的异常。"""


class SandboxTimeoutError(TimeoutError):
    """沙箱代码执行超时时抛出的异常。"""


@dataclass(frozen=True)
class ExecutionOutput:
    """单次沙箱执行的结构化结果。"""

    success: bool
    code: str
    stdout: str = ""
    result_repr: str = ""
    error: str = ""
    variables: list[str] = field(default_factory=list)

    def format_observation(self, max_chars: int = 4000) -> str:
        """格式化为回传给 LLM 的清晰观测文本。"""
        parts: list[str] = []
        if self.success:
            if self.stdout:
                parts.append(f"stdout:\n{self.stdout.rstrip()}")
            if self.result_repr:
                parts.append(f"最后表达式结果:\n{self.result_repr}")
            if not parts:
                parts.append("代码执行成功（无输出）。")
        else:
            if self.stdout:
                parts.append(f"stdout（出错前输出）:\n{self.stdout.rstrip()}")
            parts.append(f"执行失败:\n{self.error}")

        if self.variables:
            parts.append(f"当前持久变量：{', '.join(self.variables)}")

        text = "\n\n".join(parts)
        if len(text) > max_chars:
            omitted = len(text) - max_chars
            return f"{text[:max_chars]}\n...（输出过长，已截断后续 {omitted} 个字符）"
        return text


def validate_code_ast(
    code: str,
    allowed_modules: frozenset[str] = ALLOWED_MODULES,
) -> ast.Module:
    """在执行前遍历 AST 树进行静态安全校验，拦截危险导入、内建函数与 dunder 属性逃逸。"""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise SandboxSecurityError(f"语法错误（第 {exc.lineno} 行）：{exc.msg}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod not in allowed_modules:
                    raise SandboxSecurityError(
                        f"禁止导入模块 '{alias.name}'（仅允许：{', '.join(sorted(allowed_modules))}）"
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 or not node.module:
                raise SandboxSecurityError("禁止使用相对导入")
            root_mod = node.module.split(".")[0]
            if root_mod not in allowed_modules:
                raise SandboxSecurityError(
                    f"禁止从模块 '{node.module}' 导入（仅允许：{', '.join(sorted(allowed_modules))}）"
                )
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                raise SandboxSecurityError(f"禁止访问双下划线内部属性：'{node.attr}'")
        elif isinstance(node, ast.Name):
            if node.id in BANNED_NAMES or node.id.startswith("__"):
                raise SandboxSecurityError(f"禁止引用受限标识符：'{node.id}'")

    return tree


def _default_confirm_code(code: str) -> bool:
    print("\n⚠️ CodeAct 即将执行以下 Python 代码：")
    print("-" * 50)
    print(code.rstrip())
    print("-" * 50)
    answer = input("是否允许在受限沙箱中执行？(y/N): ")
    return answer.strip().lower() in {"y", "yes"}


def _build_safe_builtins(allowed_modules: frozenset[str]) -> dict[str, Any]:
    """构造最小安全内建函数字典与白名单 __import__。"""

    def _safe_import(
        name: str,
        globals_dict: Any = None,
        locals_dict: Any = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        if level != 0:
            raise SandboxSecurityError("禁止相对导入")
        root_mod = name.split(".")[0]
        if root_mod not in allowed_modules:
            raise SandboxSecurityError(f"禁止导入模块 '{name}'")
        return builtins.__import__(name, globals_dict, locals_dict, fromlist, level)

    return {
        "__import__": _safe_import,
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "divmod": divmod,
        "enumerate": enumerate,
        "filter": filter,
        "float": float,
        "frozenset": frozenset,
        "int": int,
        "isinstance": isinstance,
        "len": len,
        "list": list,
        "map": map,
        "max": max,
        "min": min,
        "pow": pow,
        "print": print,
        "range": range,
        "repr": repr,
        "reversed": reversed,
        "round": round,
        "set": set,
        "slice": slice,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "zip": zip,
        # 常见安全异常类型，便于模型编写 try/except
        "Exception": Exception,
        "IndexError": IndexError,
        "KeyError": KeyError,
        "RuntimeError": RuntimeError,
        "TypeError": TypeError,
        "ValueError": ValueError,
        "ZeroDivisionError": ZeroDivisionError,
    }


@contextlib.contextmanager
def _execution_timeout(seconds: int):
    """在 Unix 主线程内启用 SIGALRM 超时中断，防止死循环卡死。"""
    use_alarm = (
        seconds > 0
        and hasattr(signal, "SIGALRM")
        and threading.current_thread() is threading.main_thread()
    )
    if not use_alarm:
        yield
        return

    def _handle_timeout(_signum: int, _frame: Any) -> None:
        raise SandboxTimeoutError(f"代码执行超时（超过 {seconds} 秒）")

    previous_handler = signal.getsignal(signal.SIGALRM)
    signal.signal(signal.SIGALRM, _handle_timeout)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_handler)


class StatefulPythonSandbox:
    """跨轮次持久保存变量的受限 Python 执行沙箱（类似轻量安全版 Jupyter REPL）。"""

    def __init__(
        self,
        injected_tools: dict[str, Callable[..., Any]] | None = None,
        *,
        allowed_modules: frozenset[str] = ALLOWED_MODULES,
        timeout: int = 5,
        confirm_callback: ConfirmCodeCallback | None = None,
        require_confirmation: bool = False,
    ) -> None:
        if timeout < 1:
            raise ValueError("timeout 必须大于等于 1 秒")

        self.allowed_modules = allowed_modules
        self.timeout = timeout
        self.injected_tools: dict[str, Callable[..., Any]] = dict(injected_tools or {})

        if confirm_callback is not None:
            self._confirm: ConfirmCodeCallback | None = confirm_callback
        elif require_confirmation:
            self._confirm = _default_confirm_code
        else:
            self._confirm = None

        self.namespace: dict[str, Any] = {
            "__builtins__": _build_safe_builtins(self.allowed_modules),
            **self.injected_tools,
        }
        self._initial_keys: frozenset[str] = frozenset(self.namespace.keys())

    @property
    def user_variables(self) -> list[str]:
        """返回模型在多轮执行中创建的用户变量名列表（不含内建与注入函数）。"""
        return sorted(
            key
            for key in self.namespace
            if key not in self._initial_keys and not key.startswith("_")
        )

    def execute(self, code: str) -> ExecutionOutput:
        """校验 AST 后在持久命名空间中执行代码，捕获 stdout 与末行表达式结果。"""
        stripped = code.strip()
        if not stripped:
            return ExecutionOutput(
                success=False,
                code=code,
                error="代码内容不能为空。",
                variables=self.user_variables,
            )

        try:
            tree = validate_code_ast(stripped, self.allowed_modules)
        except SandboxSecurityError as exc:
            return ExecutionOutput(
                success=False,
                code=stripped,
                error=f"安全校验拦截：{exc}",
                variables=self.user_variables,
            )

        if self._confirm is not None and not self._confirm(stripped):
            return ExecutionOutput(
                success=False,
                code=stripped,
                error="用户拒绝执行该段代码。",
                variables=self.user_variables,
            )

        stdout_buf = io.StringIO()
        result_repr = ""

        try:
            with contextlib.redirect_stdout(stdout_buf), _execution_timeout(
                self.timeout
            ):
                if tree.body and isinstance(tree.body[-1], ast.Expr):
                    prefix_module = ast.Module(body=tree.body[:-1], type_ignores=[])
                    last_expr = ast.Expression(body=tree.body[-1].value)
                    ast.fix_missing_locations(prefix_module)
                    ast.fix_missing_locations(last_expr)

                    if prefix_module.body:
                        exec(
                            compile(prefix_module, "<code_act>", "exec"),
                            self.namespace,
                        )
                    last_val = eval(
                        compile(last_expr, "<code_act>", "eval"),
                        self.namespace,
                    )
                    if last_val is not None:
                        result_repr = repr(last_val)
                else:
                    exec(compile(tree, "<code_act>", "exec"), self.namespace)
        except SandboxTimeoutError as exc:
            return ExecutionOutput(
                success=False,
                code=stripped,
                stdout=stdout_buf.getvalue(),
                error=str(exc),
                variables=self.user_variables,
            )
        except Exception:
            tb_lines = traceback.format_exc().strip().splitlines()
            concise_error = "\n".join(tb_lines[-6:])
            return ExecutionOutput(
                success=False,
                code=stripped,
                stdout=stdout_buf.getvalue(),
                error=concise_error,
                variables=self.user_variables,
            )

        return ExecutionOutput(
            success=True,
            code=stripped,
            stdout=stdout_buf.getvalue(),
            result_repr=result_repr,
            variables=self.user_variables,
        )
