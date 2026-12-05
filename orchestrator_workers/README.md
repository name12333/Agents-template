# Orchestrator-Workers 多 Agent 最小实现（中心化并发编排）

本目录是 **Orchestrator-Workers（主管-工人）** 中心化多 Agent 策略的现代最小模板，对标 Anthropic Cookbook `orchestrator_workers` 架构并增强为**真正并发派发 + 单路异常隔离 + 异构专职团队 + 跨平台异构主管模型**。

---

## 目录结构

```text
orchestrator_workers/
├── __init__.py   # 导出核心类、数据结构与默认专家团
├── models.py     # WorkerSpec / SubTask / WorkerResult / OrchestratorResult 与容错拆单解析
├── prompt.py     # 主管拆单、专家自包含任务书与汇总验收三套独立提示词
├── worker.py     # SpecialistWorker（独立上下文/计时/异常隔离）与内置 4 人评审团
├── agent.py      # OrchestratorWorkersAgent 核心引擎（ThreadPoolExecutor 并发调度）
├── main.py       # Click CLI 入口（支持同/跨平台异构主管配置）
└── README.md     # 并发流程图、策略对比、异构模型配置指南与自定义团队示例
```

---

## 完整执行流程图（星型扇出 / 扇入并发结构）

```mermaid
flowchart TD
    %% ===== 阶段 1：动态拆单 =====
    subgraph PLAN["1. 中心化动态拆单 (Orchestrator)"]
        direction TB
        S0(["输入复杂大任务 Task"]) --> S1["Orchestrator 审视任务与已注册 WorkerSpec 团队能力"]
        S1 --> S2["输出 JSON 拆单计划：若干互不重叠的自包含 SubTask"]
    end

    %% ===== 阶段 2：并发执行 =====
    subgraph POOL["2. 线程池并发分治执行 (ThreadPoolExecutor)"]
        direction LR
        W1["Worker 1（独立上下文 + 专属人设）"]
        W2["Worker 2（独立上下文 + 专属人设）"]
        W3["Worker N（独立上下文 + 单路异常隔离）"]
    end

    %% ===== 阶段 3：验收汇总 =====
    subgraph SYN["3. 统一验收与汇总 (Synthesizer)"]
        direction TB
        M1["按原顺序收齐全部 WorkerResult（含成功产出与失败标记）"]
        M2["Synthesizer 消解重复与冲突，如实标注失败维度"]
        M3(["输出统一口径的 OrchestratorResult 最终交付物"])

        M1 --> M2 --> M3
    end

    S2 -- "扇出：并发派发 Brief" --> W1
    S2 -- "扇出：并发派发 Brief" --> W2
    S2 -- "扇出：并发派发 Brief" --> W3
    W1 -- "扇入：返回 WorkerResult" --> M1
    W2 -- "扇入：返回 WorkerResult" --> M1
    W3 -- "扇入：返回 WorkerResult" --> M1

    classDef stage fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef core fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef worker fill:#f0f9ff,stroke:#0284c7,stroke-width:1.2px,color:#0c4a6e
    classDef finish fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46

    class PLAN,POOL,SYN stage
    class S1,S2,M1,M2 core
    class W1,W2,W3 worker
    class M3 finish
```

---

## 与 Plan-and-Execute / Swarm 的核心区别

| 维度 | [plan_and_execute/](../plan_and_execute/README.md) | `orchestrator_workers/`（本目录） | [swarm/](../swarm/README.md) |
|---|---|---|---|
| **拓扑方向** | 纵向串行推进（步 1 → 步 2 → 步 3） | **横向并发分治**（1 主管 ⇄ N 专职工人） | **网状去中心化交接**（专家 A → 专家 B） |
| **谁跟用户对话** | 主循环统一汇总回复 | **主管统一对用户负责**，工人幕后干活 | **当前持麦专家直接与用户多轮对话** |
| **核心收益** | 解决长链路顺序步骤防跑偏 | **多专长并发提速 + 视角互补 + 统一兜底** | **多业务岗位自然跳转 + 工具权限严格隔离** |

---

## 快速启动

### 1. 使用内置 4 人技术评审专家团（单模型模式）

默认注册 `architect`（架构）、`security`（安全）、`performance_cost`（性能与成本）、`implementation`（工程落地）四位专家：

```bash
uv run python -m orchestrator_workers.main \
  --task "设计一个支持日活 10 万用户的短链生成与跳转系统，给出完整架构、安全、成本和落地计划"
```

### 2. 使用异构模型（强模型当主管拆单汇总 + 快模型并发当工人）

请按两个模型是否处于同一平台配置仓库根目录 `.env`：

#### 场景 A：同平台双模型（共用同一个 `LLM_BASE_URL` 和 `LLM_API_KEY`）

```dotenv
# 仓库根目录 .env
LLM_API_KEY=<YOUR_API_KEY>
LLM_BASE_URL=<YOUR_API_BASE_URL>

LLM_MODEL=<WORKER_MODEL_ID>                   # 待定：替换为较快/低成本的并发 Worker 模型 ID
LLM_ORCHESTRATOR_MODEL=<ORCHESTRATOR_MODEL_ID> # 待定：替换为统筹能力更强的主管模型 ID
```

```bash
uv run python -m orchestrator_workers.main \
  --model <WORKER_MODEL_ID> \
  --orchestrator-model <ORCHESTRATOR_MODEL_ID> \
  --task "评估将一个单体电商后端拆分为微服务的核心风险与分阶段迁移方案"
```

#### 场景 B：跨平台混搭（例如：本地快模型并发当 Worker + 云端强模型当主管）

```dotenv
# 仓库根目录 .env

# 1. Worker 端默认配置（例如本地模型服务）
LLM_API_KEY=<WORKER_API_KEY>                         # 本地服务可填占位符，如 lm-studio
LLM_BASE_URL=<WORKER_BASE_URL>                       # 例如 http://<HOST_IP>:1234/v1
LLM_MODEL=<WORKER_MODEL_ID>                          # 待定：本地快模型 ID

# 2. 独立主管端配置（Orchestrator & Synthesizer）
LLM_ORCHESTRATOR_API_KEY=<ORCHESTRATOR_API_KEY>      # 云端服务商真实 Key
LLM_ORCHESTRATOR_BASE_URL=<ORCHESTRATOR_BASE_URL>    # 云端 OpenAI 兼容 Base URL
LLM_ORCHESTRATOR_MODEL=<ORCHESTRATOR_MODEL_ID>       # 待定：云端强模型 ID
```

> **提示**：未填写 `LLM_ORCHESTRATOR_BASE_URL` / `LLM_ORCHESTRATOR_API_KEY` 时，自动复用主配置的 `LLM_BASE_URL` 与 `LLM_API_KEY`。

---

## 10 行代码自定义你的专职 Worker 团队

```python
import os
from orchestrator_workers import OrchestratorWorkersAgent, WorkerSpec

team = [
    WorkerSpec(name="product", role="产品经理", description="分析用户痛点与核心功能清单", system_prompt="你是资深产品经理，聚焦用户需求与 MVP 功能。"),
    WorkerSpec(name="marketing", role="增长专家", description="设计获客渠道与推广卖点", system_prompt="你是增长营销专家，聚焦核心卖点与首波推广策略。"),
]
agent = OrchestratorWorkersAgent(
    model=os.getenv("LLM_MODEL", "<WORKER_MODEL_ID>"),
    orchestrator_model=os.getenv("LLM_ORCHESTRATOR_MODEL", "<ORCHESTRATOR_MODEL_ID>"),
    workers=team,
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.getenv("LLM_BASE_URL", "<YOUR_API_BASE_URL>"),
)
print(agent.run("为一个面向大学生的 AI 错题本小程序做上线前策划"))
```
