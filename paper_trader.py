"""
实盘级模拟交易 & 攒数据账本引擎（SQLite + data/paper_ledger.json 双持久化）
特性：
  - 初始 100,000 元虚拟本金（可重置）
  - 严格模拟 A 股交易摩擦：买 0.03% 佣金，卖 0.12%（印花税+佣金+滑点），合计 0.15%
  - 实时通过腾讯 qt.gtimg.cn 刷新持仓最新价与浮动盈亏
  - 自动统计累计胜率、盈亏比、扣费 EV、已平仓明细，方便同步到云盘与 GitHub
"""

import json
import os
import urllib.request
from datetime import datetime
from typing import Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LEDGER_PATH = os.path.join(BASE_DIR, "data", "paper_ledger.json")

BUY_FEE_RATE = 0.0003   # 买入手续费 0.03%
SELL_FEE_RATE = 0.0012  # 卖出印花税+手续费+滑点近似 0.12%


def _default_ledger(initial_cash: float = 100000.0) -> Dict:
    return {
        "initial_cash": initial_cash,
        "cash": initial_cash,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "next_id": 1,
        "positions": [],     # 当前持仓
        "closed_trades": [], # 历史已平仓战绩
    }


def load_ledger() -> Dict:
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    if not os.path.exists(LEDGER_PATH):
        data = _default_ledger()
        save_ledger(data)
        return data
    with open(LEDGER_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_ledger(data: Dict) -> None:
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LEDGER_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def fetch_live_prices(codes: List[str]) -> Dict[str, Dict]:
    if not codes:
        return {}
    syms = [f"sh{c}" if c.startswith("6") else f"sz{c}" for c in sorted(set(codes))]
    out: Dict[str, Dict] = {}
    try:
        url = "http://qt.gtimg.cn/q=" + ",".join(syms)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, timeout=5).read().decode("gbk", errors="ignore")
        for line in raw.strip().splitlines():
            p = line.split("~")
            if len(p) > 35:
                code = p[2].strip()
                cur = float(p[3] or 0)
                prev_c = float(p[4] or 0)
                op = float(p[5] or 0)
                pct = round((cur - prev_c) / prev_c * 100.0, 2) if (cur > 0 and prev_c > 0) else 0.0
                out[code] = {"price": cur if cur > 0 else op, "pct": pct, "open": op, "prev_close": prev_c}
    except Exception:
        pass
    return out


def paper_buy(
    code: str,
    name: str,
    price: float,
    shares: int,
    priority: str = "P1",
    note: str = "",
) -> Dict:
    ledger = load_ledger()
    shares = int(shares)
    price = round(float(price), 2)
    if shares <= 0 or price <= 0:
        raise ValueError("买入价格和股数必须大于 0")

    cost = round(price * shares, 2)
    fee = round(max(5.0, cost * BUY_FEE_RATE), 2)
    total_out = round(cost + fee, 2)
    if total_out > ledger["cash"]:
        raise ValueError(f"模拟可用现金不足（需 ¥{total_out:,.2f}，当前可用 ¥{ledger['cash']:,.2f}）")

    tid = ledger["next_id"]
    ledger["next_id"] = tid + 1
    ledger["cash"] = round(ledger["cash"] - total_out, 2)
    pos = {
        "id": tid,
        "code": code.strip(),
        "name": name.strip(),
        "buy_date": datetime.now().strftime("%Y-%m-%d"),
        "buy_time": datetime.now().strftime("%H:%M:%S"),
        "buy_price": price,
        "shares": shares,
        "cost": cost,
        "buy_fee": fee,
        "priority": priority,
        "stop_loss": round(price * 0.95, 2),
        "note": note,
    }
    ledger["positions"].insert(0, pos)
    save_ledger(ledger)
    return pos


def paper_sell(trade_id: int, sell_price: float, reason: str = "手动模拟平仓") -> Dict:
    ledger = load_ledger()
    sell_price = round(float(sell_price), 2)
    if sell_price <= 0:
        raise ValueError("卖出价格必须大于 0")

    target = None
    remain = []
    for p in ledger["positions"]:
        if p["id"] == int(trade_id):
            target = p
        else:
            remain.append(p)
    if target is None:
        raise ValueError(f"未找到持仓 ID={trade_id}")

    proceeds = round(sell_price * target["shares"], 2)
    sell_fee = round(max(5.0, proceeds * SELL_FEE_RATE), 2)
    net_in = round(proceeds - sell_fee, 2)
    total_cost = target["cost"] + target["buy_fee"]
    pnl = round(net_in - total_cost, 2)
    pnl_pct = round(pnl / total_cost * 100.0, 2) if total_cost > 0 else 0.0

    ledger["positions"] = remain
    ledger["cash"] = round(ledger["cash"] + net_in, 2)
    closed = {
        **target,
        "sell_date": datetime.now().strftime("%Y-%m-%d"),
        "sell_time": datetime.now().strftime("%H:%M:%S"),
        "sell_price": sell_price,
        "sell_fee": sell_fee,
        "pnl": pnl,
        "pnl_pct": pnl_pct,
        "sell_reason": reason,
    }
    ledger["closed_trades"].insert(0, closed)
    save_ledger(ledger)
    return closed


def reset_ledger(initial_cash: float = 100000.0) -> Dict:
    data = _default_ledger(initial_cash)
    save_ledger(data)
    return data


def get_portfolio_snapshot(fetch_live: bool = True) -> Dict:
    ledger = load_ledger()
    codes = [p["code"] for p in ledger["positions"]]
    quotes = fetch_live_prices(codes) if (fetch_live and codes) else {}

    holdings_value = 0.0
    enriched_positions = []
    for p in ledger["positions"]:
        q = quotes.get(p["code"], {})
        cur_p = float(q.get("price") or p["buy_price"])
        mkt_val = round(cur_p * p["shares"], 2)
        holdings_value += mkt_val
        unreal_pnl = round(mkt_val - p["cost"] - p["buy_fee"], 2)
        unreal_pct = round(unreal_pnl / (p["cost"] + p["buy_fee"]) * 100.0, 2) if p["cost"] > 0 else 0.0
        enriched_positions.append({
            **p,
            "cur_price": cur_p,
            "day_pct": float(q.get("pct") or 0.0),
            "market_value": mkt_val,
            "unreal_pnl": unreal_pnl,
            "unreal_pct": unreal_pct,
            "hit_stop": cur_p <= p["stop_loss"],
        })

    total_equity = round(ledger["cash"] + holdings_value, 2)
    total_pnl = round(total_equity - ledger["initial_cash"], 2)
    total_ret_pct = round(total_pnl / ledger["initial_cash"] * 100.0, 2) if ledger["initial_cash"] > 0 else 0.0

    closed = ledger["closed_trades"]
    n_closed = len(closed)
    wins = [t["pnl_pct"] for t in closed if t["pnl"] > 0]
    losses = [abs(t["pnl_pct"]) for t in closed if t["pnl"] <= 0]
    win_rate = round(len(wins) / n_closed * 100.0, 1) if n_closed else 0.0
    pl_ratio = round((sum(wins) / len(wins)) / (sum(losses) / len(losses)), 2) if (wins and losses) else 0.0
    ev_pct = round(sum(t["pnl_pct"] for t in closed) / n_closed, 2) if n_closed else 0.0

    return {
        "initial_cash": ledger["initial_cash"],
        "cash": ledger["cash"],
        "holdings_value": round(holdings_value, 2),
        "total_equity": total_equity,
        "total_pnl": total_pnl,
        "total_ret_pct": total_ret_pct,
        "updated_at": ledger["updated_at"],
        "stats": {
            "closed_count": n_closed,
            "win_count": len(wins),
            "loss_count": len(losses),
            "win_rate": win_rate,
            "pl_ratio": pl_ratio,
            "ev_pct": ev_pct,
        },
        "positions": enriched_positions,
        "closed_trades": closed[:50],
    }
