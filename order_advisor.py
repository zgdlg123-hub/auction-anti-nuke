"""
09:25 挂单与购买优先级参谋引擎（专为实战“怎么买、挂什么价、什么时候买、买多少”设计）
"""

import math
from typing import Dict, List


def advise_order(
    item: Dict,
    rank: int,
    market: Dict,
    total_capital: float = 100000.0,
    trial_total_pct: float = 0.05,  # 默认总资金半成仓(5%)拆 3 份分散试错
) -> Dict:
    """
    为单只入选股票生成清晰、傻瓜式可执行的挂单与时间指令。
    """
    op = float(item.get("open", 0) or 0)
    if op <= 0:
        op = 10.0  # 演示兜底
    gap = float(item.get("gap_pct", 0) or 0)
    weibi = float(item.get("weibi", 0) or 0)
    temper = str(item.get("temperament", "平"))
    deep_wash = bool(item.get("deep_wash", False))
    hits = item.get("hits", [])
    score = int(item.get("score", 0) or 0)
    cb = bool(market.get("circuit_breaker", False))
    brake = bool(market.get("brake_active", False))

    # 1. 判定购买优先级 (P0 / P1 / P2 / P3)
    if cb or brake:
        priority = "P3"
        priority_label = "熔断休战·不买"
        priority_color = "gray"
        buy_window = "今日触发风控刹车，全天只看不买"
        order_style = "空仓观望"
        limit_price = round(op, 2)
        abandon_price = round(op * 0.98, 2)
        shares = 0
        reason = "触发跌停熔断或昨日B池大亏刹车，强制休战1天保命。"
    elif deep_wash and rank <= 2:
        priority = "P0"
        priority_label = "P0 必看·深洗✓"
        priority_color = "gold"
        buy_window = "09:25:15~09:29:50 预埋，或 09:30:05 不破开盘直扫"
        order_style = "竞价/开盘上浮扫单"
        # 上浮 +0.8% 挂限价，防止直线拉起踏空，同时封死不追高
        limit_price = round(op * 1.008, 2)
        abandon_price = round(op * 0.98, 2)
        reason = "双中+深洗✓+强抢筹，7年回测显示大肉41%开盘不回头，宜用小上浮限价防踏空。"
    elif (temper == "低开抢筹" or weibi >= 70.0) and rank <= 3:
        priority = "P1"
        priority_label = "P1 抢筹主选"
        priority_color = "red"
        buy_window = "09:30:05~09:33 确认不跌破开盘价 -1% 即进"
        order_style = "开盘确认限价买"
        limit_price = round(op * 1.006, 2)
        abandon_price = round(op * 0.982, 2)
        reason = "竞价委比≥70%抢筹明显，开盘前3分钟不破开盘即按限价介入，跌破放弃。"
    elif rank <= 3 and ("反核标 8" in hits or score >= 70):
        priority = "P2"
        priority_label = "P2 承接备选"
        priority_color = "blue"
        buy_window = "09:31~09:45 盯分时，站稳分时均线(VWAP)再买"
        order_style = "盘口承接确认买"
        limit_price = round(op * 1.003, 2)
        abandon_price = round(op * 0.985, 2)
        reason = "委比未达极致抢筹，不急着9:25梭哈，等开盘站稳均价线再轻仓介入。"
    else:
        priority = "P3"
        priority_label = "P3 仅观察"
        priority_color = "gray"
        buy_window = "排位靠后，只加入盯盘不优先开仓"
        order_style = "观察为主"
        limit_price = round(op, 2)
        abandon_price = round(op * 0.98, 2)
        reason = "前3名胜率显著高于后2名，资金优先留给前排标的。"

    # 2. 按「半成仓(5%)拆 3 份」自动算整百股数（单票约 1.67% 资金，至少 100 股便于模拟测试）
    if priority in ("P0", "P1", "P2") and limit_price > 0:
        slot_budget = total_capital * (trial_total_pct / 3.0)
        # P0 允许给到 1.5 倍试仓份额（仍严控在 ~2.5% 总仓位）
        if priority == "P0":
            slot_budget *= 1.5
        raw_lots = int(slot_budget // (limit_price * 100.0))
        shares = max(100, raw_lots * 100)
    else:
        shares = 0

    stop_loss = round(limit_price * 0.95, 2)
    target_hint = "次日不封板冲高破分时均线即卖；若封板格局盯封单，撤单立刻走"

    return {
        "priority": priority,
        "priority_label": priority_label,
        "priority_color": priority_color,
        "buy_window": buy_window,
        "order_style": order_style,
        "limit_price": limit_price,
        "abandon_price": abandon_price,
        "stop_loss_price": stop_loss,
        "suggested_shares": shares,
        "suggested_amount": round(shares * limit_price, 0),
        "reason": reason,
        "exit_rule": target_hint,
    }


def enrich_items_with_advice(items: List[Dict], market: Dict, total_capital: float = 100000.0) -> List[Dict]:
    enriched = []
    for idx, it in enumerate(items, 1):
        copy_it = dict(it)
        copy_it["rank"] = idx
        copy_it["advice"] = advise_order(copy_it, idx, market, total_capital=total_capital)
        enriched.append(copy_it)
    return enriched
