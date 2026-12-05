# Plan-and-Execute Agent 最小实现（含隔离上下文 Subagent）

本目录是 **Plan-and-Execute（规划-执行-重规划）** 及经典 **Plan-and-Solve** 策略的现代最小模板：将**战略规划（Planner / Replanner）**与**战术执行（Executor）**彻底解耦，并原生内置两种单步执行器——轻量纯推理 `LLMStepExecutor` 与**上下文隔离的临时 Tool-Calling `SubagentStepExecutor`**。

---

## 目录结构

```text
plan_and_execute/
├── __init__.py    # 导出核心类、数据结构与两种执行器
├── models.py      # StepExecutionOutcome / ExecutionRecord / ReplanDecision / PlanResult 与容错解析
├── prompt.py      # Planner / Executor / Subagent / Replanner / Synthesizer 五套独立提示词
├── executors.py   # StepExecutor 协议 + 纯推理 LLMStepExecutor
├── subagent.py    # 上下文隔离临时 SubagentStepExecutor + 安全工具集（AST 计算器 & 沙箱文件读写）
├── agent.py       # PlanAndExecuteAgent 核心引擎（静态/动态双模式 + 异构模型 + 熔断）
├── main.py        # Click CLI 入口（支持同/跨平台异构规划模型配置）
└── README.md      # 原理流程图、模式对比、异构模型配置指南与自定义扩展示例
```

---

## 完整执行流程图（突出 Subagent 上下文隔离边界）

下面的流程图按 **初始规划 → 主控调度与重规划 → 单步执行（含 Subagent 隔离边界）→ 汇总退出** 四个阶段排布，直观展示为什么 Subagent 的内部工具噪音不会污染主循环：

```mermaid
flowchart TD
    %% ===== 阶段 1：初始规划 =====
    subgraph INIT["1. 初始规划阶段 (Planner)"]
        direction TB
        S0(["输入复杂任务 Goal"]) --> S1["Planner 结合可用能力拆解有序计划 steps = [s1, s2, ...]"]
        S1 --> S2["初始化 remaining_steps 与 past_steps = []"]
    end

    %% ===== 阶段 2：主控调度与重规划 =====
    subgraph MAIN["2. 主控循环：调度与动态重规划 (agent.py)"]
        direction TB
        L1{"remaining_steps 非空 且 已执行步数 < max_executions ?"}
        L2["取出队头步骤 current_step"]
        L3["写入 ExecutionRecord（主循环仅保留本步浓缩结论）"]
        L4{"是否启用动态 Replanner ?"}
        L5["Replanner 复盘进度：输出 continue(调计划) 或 finish(提前收尾)"]
        L6{"Replanner 判定 finish ?"}

        L1 -- "是" --> L2
        L3 --> L4
        L4 -- "否（静态 Plan-and-Solve）" --> L1
        L4 -- "是（动态 Plan-and-Execute）" --> L5
        L5 --> L6
        L6 -- "否（更新 remaining_steps）" --> L1
    end

    %% ===== 阶段 3：单步执行层 =====
    subgraph EXEC["3. 单步执行层 (executors.py / subagent.py)"]
        direction TB
        E0{"选择执行器"}
        E_LLM["LLMStepExecutor：单次 LLM 推理返回本步结果"]

        subgraph SUBBOX["临时 Subagent 隔离上下文（每步新建，用完即弃）"]
            direction TB
            B1["新建独立 messages = [subagent_system, step_brief]"]
            B2{"sub_step <= subagent_max_steps ?"}
            B3["调用 LLM（携带原生 tools Schema）"]
            B4{"包含 tool_calls ?"}
            B5["执行安全工具（calculate / read / write / list）并追加 role='tool'"]
            B6["返回浓缩结论（内部工具轨迹随函数结束丢弃）"]

            B1 --> B2
            B2 -- "是" --> B3
            B3 --> B4
            B4 -- "是" --> B5
            B5 --> B2
            B4 -- "否" --> B6
            B2 -- "否（步数上限收敛）" --> B6
        end

        E0 -- "llm" --> E_LLM
        E0 -- "subagent" --> B1
    end

    %% ===== 阶段 4：汇总与出口 =====
    subgraph EXIT["4. 汇总与出口 (Synthesizer)"]
        direction TB
        X_EARLY(["提前收敛：直接返回 Replanner 给出的 final_answer"])
        X_SYN["Synthesizer 综合 Goal 与全部 past_steps 汇总最终答复"]
        X_DONE(["返回 PlanResult（含初始计划、演进轨迹、Subagent 统计与终稿）"])

        X_SYN --> X_DONE
    end

    %% ===== 阶段间主连线 =====
    S2 --> L1
    L2 --> E0
    E_LLM --> L3
    B6 --> L3
    L6 -- "是（含最终答案）" --> X_EARLY
    L1 -- "否（计划走完或触达熔断）" --> X_SYN

    %% ===== 简洁配色风格 =====
    classDef stage fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef subbox fill:#f0f9ff,stroke:#0284c7,stroke-width:1.2px,stroke-dasharray: 4 3,color:#0c4a6e
    classDef core fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef guard fill:#fffbeb,stroke:#d97706,stroke-width:1.2px,color:#78350f
    classDef finish fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46

    class INIT,MAIN,EXEC,EXIT stage
    class SUBBOX subbox
    class S1,L3,L5,E_LLM,B3,B5,B6,X_SYN core
    class L1,L4,L6,E0,B2,B4 guard
    class X_EARLY,X_DONE finish
```

---

## 模式与执行器速查

| 维度 | 选项 | 说明 |
|---|---|---|
| **规划模式 `--mode`** | `dynamic`（默认） | 现代 **Plan-and-Execute**：每步完成后由 Replanner 动态调整剩余步骤，信息足够时提前收尾 |
| **规划模式 `--mode`** | `static` | 经典 **Plan-and-Solve**：一次性列完计划顺序执行到底，适合学习对比有无 Replanner 的差异 |
| **执行器 `--executor`** | `subagent`（默认） | 每步拉起**独立隔离上下文的临时 Subagent**，支持原生 Tool Calling（默认含安全 AST 计算器 `calculate`；指定 `--workspace` 自动解锁沙箱文件读写） |
| **执行器 `--executor`** | `llm` | 单次 LLM 推理完成当前步骤，零工具开销、最快最省 Token |

---

## 快速启动

确保已在仓库根目录完成 `uv sync` 并配置 `.env`（参考根目录 [README.md](../README.md)）：

### 1. Subagent 执行器 + 工作目录沙箱 + 动态重规划（推荐体验）

```bash
uv run python -m plan_and_execute.main \
  --executor subagent \
  --workspace ./workspace/plan_demo \
  --task "先计算 (128 * 37 + 450) / 2 的精确结果，再在工作目录写一份简短的 report.md 记录计算过程与结果，最后读取确认内容无误"
```

### 2. 纯推理执行器 + 静态 Plan-and-Solve 模式

```bash
uv run python -m plan_and_execute.main \
  --mode static \
  --executor llm \
  --task "比较 SQLite、PostgreSQL 和 Redis 在小型 Agent 记忆存储中的适用场景并给出选型建议"
```

### 3. 使用异构模型（强模型规划 + 快模型 Subagent 执行）

Plan-and-Execute 天然适合**“强模型做战略规划与重规划，快模型/本地模型跑具体 Subagent 步骤”**。请根据两个模型是否处于同一平台，按对应方式配置仓库根目录的 `.env`：

#### 场景 A：同平台双模型（共用同一个 `LLM_BASE_URL` 和 `LLM_API_KEY`）

```dotenv
# 仓库根目录 .env
LLM_API_KEY=<YOUR_API_KEY>
LLM_BASE_URL=<YOUR_API_BASE_URL>

LLM_MODEL=<EXECUTOR_MODEL_ID>         # 待定：替换为较快/低成本的执行与 Subagent 模型 ID
LLM_PLANNER_MODEL=<PLANNER_MODEL_ID>  # 待定：替换为推理更强的规划与重规划模型 ID
```

配置完成后直接运行（也可通过 `--model` / `--planner-model` 命令行参数临时覆盖）：

```bash
uv run python -m plan_and_execute.main \
  --model <EXECUTOR_MODEL_ID> \
  --planner-model <PLANNER_MODEL_ID> \
  --task "规划并撰写一份小型 Python 项目的 CI/CD 落地步骤"
```

#### 场景 B：跨平台混搭（例如：本地快模型跑 Subagent + 云端强模型做规划）

如果执行端与规划端分属不同服务商或地址，请在 `.env` 中为规划端单独配置接口地址和密钥：

```dotenv
# 仓库根目录 .env

# 1. 主模型（Executor / Subagent）配置：例如本地模型服务
LLM_API_KEY=<EXECUTOR_API_KEY>            # 本地服务可填占位符，如 lm-studio
LLM_BASE_URL=<EXECUTOR_BASE_URL>          # 例如 http://<HOST_IP>:1234/v1
LLM_MODEL=<EXECUTOR_MODEL_ID>             # 待定：替换为本地已加载的模型 ID

# 2. 独立规划模型（Planner / Replanner / Synthesizer）配置：例如云端强模型服务
LLM_PLANNER_API_KEY=<PLANNER_API_KEY>     # 云端服务商的真实 API Key
LLM_PLANNER_BASE_URL=<PLANNER_BASE_URL>   # 云端服务的 OpenAI 兼容 Base URL
LLM_PLANNER_MODEL=<PLANNER_MODEL_ID>      # 待定：替换为云端强模型 ID
```

配置完成后程序会自动为规划端创建独立的 `planner_client`，直接运行即可：

```bash
uv run python -m plan_and_execute.main \
  --executor subagent \
  --workspace ./workspace/plan_demo \
  --task "计算 365 * 24 并写入 result.txt 后读取核对"
```

> **提示**：
> - 未填写 `LLM_PLANNER_BASE_URL` / `LLM_PLANNER_API_KEY` 时，程序会自动复用主模型的 `LLM_BASE_URL` 与 `LLM_API_KEY`。
> - 规划端 API Key 建议只写在 `.env` 的 `LLM_PLANNER_API_KEY` 中，不通过命令行参数明文传入；地址可用 `--planner-base-url` 临时覆盖。

---

## 10 行代码接入自定义工具或自定义执行器

`PlanAndExecuteAgent` 通过 `executor` 参数完全解耦执行层——你既可以给 `SubagentStepExecutor` 注册自己的 `SubagentTool`，也可以直接传入任何签名为 `(goal, current_step, past_steps) -> str` 的函数（甚至把外部的 `ReActAgent` 包装成单步执行器）：

```python
import os
from openai import OpenAI
from plan_and_execute import PlanAndExecuteAgent, SubagentStepExecutor, SubagentTool

client = OpenAI(api_key=os.environ["LLM_API_KEY"], base_url=os.getenv("LLM_BASE_URL", "<YOUR_API_BASE_URL>"))
custom_tool = SubagentTool(
    name="word_count",
    description="统计一段文本的字符数",
    func=lambda text: f"{len(text)} 个字符",
    parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
)
subagent = SubagentStepExecutor(client=client, model=os.getenv("LLM_MODEL", "<EXECUTOR_MODEL_ID>"), tools=[custom_tool])
agent = PlanAndExecuteAgent(model=os.getenv("LLM_MODEL", "<EXECUTOR_MODEL_ID>"), client=client, executor=subagent)
print(agent.run("先写一句不超过 30 字的标语，再用工具统计它的准确字数并给出结论"))
```
