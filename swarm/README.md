# Swarm / Handoff 多 Agent 最小实现（去中心化专家交接网络）

本目录是 **Swarm / Handoff** 去中心化多 Agent 策略的现代最小模板，对标 OpenAI `swarm` 与其生产继任者 `openai-agents-python`（Handoffs）的核心设计：**没有中央总控传话筒，每个专家 Agent 拥有独立人设与严格隔离的专属业务工具，通过自动注入的 `transfer_to_<target>` 工具把一线对话话筒直接移交给下一位专家**。

---

## 目录结构

```text
swarm/
├── __init__.py     # 导出 SwarmRunner, SwarmAgent, AgentTool, HandoffEvent, SwarmResult
├── models.py       # AgentTool / SwarmAgent / HandoffEvent / SwarmResult
├── runner.py       # 去中心化调度引擎（自动注入交接工具 + 共享多轮会话 + 防踢皮球熔断）
├── demo_agents.py  # 开箱演示网络：triage（分诊）<-> billing（订单退款）<-> tech_support（技术排查）
├── main.py         # Click CLI 入口（支持多轮持续交互聊天与 --task 单轮模式）
└── README.md       # 去中心化交接流程图、与 Orchestrator 对比及自定义网络示例
```

---

## 完整执行流程图（去中心化话筒交接机制）

```mermaid
flowchart TD
    %% ===== 阶段 1：会话输入 =====
    subgraph INPUT["1. 用户会话输入（支持多轮持续对话）"]
        direction TB
        U0(["用户输入新消息 -> 追加到共享 history"]) --> U1["获取当前持麦专家 active_agent"]
    end

    %% ===== 阶段 2：动态切换上下文与工具 =====
    subgraph ACTIVE["2. 动态装配当前专家视图 (runner.py)"]
        direction TB
        A1{"turn <= max_turns ?"}
        A2["组装视图：[active_agent.instructions] + history"]
        A3["组装工具：active_agent 专属业务工具 + transfer_to_* 交接工具"]
        A4["调用 LLM（使用 active_agent.model 或默认模型）"]
        A5{"模型是否发起 tool_calls ?"}

        A1 -- "是" --> A2 --> A3 --> A4 --> A5
    end

    %% ===== 阶段 3：工具执行 vs 专家交接 =====
    subgraph DISPATCH["3. 工具执行与去中心化交接 (runner.py)"]
        direction TB
        D1{"调用的是 transfer_to_* 交接工具 ?"}
        D2{"已交接次数 < max_handoffs ?"}
        D3["切换 active_agent = target_agent，记录 HandoffEvent"]
        D4["校验专属工具权限并执行业务函数"]
        D_STOP["触发防踢皮球熔断 / 权限不足提示"]
        D5["以 role='tool' 追加结果到共享 history"]

        D1 -- "是（专家交接）" --> D2
        D2 -- "是" --> D3 --> D5
        D2 -- "否（熔断）" --> D_STOP --> D5
        D1 -- "否（业务工具）" --> D4 --> D5
    end

    %% ===== 阶段 4：一线专家直接答复 =====
    subgraph EXIT["4. 一线答复与多轮延续"]
        direction TB
        E_OK(["当前持麦专家直接回复用户（下一轮继续由它接听）"])
        E_MAX(["达到单轮流转上限：安全退出提示"])
    end

    U1 --> A1
    A1 -- "否" --> E_MAX
    A5 -- "否（无需工具/交接）" --> E_OK
    A5 -- "是" --> D1
    D5 -- "若已切换专家，下一轮立即加载新专家指令与工具" --> A1

    classDef stage fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef core fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef guard fill:#fffbeb,stroke:#d97706,stroke-width:1.2px,color:#78350f
    classDef finish fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46
    classDef stop fill:#fef2f2,stroke:#ef4444,stroke-width:1.2px,color:#7f1d1d

    class INPUT,ACTIVE,DISPATCH,EXIT stage
    class A2,A3,A4,D3,D4,D5 core
    class A1,A5,D1,D2 guard
    class E_OK finish
    class E_MAX,D_STOP stop
```

---

## 内置演示网络拓扑

```text
                ┌────────────────┐
        ┌──────►│     triage     │◄──────┐
        │       │  （前台分诊）   │       │
        │       └────┬──────┬────┘       │
        │            │      │            │
        ▼            ▼      ▼            ▼
┌────────────────┐              ┌────────────────┐
│    billing     │◄────────────►│  tech_support  │
│  （订单与退款） │              │  （技术排查）   │
│ 工具：lookup / │              │ 工具：status / │
│ create_refund  │              │ search_kb      │
└────────────────┘              └────────────────┘
```

- **严格工具权限隔离**：`triage` 不能调退款或查服务；`billing` 独享订单/退款工具；`tech_support` 独享运维状态与排查库。
- **共享历史、切换视图**：交接时历史对话原样保留，仅动态替换顶层 `system` 指令与工具列表，新专家无需用户重复描述背景。

---

## 快速启动

### 1. 多轮交互聊天模式（最推荐，直观感受跨专家流转）

```bash
uv run python -m swarm.main
```

你可以连续发这两句体验无缝交接：
1. `[triage] 你：帮我查一下订单 ORD-1002，如果还没发货就申请全额退款`（`triage` 自动转交 `billing`，核实并办理退款）
2. `[billing] 你：另外问下，你们的支付接口刚才老报 503 是怎么回事？`（`billing` 直接转交 `tech_support`，查状态并给排查方案）

### 2. 单轮快速测试模式

```bash
uv run python -m swarm.main \
  --task "请帮我查下订单 ORD-1002 的状态，如果未发货请以买错了为由办理退款"
```

---

## 10 行代码搭建你自己的专家交接网络

```python
import os
from swarm import SwarmAgent, SwarmRunner

sales = SwarmAgent(
    name="sales",
    description="售前咨询与报价",
    instructions="你是售前顾问，解答报价；遇到售后问题请交接给 support。",
    handoff_targets=["support"],
)
support = SwarmAgent(
    name="support",
    description="售后故障与工单支持",
    instructions="你是售后工程师，解决故障；遇到采购报价请交接给 sales。",
    handoff_targets=["sales"],
)
runner = SwarmRunner(
    agents=[sales, support],
    entry_agent="sales",
    model=os.getenv("LLM_MODEL", "<YOUR_MODEL_ID>"),
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.getenv("LLM_BASE_URL", "<YOUR_API_BASE_URL>"),
)
print(runner.run_turn("我刚买的设备无法开机，怎么报修？"))
```
