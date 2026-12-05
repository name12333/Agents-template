"""开箱即用的多岗位支持演示网络：前台分诊（triage）<-> 订单售后（billing）<-> 技术支持（tech_support）。"""

from __future__ import annotations

import json
from typing import Any

from swarm.models import AgentTool, SwarmAgent


def create_demo_support_swarm() -> list[SwarmAgent]:
    """创建一套工具权限严格隔离的 3 专家去中心化演示网络（纯内存模拟数据，安全无副作用）。"""
    orders: dict[str, dict[str, Any]] = {
        "ORD-1001": {
            "order_id": "ORD-1001",
            "item": "机械键盘 K8",
            "amount": 599.0,
            "status": "shipped",
            "note": "已发货，快递运输中",
        },
        "ORD-1002": {
            "order_id": "ORD-1002",
            "item": "4K 显示器支架",
            "amount": 289.0,
            "status": "pending_shipment",
            "note": "尚未发货，支持直接全额退款",
        },
        "ORD-1003": {
            "order_id": "ORD-1003",
            "item": "USB-C 扩展坞",
            "amount": 199.0,
            "status": "refunded",
            "note": "已完成退款",
        },
    }

    service_status: dict[str, dict[str, str]] = {
        "api": {"status": "healthy", "detail": "核心 API 响应正常（P99=85ms）"},
        "payment": {
            "status": "degraded",
            "detail": "支付网关当前存在偶发 503 抖动，运维正在切换备用通道，预计 15 分钟恢复",
        },
        "auth": {"status": "healthy", "detail": "认证服务运行正常"},
    }

    kb_articles: dict[str, str] = {
        "503": "503 Service Unavailable 通常为上游网关短暂过载，建议开启指数退避重试（间隔 1s/2s/4s）。",
        "401": "401 Unauthorized 请检查 API Key 是否过期或请求头 Authorization: Bearer <key> 格式是否正确。",
        "timeout": "连接超时请排查本地防火墙、代理环境变量（NO_PROXY）及超时阈值设置。",
    }

    # --- 订单售后专家专属工具 ---
    def lookup_order(order_id: str) -> str:
        code = order_id.strip().upper()
        if code not in orders:
            return f"未查到订单 {order_id}（当前演示订单号：ORD-1001、ORD-1002、ORD-1003）。"
        return json.dumps(orders[code], ensure_ascii=False)

    def create_refund(order_id: str, reason: str) -> str:
        code = order_id.strip().upper()
        if code not in orders:
            return f"退款失败：未找到订单 {order_id}。"
        order = orders[code]
        if order["status"] == "refunded":
            return f"订单 {code} 已经退过款，无需重复申请。"
        if order["status"] == "shipped":
            return f"订单 {code} 已发货（{order['note']}），暂不支持秒退，需签收后走退货流程。"
        order["status"] = "refunded"
        order["note"] = f"已提交全额退款（原因：{reason}）"
        return f"退款申请成功：订单 {code}（金额 ¥{order['amount']}）已触发原路全额退款。"

    # --- 技术支持专家专属工具 ---
    def check_service_status(service: str) -> str:
        key = service.strip().lower()
        if key not in service_status:
            return f"未知服务 '{service}'，可查询：api、payment、auth。"
        return json.dumps({"service": key, **service_status[key]}, ensure_ascii=False)

    def search_troubleshooting(keyword: str) -> str:
        kw = keyword.strip().lower()
        matches = [
            f"- [{k}] {v}" for k, v in kb_articles.items() if kw in k or kw in v.lower()
        ]
        if not matches:
            return f"知识库未命中关键词 '{keyword}'（可尝试 503、401、timeout）。"
        return "\n".join(matches)

    triage_agent = SwarmAgent(
        name="triage",
        description="前台分诊与通用问答；当用户提出无法直接归类的一般问题或希望返回主菜单时接手。",
        instructions=(
            "你是前台分诊专员（triage）。\n"
            "1. 遇到订单查询、账单、退款等诉求，立即调用 `transfer_to_billing` 交给订单售后专家。\n"
            "2. 遇到 API 报错、服务状态、503/401、连接超时等技术问题，立即调用 `transfer_to_tech_support` 交给技术支持专家。\n"
            "3. 仅在普通寒暄或泛咨询时直接简短友好地回复。"
        ),
        tools=[],
        handoff_targets=["billing", "tech_support"],
    )

    billing_agent = SwarmAgent(
        name="billing",
        description="负责查询订单状态、处理退款申请与账单售后问题。",
        instructions=(
            "你是订单与售后专家（billing）。\n"
            "1. 必须先用 `lookup_order` 核实订单真实状态，再决定是否调用 `create_refund` 办理退款。\n"
            "2. 如果用户话锋转向 API 报错、服务故障等技术排查，立即调用 `transfer_to_tech_support` 交接。\n"
            "3. 回复清晰礼貌，明确告知订单号、状态和处理结果。"
        ),
        tools=[
            AgentTool(
                name="lookup_order",
                description="根据订单号查询订单详情与当前状态。",
                func=lookup_order,
                parameters={
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string", "description": "订单编号，如 ORD-1002"}
                    },
                    "required": ["order_id"],
                    "additionalProperties": False,
                },
            ),
            AgentTool(
                name="create_refund",
                description="为符合条件的未发货订单提交全额退款。",
                func=create_refund,
                parameters={
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string", "description": "订单编号，如 ORD-1002"},
                        "reason": {"type": "string", "description": "退款原因"},
                    },
                    "required": ["order_id", "reason"],
                    "additionalProperties": False,
                },
            ),
        ],
        handoff_targets=["tech_support", "triage"],
    )

    tech_support_agent = SwarmAgent(
        name="tech_support",
        description="负责服务健康状态查询（api/payment/auth）及 503/401/超时等技术故障排查。",
        instructions=(
            "你是技术支持专家（tech_support）。\n"
            "1. 善用 `check_service_status` 查看服务实时状态，用 `search_troubleshooting` 检索排查建议。\n"
            "2. 如果用户提到订单号查询或申请退款，立即调用 `transfer_to_billing` 交接给订单售后专家。\n"
            "3. 给出简洁、准确、可操作的排查结论。"
        ),
        tools=[
            AgentTool(
                name="check_service_status",
                description="查询指定后端服务状态（可选：api、payment、auth）。",
                func=check_service_status,
                parameters={
                    "type": "object",
                    "properties": {
                        "service": {
                            "type": "string",
                            "enum": ["api", "payment", "auth"],
                            "description": "服务名称",
                        }
                    },
                    "required": ["service"],
                    "additionalProperties": False,
                },
            ),
            AgentTool(
                name="search_troubleshooting",
                description="按关键词或错误码（如 503、401、timeout）检索故障排查知识库。",
                func=search_troubleshooting,
                parameters={
                    "type": "object",
                    "properties": {
                        "keyword": {"type": "string", "description": "错误码或关键词"}
                    },
                    "required": ["keyword"],
                    "additionalProperties": False,
                },
            ),
        ],
        handoff_targets=["billing", "triage"],
    )

    return [triage_agent, billing_agent, tech_support_agent]
