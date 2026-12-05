# CodeAct Agent 最小实现（有状态受限 Python REPL）

本目录是 **CodeAct（Executable Code Actions）** 策略的现代最小模板，参考了 HuggingFace `smolagents`（`CodeAgent` + `LocalPythonExecutor`）与 ICML 2024 论文 *CodeAct* 的核心设计：不再让模型逐条发零碎 JSON 工具调用，而是将**业务函数直接注入有状态的 Python 沙箱**，让模型以**编写并执行 Python 代码**作为唯一行动空间。

---

## 目录结构

```text
code_act/
├── __init__.py    # 导出核心类与沙箱校验函数
├── sandbox.py     # AST 白名单安全门禁 + 有状态持久命名空间 + stdout/末行表达式捕获 + 超时中断
├── demo_tools.py  # 开箱即用的内置模拟业务函数（10 城天气、20 条订单、汇率查询）
├── prompt.py      # 自动反射注入函数签名/文档到系统提示词
├── agent.py       # CodeActAgent 核心引擎（唯一原生工具 execute_python）
├── main.py        # Click CLI 入口（默认执行前 y/N 人工确认）
└── README.md      # 原理流程图、与 ReAct 差异对比、安全声明与自定义函数注入示例
```

---

## 完整执行流程图

```mermaid
flowchart TD
    %% ===== 阶段 1：初始化 =====
    subgraph INIT["1. 初始化阶段 (sandbox.py / prompt.py)"]
        direction TB
        S0(["输入数据分析或批量处理任务"]) --> S1["将业务函数注入 StatefulPythonSandbox 命名空间"]
        S1 --> S2["反射函数签名与允许模块列表，渲染 System Prompt"]
    end

    %% ===== 阶段 2：CodeAct 推理循环 =====
    subgraph LOOP["2. CodeAct 推理循环 (agent.py)"]
        direction TB
        L1{"step <= max_steps ?"}
        L2["调用 LLM（仅注册唯一原生工具 execute_python）"]
        L3{"模型是否调用 execute_python ?"}

        L1 -- "是" --> L2
        L2 --> L3
    end

    %% ===== 阶段 3：有状态沙箱执行 =====
    subgraph BOX["3. 受限有状态 Python 沙箱 (sandbox.py)"]
        direction TB
        B1["ast.parse 静态安全校验（禁危险导入 / 禁 eval / 禁 __dunder__）"]
        B2{"安全校验通过且用户确认 ?"}
        B3["在持久 namespace 中执行代码（带超时中断，保留本轮新变量）"]
        B4["捕获 stdout、末行表达式值与当前持久变量名清单"]
        B_ERR["返回安全拦截 / 拒绝 / 异常报错供模型自纠错"]
        B5["以 role='tool' 回传精炼 Observation（海量数据留在变量内）"]

        B1 --> B2
        B2 -- "是" --> B3
        B3 --> B4
        B2 -- "否" --> B_ERR
        B4 --> B5
        B_ERR --> B5
    end

    %% ===== 阶段 4：终止出口 =====
    subgraph EXIT["4. 终止出口"]
        direction TB
        E_OK(["任务完成：返回 CodeActResult（含最终答案、执行记录与持久变量）"])
        E_MAX(["触发熔断：达到最大步数限制退出"])
    end

    S2 --> L1
    L1 -- "否" --> E_MAX
    L3 -- "否（直接回答用户）" --> E_OK
    L3 -- "是（执行 Python 代码）" --> B1
    B5 -- "带着新观测与持久变量进入 step + 1" --> L1

    classDef stage fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef core fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef guard fill:#fffbeb,stroke:#d97706,stroke-width:1.2px,color:#78350f
    classDef finish fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46
    classDef stop fill:#fef2f2,stroke:#ef4444,stroke-width:1.2px,color:#7f1d1d

    class INIT,LOOP,BOX,EXIT stage
    class L2,B1,B3,B4,B5 core
    class L1,L3,B2 guard
    class E_OK finish
    class E_MAX,B_ERR stop
```

---

## 与 ReAct（JSON Tool Calling）的关键差异

| 维度 | [react/](../react/README.md) | `code_act/`（本目录） |
|---|---|---|
| **行动形式** | 逐个调用预定义的 JSON 函数工具 | 编写一段可执行 Python 代码（自带 `for`/`if`/聚合/排序） |
| **状态延续** | 中间数据必须反复序列化塞进 `messages` | 有状态 REPL：变量跨轮次留在内存中，仅打印汇总结果给模型 |
| **适用强项** | 常规工具交互、本地文件编辑、命令操作 | 批量 API 聚合、表格/订单统计分析、复杂条件编排 |

> **安全提示**：本模板的 `StatefulPythonSandbox` 采用 AST 白名单门禁 + 受限 `__builtins__` + 超时中断 + 人工确认，属于轻量级本地防护（与 `smolagents` 的 `LocalPythonExecutor` 定位相同）。若用于多租户或不可信生产环境，请在外部套一层 Docker / E2B / 微虚拟机隔离。

---

## 快速启动

配置好根目录 `.env` 后（详见根目录 [README.md](../README.md)），直接体验内置的批量订单分析与多城市天气聚合任务（默认执行代码前会弹出 `y/N` 确认，加 `--yes` 可跳过）：

```bash
# 示例 1：批量订单过滤 + 分组求和 + 排序 Top3
uv run python -m code_act.main \
  --task "调用 get_orders() 获取订单，筛选出状态为 paid 且金额大于 500 的订单，按城市统计总金额并输出前 3 名"

# 示例 2：10 城气温一次循环查询 + 极值与温差统计
uv run python -m code_act.main \
  --task "查询北京、上海、广州、深圳、成都、杭州、武汉、南京、西安、重庆 10 个城市的今日气温，找出最高温、最低温、温差及平均气温"
```

---

## 10 行代码注入你自己的 Python 业务函数

```python
import os
from code_act import CodeActAgent

def query_scores() -> list[dict]:
    """返回全班模拟成绩列表。"""
    return [{"name": "Alice", "score": 92}, {"name": "Bob", "score": 78}, {"name": "Cindy", "score": 96}]

agent = CodeActAgent(
    model=os.getenv("LLM_MODEL", "<YOUR_MODEL_ID>"),
    tools={"query_scores": query_scores},
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.getenv("LLM_BASE_URL", "<YOUR_API_BASE_URL>"),
)
print(agent.run("调用 query_scores() 计算全班平均分，并列出高于平均分的学生名单"))
```
