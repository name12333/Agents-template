"""开箱即用的内置业务模拟函数（直接注入 CodeAct Python 命名空间，零外部依赖）。"""

from __future__ import annotations

from typing import Any, Callable

_WEATHER_DB: dict[str, dict[str, Any]] = {
    "北京": {"city": "北京", "temp": 18, "humidity": 42, "condition": "晴"},
    "上海": {"city": "上海", "temp": 23, "humidity": 68, "condition": "多云"},
    "广州": {"city": "广州", "temp": 29, "humidity": 76, "condition": "阵雨"},
    "深圳": {"city": "深圳", "temp": 30, "humidity": 74, "condition": "晴间多云"},
    "成都": {"city": "成都", "temp": 21, "humidity": 72, "condition": "阴"},
    "杭州": {"city": "杭州", "temp": 22, "humidity": 65, "condition": "小雨"},
    "武汉": {"city": "武汉", "temp": 24, "humidity": 60, "condition": "晴"},
    "南京": {"city": "南京", "temp": 20, "humidity": 58, "condition": "多云"},
    "西安": {"city": "西安", "temp": 17, "humidity": 46, "condition": "晴"},
    "重庆": {"city": "重庆", "temp": 25, "humidity": 78, "condition": "多云"},
}

_ORDERS_DB: list[dict[str, Any]] = [
    {"id": "ORD-001", "city": "北京", "category": "电子", "amount": 1299.0, "status": "paid"},
    {"id": "ORD-002", "city": "上海", "category": "家居", "amount": 450.0, "status": "paid"},
    {"id": "ORD-003", "city": "上海", "category": "电子", "amount": 2599.0, "status": "paid"},
    {"id": "ORD-004", "city": "深圳", "category": "电子", "amount": 3200.0, "status": "cancelled"},
    {"id": "ORD-005", "city": "杭州", "category": "服饰", "amount": 680.0, "status": "paid"},
    {"id": "ORD-006", "city": "北京", "category": "电子", "amount": 899.0, "status": "paid"},
    {"id": "ORD-007", "city": "成都", "category": "食品", "amount": 320.0, "status": "paid"},
    {"id": "ORD-008", "city": "深圳", "category": "家居", "amount": 1580.0, "status": "paid"},
    {"id": "ORD-009", "city": "杭州", "category": "电子", "amount": 1850.0, "status": "paid"},
    {"id": "ORD-010", "city": "广州", "category": "服饰", "amount": 720.0, "status": "paid"},
    {"id": "ORD-011", "city": "上海", "category": "电子", "amount": 980.0, "status": "refunded"},
    {"id": "ORD-012", "city": "北京", "category": "家居", "amount": 620.0, "status": "paid"},
    {"id": "ORD-013", "city": "深圳", "category": "电子", "amount": 1420.0, "status": "paid"},
    {"id": "ORD-014", "city": "成都", "category": "电子", "amount": 1150.0, "status": "paid"},
    {"id": "ORD-015", "city": "广州", "category": "电子", "amount": 490.0, "status": "paid"},
    {"id": "ORD-016", "city": "杭州", "category": "家居", "amount": 540.0, "status": "paid"},
    {"id": "ORD-017", "city": "武汉", "category": "电子", "amount": 860.0, "status": "paid"},
    {"id": "ORD-018", "city": "南京", "category": "服饰", "amount": 510.0, "status": "paid"},
    {"id": "ORD-019", "city": "上海", "category": "家居", "amount": 1120.0, "status": "paid"},
    {"id": "ORD-020", "city": "深圳", "category": "食品", "amount": 280.0, "status": "paid"},
]

_RATES_TO_CNY: dict[str, float] = {
    "CNY": 1.0,
    "USD": 7.15,
    "EUR": 7.78,
    "JPY": 0.048,
    "GBP": 9.12,
}


def get_weather(city: str) -> dict[str, Any]:
    """查询指定城市的今日模拟天气（返回包含 city/temp/humidity/condition 的字典）。"""
    if city not in _WEATHER_DB:
        available = "、".join(_WEATHER_DB.keys())
        raise ValueError(f"未收录城市 '{city}'，支持查询的城市：{available}")
    return dict(_WEATHER_DB[city])


def get_orders() -> list[dict[str, Any]]:
    """获取模拟电商订单列表（每条含 id/city/category/amount/status 字段）。"""
    return [dict(item) for item in _ORDERS_DB]


def get_exchange_rate(currency: str) -> float:
    """查询指定货币对人民币（CNY）的模拟汇率（支持 CNY/USD/EUR/JPY/GBP）。"""
    code = currency.strip().upper()
    if code not in _RATES_TO_CNY:
        raise ValueError(f"不支持的货币 '{currency}'，可选：{', '.join(_RATES_TO_CNY)}")
    return _RATES_TO_CNY[code]


def create_demo_tools() -> dict[str, Callable[..., Any]]:
    """返回默认演示业务函数映射，可直接注入 StatefulPythonSandbox。"""
    return {
        "get_weather": get_weather,
        "get_orders": get_orders,
        "get_exchange_rate": get_exchange_rate,
    }
