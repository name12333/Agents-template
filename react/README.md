# ReAct Agent 最小实现（原生 Tool Calling 版）

本目录是 **ReAct（Reasoning + Acting）** 策略的现代最小模板：通过 OpenAI 兼容接口的原生 Tool Calling 驱动「思考 → 行动 → 观察」闭环，将核心引擎 `ReActAgent` 与具体工具彻底解耦，并默认附带一套安全化的本地 Coding 三件套（读文件、写文件、执行终端命令）作为演示。

---

## 目录结构

```text
react/
├── __init__.py   # 导出核心接口
├── agent.py      # ReActAgent 引擎（与具体工具完全解耦）
├── tools.py      # ToolRegistry（自动生成 JSON Schema）+ 安全化 Coding 三件套
├── prompt.py     # ReAct 系统提示词与环境上下文渲染
├── main.py       # Click 命令行入口与 .env 配置加载
└── README.md     # 原理流程图与使用指南
```

---

## 完整执行流程图

下面的流程图按 **初始化 → 推理决策 → 工具执行与安全护栏 → 收尾退出** 四个阶段组织，完整展示了代码中的主循环、安全校验与异常自纠错链路：

```mermaid
flowchart TD
    %% ===== 阶段 1：初始化 =====
    subgraph INIT["1. 初始化阶段 (main.py / tools.py / prompt.py)"]
        direction TB
        S0(["启动任务：输入 Workspace 与 User Task"]) --> S1["加载 .env 配置（API Key / Base URL / Model）"]
        S1 --> S2["ToolRegistry 注册工具并自动生成 JSON Schema"]
        S2 --> S3["渲染系统提示词并初始化 messages = [system, user]"]
    end

    %% ===== 阶段 2：ReAct 主循环 =====
    subgraph LOOP["2. ReAct 推理与决策阶段 (agent.py)"]
        direction TB
        L1{"step <= max_steps ?"}
        L2["调用 LLM：chat.completions.create(messages, tools)"]
        L3["输出思考过程（reasoning / content）并回写 assistant 消息"]
        L4{"模型是否返回 tool_calls ?"}

        L1 -- "是（进入本轮推理）" --> L2
        L2 --> L3
        L3 --> L4
    end

    %% ===== 阶段 3：工具调度与安全护栏 =====
    subgraph ACT["3. 行动、护栏与观察阶段 (agent.py / tools.py)"]
        direction TB
        T1["遍历每个 tool_call：json.loads 解析参数"]
        T2{"JSON 合法且工具已注册 ?"}
        T3{"工具标记 requires_confirmation ?"}
        T4{"confirm_callback 人工确认 ?"}
        T5["执行工具函数（路径沙箱 / cwd / timeout / 异常捕获 / 输出截断）"]
        T_ERR["生成错误提示（供模型下一轮自纠错）"]
        T_DENY["生成拒绝提示：用户拒绝执行该操作"]
        T6["将 Observation 以 role='tool' + tool_call_id 追加到 messages"]

        T1 --> T2
        T2 -- "否" --> T_ERR
        T2 -- "是" --> T3
        T3 -- "否（如 read/write）" --> T5
        T3 -- "是（如终端命令）" --> T4
        T4 -- "同意 (y)" --> T5
        T4 -- "拒绝 (N)" --> T_DENY
        T_ERR --> T6
        T_DENY --> T6
        T5 --> T6
    end

    %% ===== 阶段 4：退出出口 =====
    subgraph EXIT["4. 终止出口"]
        direction TB
        E_OK(["任务完成：返回 message.content 作为 Final Answer"])
        E_MAX(["触发熔断：返回已达到最大步数限制提示"])
    end

    %% ===== 阶段间主连线 =====
    S3 --> L1
    L1 -- "否（防止死循环）" --> E_MAX
    L4 -- "否（无需再调用工具）" --> E_OK
    L4 -- "是（执行本轮工具调用）" --> T1
    T6 -- "携带最新 Observation 进入 step + 1" --> L1

    %% ===== 简洁配色风格 =====
    classDef stage fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef core fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef guard fill:#fffbeb,stroke:#d97706,stroke-width:1.2px,color:#78350f
    classDef finish fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46
    classDef stop fill:#fef2f2,stroke:#ef4444,stroke-width:1.2px,color:#7f1d1d

    class INIT,LOOP,ACT,EXIT stage
    class L2,L3,T5,T6 core
    class L1,L4,T2,T3,T4 guard
    class E_OK finish
    class E_MAX,T_ERR,T_DENY stop
```

---

## 相比传统“手搓 XML ReAct”的升级点

| 对比维度 | 早期手搓 XML ReAct | 本模板（现代原生 Tool Calling） |
|---|---|---|
| **工具调用协议** | Prompt 约束输出 `<thought>/<action>` + 70 行正则状态机解析 | OpenAI 原生 `tools` Schema + 结构化 `tool_calls` + `role: "tool"` |
| **参数转义与健壮性** | 代码中出现引号、括号、`\n` 极易解析崩溃或写坏源码 | 标准 JSON 反序列化，原样写入文件，零转义破坏 |
| **并行多工具调用** | 单轮只能正则匹配一个 `<action>` | 原生遍历 `message.tool_calls`，天然支持单轮多调用 |
| **模型与供应商解耦** | 硬编码 OpenRouter 与即将退役的 `openai/gpt-4o` | `.env` 统一管理 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` |
| **安全与工程护栏** | 无限 `while True`、无路径边界、命令成功时丢弃 `stdout` | `max_steps` 熔断、工作目录路径沙箱、完整返回 `stdout/stderr` 与超时控制 |

---

## 快速启动

确保已在仓库根目录完成 `uv sync` 并配置 `.env`（参考根目录 [README.md](../README.md)）：

```bash
# 方式 1：交互式输入任务（目录不存在会自动创建）
uv run python -m react.main ./workspace/snake

# 方式 2：命令行直接传入任务，并自定义模型和最大步数
uv run python -m react.main ./workspace/demo \
  --task "写一个计算斐波那契数列的 fib.py 并运行测试前 10 项" \
  --model openrouter/auto \
  --max-steps 15
```

---

## 10 行代码接入你自己的工具

由于 `ReActAgent` 与默认 Coding 工具完全解耦，你可以直接复用引擎来构建任意领域的 Agent：

```python
import os
from react import ReActAgent, ToolRegistry, render_system_prompt

registry = ToolRegistry()

@registry.register
def calculate(expression: str) -> str:
    """计算简单四则运算表达式。"""
    return str(eval(expression, {"__builtins__": {}}, {}))

agent = ReActAgent(
    tools=registry,
    model=os.getenv("LLM_MODEL", "openrouter/auto"),
    system_prompt=render_system_prompt(),
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1"),
)
print(agent.run("帮我算一下 (125 * 8 + 40) / 4 等于多少"))
```
