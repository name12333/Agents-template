# Agents-template

常见 Agent 策略的最小、现代、可复用实现集合（零重型框架依赖，纯 Python + OpenAI 兼容原生 Tool Calling）。

## 策略目录

| 策略 | 目录 | 核心特点 | 文档 |
|---|---|---|---|
| **ReAct** | `react/` | 原生 Tool Calling 循环、引擎与工具解耦、路径沙箱、HITL 确认、步数熔断 | [react/README.md](./react/README.md) |
| **Reflection** | `reflection/` | Generator/Evaluator 上下文隔离、结构化评审、可选外部校验器一票否决、异构模型支持 | [reflection/README.md](./reflection/README.md) |

## 环境初始化

本项目使用 [uv](https://docs.astral.sh/uv/) 在仓库根目录统一管理 Python 3.12 环境与依赖，所有策略模板共享同一套虚拟环境和 `.env` 配置。

```bash
# 1. 安装依赖并创建 .venv
uv sync

# 2. 复制环境变量模板并填入你自己的 API 配置
cp .env.example .env
```

编辑 `.env`：

```dotenv
LLM_API_KEY=你的APIKey
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=openrouter/auto
```

## 快速运行

以 ReAct 策略为例（默认内置安全化的本地读/写文件与终端命令工具，目录不存在时会自动创建）：

```bash
uv run python -m react.main ./workspace/demo
```

也可以直接通过命令行参数传入任务：

```bash
uv run python -m react.main ./workspace/demo --task "创建一个 hello.py 输出 Hello ReAct 并运行验证"
```

运行 Reflection 策略（支持纯文本自反思与代码测试反馈双模式）：

```bash
# 纯文本自反思
uv run python -m reflection.main --task "用不超过 200 字向初学者解释什么是 Reflection Agent"

# 代码生成 + 真实子进程运行验证反思
uv run python -m reflection.main --mode code \
  --task "实现 is_prime(n: int) -> bool 并处理 <=1 的边界" \
  --test-code "assert not is_prime(1); assert is_prime(2); assert is_prime(97)"
```

## 运行测试

单元测试使用 Python 标准库 `unittest` 与 Mock LLM 客户端，无需 API Key 即可本地验证：

```bash
uv run python -m unittest discover -s tests -v
```
