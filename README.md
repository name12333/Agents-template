# Agents-template

常见 **单 Agent** 与 **多 Agent** 策略的最小、现代、可复用实现集合（零重型框架依赖，纯 Python 3.12 + OpenAI 兼容原生 Tool Calling）。

---

## 策略目录

### 一、单 Agent 策略（4 种）

| 策略 | 目录 | 核心特点 | 文档 |
|---|---|---|---|
| **ReAct** | `react/` | 原生 Tool Calling 循环、引擎与工具解耦、路径沙箱、HITL 确认、步数熔断 | [react/README.md](./react/README.md) |
| **Reflection** | `reflection/` | Generator/Evaluator 上下文隔离、结构化评审、可选外部校验器一票否决、同/跨平台异构模型 | [reflection/README.md](./reflection/README.md) |
| **Plan-and-Execute** | `plan_and_execute/` | 静态/动态重规划双模式、隔离上下文临时 Subagent 执行器、安全工具集、同/跨平台异构规划模型 | [plan_and_execute/README.md](./plan_and_execute/README.md) |
| **CodeAct** | `code_act/` | 有状态受限 Python REPL（AST 安全门禁 + 跨轮变量持久化 + 业务函数直接注入 + 超时与确认） | [code_act/README.md](./code_act/README.md) |

### 二、多 Agent 策略（2 种核心范式）

| 策略 | 目录 | 核心特点 | 文档 |
|---|---|---|---|
| **Orchestrator-Workers** | `orchestrator_workers/` | 中心化主管动态拆单、`ThreadPoolExecutor` 并发派发异构专职 Workers、单路容错、跨平台主管模型 | [orchestrator_workers/README.md](./orchestrator_workers/README.md) |
| **Swarm / Handoff** | `swarm/` | 去中心化专家网络、原生 `transfer_to_*` 无缝交接话筒、工具权限隔离、多轮持续对话、防踢皮球熔断 | [swarm/README.md](./swarm/README.md) |

---

## 六种 Agent 策略的关系与选型指南

这 6 种策略并非彼此替代，而是从**单 Agent 能力维度**到**多 Agent 协作拓扑**的自然演进与正交组合：

### 1. 单 Agent 四大策略横向对比

| 对比维度 | ReAct | CodeAct | Reflection | Plan-and-Execute |
|---|---|---|---|---|
| **核心解决的问题** | 信息不全，需边试边调工具 | 批量循环/聚合/复杂逻辑，JSON 工具太碎 | 产出质量不够高、易漏边界或有 Bug | 长程多阶段任务易迷路跑偏 |
| **控制视角** | 战术层（JSON 工具单步探索） | 战术层（以 Python 代码作为统一行动） | 质检层（生成 → 验证/审校 → 返工） | 战略层（先列清单 → 逐步执行 → 动态重规划） |
| **典型场景** | 文件编辑、常规工具交互、排错 | 订单/表格分析、批量 API 聚合统计 | 文案润色、翻译、代码生成 + 单测自修复 | 多阶段方案制定、带隔离 Subagent 的长任务 |

### 2. 多 Agent 两大核心哲学对比

| 对比维度 | Orchestrator-Workers（中心化） | Swarm / Handoff（去中心化） |
|---|---|---|
| **协作拓扑** | 星型扇出 / 扇入（1 主管 ⇄ N 专职工人） | 网状动态交接（专家 A → 专家 B → 专家 C） |
| **谁跟用户对话** | **主管统一对用户负责**，工人幕后并发干活 | **当前持麦专家直接与用户多轮互动** |
| **核心优势** | 动态分治、并发提速、多维度视角汇总兜底 | 无“传话筒”延迟、多业务岗位自然切换、权限严格隔离 |
| **典型场景** | Deep Research、系统架构多维度评审、跨模块改造 | 多环节客服（分诊/订单退款/技术支持）、个人多领域助理 |

### 3. 全景演进与组合关系图

```mermaid
flowchart TD
    subgraph SINGLE["单 Agent 核心积木（解决单个智能体的探索、计算、规划与质检）"]
        direction TB
        PE["战略层：Plan-and-Execute（统筹规划 + 动态重规划）"]
        TACT_R["战术层 A：ReAct（JSON Tool Calling 常规交互）"]
        TACT_C["战术层 B：CodeAct（有状态 Python REPL 批量聚合）"]
        REF["质检层：Reflection（外部测试验证 + 强模型审校返工）"]

        PE -- "派发单步（隔离 Subagent）" --> TACT_R
        PE -- "派发数据/批处理子步" --> TACT_C
        TACT_R -- "关键交付前质检" --> REF
        TACT_C -- "关键交付前质检" --> REF
    end

    subgraph MULTI["多 Agent 协作范式（当单上下文装不下 / 需并发提速 / 需角色与权限隔离）"]
        direction LR
        ORCH["中心化：Orchestrator-Workers（后台并发分治 + 统一汇总）"]
        SWARM["去中心化：Swarm / Handoff（一线专家无缝移交话筒）"]
    end

    PE -. "步骤可并行 + 需多专职团队" .-> ORCH
    TACT_R -. "多轮对话跨岗位切换 + 严格权限隔离" .-> SWARM

    classDef grp fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef single fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef multi fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46

    class SINGLE,MULTI grp
    class PE,TACT_R,TACT_C,REF single
    class ORCH,SWARM multi
```

### 4. 实战选型 5 条速查法则

1. **常规工具交互、步骤不可预知** → 用 **ReAct**。
2. **批量查询循环、数据过滤分组排序、精确计算** → 用 **CodeAct**（一轮代码顶十轮 JSON）。
3. **目标明确、有清晰标准或单测，追求高质量零 Bug** → 用 **Reflection**。
4. **复杂长链路任务、步骤有前后强依赖** → 用 **Plan-and-Execute**（子步骤需调工具时开 `--executor subagent`）。
5. **需要多 Agent 协同**：
   - 大任务后台**拆了并行干再合体** → 用 **Orchestrator-Workers**；
   - 多轮对话中用户诉求**在多个专业岗位间来回切换** → 用 **Swarm / Handoff**。

---

## 环境初始化

本项目使用 [uv](https://docs.astral.sh/uv/) 在仓库根目录统一管理 Python 3.12 环境与依赖，6 个策略模板共享同一套虚拟环境和 `.env` 配置（各策略代码之间零耦合，单目录可独立拷贝复用）。

```bash
# 1. 安装依赖并创建 .venv
uv sync

# 2. 复制环境变量模板并填入你自己的 API 配置
cp .env.example .env
```

编辑 `.env`（支持 OpenRouter / OpenAI / DeepSeek / 本地 LM Studio 等任意 OpenAI 兼容接口；各策略的异构双模型配置见 [.env.example](./.env.example)）：

```dotenv
LLM_API_KEY=<YOUR_API_KEY>
LLM_BASE_URL=<YOUR_API_BASE_URL>
LLM_MODEL=<YOUR_MODEL_ID>
```

---

## 快速运行

```bash
# 1. ReAct：本地 Coding 工具循环
uv run python -m react.main ./workspace/demo \
  --task "创建一个 hello.py 输出 Hello ReAct 并运行验证"

# 2. Reflection：代码生成 + 子进程真实测试反思（--mode text 为纯文本自反思）
uv run python -m reflection.main --mode code \
  --task "实现 is_prime(n: int) -> bool 并处理 <=1 的边界" \
  --test-code "assert not is_prime(1); assert is_prime(2); assert is_prime(97)"

# 3. Plan-and-Execute：动态重规划 + 隔离上下文 Subagent（--mode static 为静态 Plan-and-Solve）
uv run python -m plan_and_execute.main \
  --executor subagent \
  --workspace ./workspace/plan_demo \
  --task "先计算 (128 * 37 + 450) / 2，再在工作目录写一份 report.md 并读取确认"

# 4. CodeAct：有状态受限 Python REPL 批量订单聚合分析
uv run python -m code_act.main \
  --task "调用 get_orders() 筛选状态为 paid 且金额大于 500 的订单，按城市求和并输出前 3 名"

# 5. Orchestrator-Workers：4 人技术评审专家团并发拆单与汇总
uv run python -m orchestrator_workers.main \
  --task "设计一个支持日活 10 万用户的短链生成与跳转系统，给出架构、安全、成本与落地计划"

# 6. Swarm / Handoff：多轮持续对话体验专家无缝交接（加 --task 可单轮运行）
uv run python -m swarm.main
```

---

## 运行测试

全部 6 套策略的单元测试均基于 Python 标准库 `unittest` 与 Mock LLM 客户端，无需 API Key 即可本地一键回归：

```bash
uv run python -m unittest discover -s tests -v
```
