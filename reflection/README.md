# Reflection Agent 最小实现（反思优化策略）

本目录是 **Reflection（反思优化 / Evaluator-Optimizer）** 策略的现代最小模板：通过 **Generator（生成/修订）与 Evaluator（独立审稿）上下文隔离** 的迭代闭环打磨产出质量，并支持一键挂接 **外部客观校验器（`Verifier`）**，无缝兼顾“纯文本自反思”与“外部测试反馈驱动反思（Grounded Reflection）”。

---

## 目录结构

```text
reflection/
├── __init__.py   # 导出核心接口与默认 Rubric
├── memory.py     # ReflectionMemory 轨迹记忆、历史避坑摘要与最佳版本选取
├── verifiers.py  # Verifier 扩展协议 + 安全子进程 PythonCodeVerifier
├── prompt.py     # Generator 与 Evaluator 分离的提示词模板与内置 Rubric
├── agent.py      # ReflectionAgent 核心引擎（异构模型 / JSON 容错 / 客观一票否决）
├── main.py       # Click 命令行入口（内置 text / code 双模式）
└── README.md     # 原理流程图、模式对比与自定义接入指南
```

---

## 完整执行流程图

下面的流程图按 **初始化 → 生成/修订 → 验证与独立评审 → 收敛与退出** 四个阶段分层排布，清晰展示纯自反思与外部验证驱动反思如何共用同一闭环：

```mermaid
flowchart TD
    %% ===== 阶段 1：初始化 =====
    subgraph INIT["1. 初始化阶段 (main.py / memory.py)"]
        direction TB
        S0(["启动任务：输入 Task、Rubric 与 max_rounds"]) --> S1["加载 .env（支持主模型 + 可选独立评审模型）"]
        S1 --> S2["初始化 ReflectionMemory 与可选外部 Verifier"]
    end

    %% ===== 阶段 2：生成与修订 =====
    subgraph GEN["2. 生成 / 修订阶段 (Generator 独立上下文)"]
        direction TB
        G1{"round == 1 ?"}
        G2["首轮生成：依据 Task + Rubric 产出初稿 Draft"]
        G3["定点修订：注入上轮草稿 + 校验详情 + 反馈 + 历史避坑摘要"]

        G1 -- "是（首轮）" --> G2
        G1 -- "否（返工）" --> G3
    end

    %% ===== 阶段 3：验证与独立评审 =====
    subgraph EVAL["3. 客观验证与独立评审阶段 (verifiers.py / agent.py)"]
        direction TB
        V1{"是否挂载外部 Verifier ?"}
        V2["静态语法检查 ast.parse"]
        V3{"需人工确认且被拒绝 ?"}
        V4["临时目录独立子进程执行（带超时保护）"]
        V_RES["得到客观 VerificationResult (passed / details)"]
        E1["Evaluator 独立上下文评审：对照 Rubric 与客观结果输出 JSON"]
        E2["容错解析 JSON + 客观验证一票否决合并"]
        M1["写入 ReflectionMemory（记录草稿、校验、评分与反馈）"]

        V1 -- "是（Grounded Reflection）" --> V2
        V2 --> V3
        V3 -- "是（拒绝）" --> V_RES
        V3 -- "否（允许）" --> V4
        V4 --> V_RES
        V_RES --> E1
        V1 -- "否（纯 LLM 自反思）" --> E1
        E1 --> E2
        E2 --> M1
    end

    %% ===== 阶段 4：收敛与终止出口 =====
    subgraph EXIT["4. 收敛判断与出口"]
        direction TB
        X1{"最终判定 passed == True ?"}
        X2{"round < max_rounds ?"}
        E_OK(["达标退出：返回 ReflectionResult（当前终稿）"])
        E_MAX(["触发熔断：返回终稿并附带历史 best_output 兜底"])

        X1 -- "是（质量达标）" --> E_OK
        X1 -- "否（仍需改进）" --> X2
        X2 -- "否（触达上限）" --> E_MAX
    end

    %% ===== 阶段间主连线 =====
    S2 --> G1
    G2 --> V1
    G3 --> V1
    M1 --> X1
    X2 -- "携带最新 Memory 进入 round + 1" --> G1

    %% ===== 简洁配色风格 =====
    classDef stage fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px,color:#0f172a
    classDef core fill:#eff6ff,stroke:#3b82f6,stroke-width:1.2px,color:#1e3a8a
    classDef guard fill:#fffbeb,stroke:#d97706,stroke-width:1.2px,color:#78350f
    classDef finish fill:#ecfdf5,stroke:#10b981,stroke-width:1.2px,color:#065f46
    classDef stop fill:#fef2f2,stroke:#ef4444,stroke-width:1.2px,color:#7f1d1d

    class INIT,GEN,EVAL,EXIT stage
    class G2,G3,V4,E1,E2,M1 core
    class G1,V1,V3,X1,X2 guard
    class E_OK finish
    class E_MAX stop
```

---

## 核心工程设计要点

1. **Generator 与 Evaluator 上下文彻底分离**：评审器只看到“原始任务 + Rubric + 当前草稿 + 客观校验结果”，避免同对话自审产生的顺从偏见，且天然支持**异构模型**（例如本地快模型写初稿，强模型做评审）。
2. **外部验证一票否决权**：当挂载了 `Verifier`（如 `PythonCodeVerifier`）且验证未通过时，即使 LLM 评审器误判为通过，引擎也会强制将本轮结果置为 `passed=False`，保证真实报错一定被修复。
3. **跨模型 JSON 容错解析**：内置多级解析策略（纯 JSON → Markdown 代码块提取 → 最外层大括号提取 → 失败安全降级），兼容 OpenRouter、OpenAI、DeepSeek 及 LM Studio 本地模型。
4. **熔断与最佳版本兜底**：触达 `max_rounds` 仍未通过时，通过 `result.best_output` 自动挑出历史表现最佳的一版，避免最后一轮越改越差。

---

## 与 ReAct 策略的对比

| 维度 | [react/](../react/README.md) | `reflection/`（本目录） |
|---|---|---|
| **核心目的** | 边想边调工具探索环境、执行动作 | 对完整产出物按标准审校、反复打磨质量 |
| **驱动信号** | 工具调用返回的 `Observation` | 外部校验结果 + 独立评审器给出的 `Feedback` |
| **典型场景** | 本地读写文件、多步命令操作、信息检索 | 高质量文案/翻译、代码生成与单测自修复、方案审校 |

---

## 快速启动

确保已在仓库根目录完成 `uv sync` 并配置 `.env`（参考根目录 [README.md](../README.md)）：

### 1. 纯文本 / 方案自反思模式（默认 `text`）

```bash
uv run python -m reflection.main \
  --task "用不超过 200 字向初学者解释什么是 Reflection Agent，包含一个生活类比"
```

### 2. 代码生成 + 真实测试反馈反思模式（`code`）

默认在独立子进程运行前会弹出 `y/N` 人工确认（确认信任任务后可加 `--yes` 跳过）：

```bash
uv run python -m reflection.main \
  --mode code \
  --task "写一个 Python 函数 fib(n: int) -> int 返回第 n 个斐波那契数（fib(0)=0, fib(1)=1），并对负数抛出 ValueError" \
  --test-code "assert fib(0) == 0; assert fib(1) == 1; assert fib(10) == 55"
```

### 3. 使用异构模型（快模型生成 + 强模型审稿）

异构模型的核心是让 **Generator** 与 **Evaluator** 使用不同模型，具体取决于两个模型是否位于**同一个 API 服务商**，请按对应场景配置仓库根目录的 `.env`：

#### 场景 A：同平台双模型（共用同一个 `LLM_BASE_URL` 和 `LLM_API_KEY`）

例如两个模型都通过同一个聚合网关（如 OpenRouter）或同一家服务商调用，只需在 `.env` 中额外指定 `LLM_EVALUATOR_MODEL`：

```dotenv
# 仓库根目录 .env
LLM_API_KEY=<YOUR_API_KEY>
LLM_BASE_URL=<YOUR_API_BASE_URL>

LLM_MODEL=<GENERATOR_MODEL_ID>            # 待定：替换为较快/低成本的生成模型 ID
LLM_EVALUATOR_MODEL=<EVALUATOR_MODEL_ID>  # 待定：替换为更强的审稿模型 ID
```

配置完成后直接运行（命令行也可以用 `--model` / `--evaluator-model` 临时覆盖 `.env`）：

```bash
uv run python -m reflection.main \
  --max-rounds 3 \
  --task "将一段技术文档改写为简洁的 Release Notes"

# 或在命令行临时覆盖模型 ID：
uv run python -m reflection.main \
  --model <GENERATOR_MODEL_ID> \
  --evaluator-model <EVALUATOR_MODEL_ID> \
  --max-rounds 3 \
  --task "将一段技术文档改写为简洁的 Release Notes"
```

#### 场景 B：跨平台混搭（例如：本地模型生成 + 云端强模型审稿）

如果生成模型与审稿模型分属**不同服务商或不同地址**（例如 Generator 走本地 LM Studio / Ollama，Evaluator 走云端 OpenAI 兼容接口），除了模型 ID 之外，还必须在 `.env` 中为审稿模型单独配置接口地址和密钥：

```dotenv
# 仓库根目录 .env

# 1. 主模型（Generator）配置：例如本地模型服务
LLM_API_KEY=<GENERATOR_API_KEY>               # 本地服务可填占位符，如 lm-studio
LLM_BASE_URL=<GENERATOR_BASE_URL>             # 例如 http://<HOST_IP>:1234/v1
LLM_MODEL=<GENERATOR_MODEL_ID>                # 待定：替换为本地已加载的模型 ID

# 2. 独立审稿模型（Evaluator）配置：例如云端强模型服务
LLM_EVALUATOR_API_KEY=<EVALUATOR_API_KEY>     # 云端服务商的真实 API Key
LLM_EVALUATOR_BASE_URL=<EVALUATOR_BASE_URL>   # 云端服务的 OpenAI 兼容 Base URL
LLM_EVALUATOR_MODEL=<EVALUATOR_MODEL_ID>      # 待定：替换为云端强模型 ID
```

配置完成后，CLI 会自动检测到审稿端拥有独立的地址或密钥，并为其创建独立的 `evaluator_client`，直接运行即可：

```bash
uv run python -m reflection.main \
  --max-rounds 3 \
  --task "将一段技术文档改写为简洁的 Release Notes"
```

> **提示**：
> - 未设置 `LLM_EVALUATOR_BASE_URL` / `LLM_EVALUATOR_API_KEY` 时，程序会自动复用主模型的 `LLM_BASE_URL` 与 `LLM_API_KEY`。
> - 出于安全考虑，审稿端 API Key 建议只写在 `.env` 的 `LLM_EVALUATOR_API_KEY` 中，不通过命令行参数明文传入；接口地址可用 `--evaluator-base-url` 临时覆盖。
> - 如果在 Python 代码中手动集成跨平台双模型，也可以直接构造两个 `OpenAI(...)` 客户端，分别通过 `client=` 和 `evaluator_client=` 传入 `ReflectionAgent`。

---

## 10 行代码接入你自己的外部校验器

任意签名为 `(draft: str) -> VerificationResult` 的函数都可以作为 `verifier` 接入 `ReflectionAgent`（例如检查字数上限、校验 JSON Schema、执行 SQL `EXPLAIN` 等）：

```python
import os
from reflection import ReflectionAgent, VerificationResult

def max_length_verifier(draft: str) -> VerificationResult:
    if len(draft) <= 150:
        return VerificationResult(passed=True, details=f"字数合格（{len(draft)} 字）")
    return VerificationResult(passed=False, details=f"当前 {len(draft)} 字，超出 150 字硬性上限")

agent = ReflectionAgent(
    model=os.getenv("LLM_MODEL", "<GENERATOR_MODEL_ID>"),
    verifier=max_length_verifier,
    api_key=os.environ["LLM_API_KEY"],
    base_url=os.getenv("LLM_BASE_URL", "<YOUR_API_BASE_URL>"),
    max_rounds=3,
)
result = agent.run("总结 Python GIL 的核心概念与影响，严格控制在 150 字以内")
print(result.best_output)
```
