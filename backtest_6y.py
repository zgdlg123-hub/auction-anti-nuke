"""
6 年跨牛熊历史回测引擎（2020-01-01 ~ 2026-12-25，腾讯前复权日 K + SQLite 本地缓存）
专门用来验证并打磨我们的核心因子：
  1. 原始 B 池（全部命中）
  2. 仅「双中（低吸长腿 8 + 反核标 8）」
  3. 「双中 + 筹码干净（上方10%套牢≤22%）+ 均量活跃（EMA5>EMA60）」
  4. 分年份（2020 / 2021 / 2022 / 2023 / 2024 / 2025 / 2026）独立检验，防止只在某一年有效！
"""

import argparse
from collections import defaultdict
from typing import Dict, List

import akshare as ak

from config import CFG
from db import init_db, load_daily_k, upsert_daily_k
from indicators import (
    calc_upper_chip_pressure,
    calc_vol_regime,
    check_anti_nuke,
    check_long_leg,
    check_veto_gates,
    score_b_pool,
)

FEE = 0.15  # 双边费用+滑点近似 (%)

# 24 只跨行业主板标的（涵盖科技/消费/资源/制造/金融/国企等，6年历史自动落库缓存）
DEFAULT_POOL = [
    ("sz002368", "太极股份"), ("sz000795", "英洛华"), ("sz000888", "峨眉山A"),
    ("sz000796", "凯撒旅业"), ("sz002583", "海能达"), ("sz002406", "远东传动"),
    ("sz002338", "奥普光电"), ("sz002724", "海洋王"), ("sh600376", "首开股份"),
    ("sz002268", "电科网安"), ("sh601360", "三六零"), ("sz002467", "二六三"),
    ("sz000721", "西安饮食"), ("sh600797", "浙大网新"), ("sz002139", "拓邦股份"),
    ("sh600877", "电科芯片"), ("sz002017", "东信和平"), ("sz002101", "广东鸿图"),
    ("sh603122", "合富中国"), ("sz002086", "东方海洋"), ("sz003043", "华亚智能"),
    ("sz000573", "粤宏远A"), ("sz003040", "楚天龙"), ("sz002903", "宇环数控"),
]


def ensure_6y_history(pool: List, start_date: str = "20200101", end_date: str = "20261226") -> Dict[str, List[Dict]]:
    init_db()
    cache: Dict[str, List[Dict]] = {}
    for sym, name in pool:
        bars = load_daily_k(sym)
        if len(bars) >= 500:
            cache[sym] = bars
            continue
        try:
            df = ak.stock_zh_a_hist_tx(symbol=sym, start_date=start_date, end_date=end_date, adjust="qfq")
            df["date"] = df["date"].astype(str)
            df["pct_chg"] = df["close"].pct_change() * 100.0
            bars = [
                {
                    "date": str(r["date"]),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r.get("amount", 0.0) or 0.0),
                    "pct_chg": float(r["pct_chg"]) if r["pct_chg"] == r["pct_chg"] else 0.0,
                }
                for _, r in df.iterrows()
            ]
            upsert_daily_k(sym, bars)
            cache[sym] = bars
        except Exception:
            cache[sym] = bars
    return cache


def run_6y_backtest() -> None:
    print("正在加载/缓存 6 年腾讯前复权日 K 到本地 SQLite（首次约 1 分钟，后续秒跑）...")
    cache = ensure_6y_history(DEFAULT_POOL)
    sym_to_name = dict(DEFAULT_POOL)

    trades = []
    for sym, bars in cache.items():
        if len(bars) < 80:
            continue
        for i in range(65, len(bars) - 1):
            hist = bars[i - 65: i]
            b0 = bars[i]
            b1 = bars[i + 1]
            prev = hist[-1]
            if prev["close"] <= 0 or b0["open"] <= 0:
                continue

            gap = (b0["open"] - prev["close"]) / prev["close"] * 100.0
            if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
                continue

            ok_veto, _ = check_veto_gates(hist)
            if not ok_veto:
                continue

            hit_ll, _ = check_long_leg(hist, gap, vol_ratio=5.0, weibi=50.0)
            hit_an, _ = check_anti_nuke(hist, gap, weibi=50.0, prev_broken_board=False)
            hits = []
            if hit_ll:
                hits.append("低吸长腿 8")
            if hit_an:
                hits.append("反核标 8")
            if not hits:
                continue

            chip_ratio, chip_label = calc_upper_chip_pressure(hist, b0["open"])
            vol_active, _ = calc_vol_regime(hist)
            sc = score_b_pool(
                hits, "低开承接", gap, 5.0, 50.0, 50.0, 0.0,
                chip_label=chip_label, vol_ema_active=vol_active,
            )

            op = b0["open"]
            trades.append({
                "date": b0["date"],
                "year": b0["date"][:4],
                "code": sym[2:],
                "name": sym_to_name.get(sym, sym),
                "hits": len(hits),
                "chip_clean": chip_label == "筹码干净",
                "chip_heavy": chip_label == "重套牢",
                "vol_active": vol_active,
                "score": sc,
                "d0": (b0["close"] - op) / op * 100.0,
                "d1h": (b1["high"] - op) / op * 100.0,
                "d1l": (b1["low"] - op) / op * 100.0,
                "d1c": (b1["close"] - op) / op * 100.0,
            })

    def summarize(label: str, sub: List[Dict]) -> None:
        n = len(sub)
        if n == 0:
            print(f"  {label:30s} | 无样本")
            return
        wr = sum(1 for t in sub if t["d1c"] > 0) / n * 100.0
        ev = sum(t["d1c"] - FEE for t in sub) / n
        wins = [t["d1c"] - FEE for t in sub if t["d1c"] - FEE > 0]
        losses = [abs(t["d1c"] - FEE) for t in sub if t["d1c"] - FEE <= 0]
        pl = (sum(wins) / len(wins)) / (sum(losses) / len(losses)) if wins and losses else 0.0
        ex2 = sum(1 for t in sub if t["d1h"] >= 2.0) / n * 100.0
        ex3 = sum(1 for t in sub if t["d1h"] >= 3.0) / n * 100.0
        avg_h = sum(t["d1h"] for t in sub) / n
        avg_l = sum(t["d1l"] for t in sub) / n
        print(
            f"  {label:30s} | 样本={n:4d} | 胜率={wr:5.1f}% | 盈亏比={pl:4.2f} | "
            f"扣费EV={ev:+6.2f}% | 次高均={avg_h:+5.2f}% (≥+2%:{ex2:4.1f}% ≥+3%:{ex3:4.1f}%) | 次低均={avg_l:+5.2f}%"
        )

    print("\n================ 6~7 年跨牛熊因子消融对比 (2020 ~ 2026) ================")
    summarize("1. 全部命中 (基线)", trades)
    summarize("2. 仅双中 (长腿+反核)", [t for t in trades if t["hits"] == 2])
    summarize("3. 双中 + 均量活跃(EMA5>60)", [t for t in trades if t["hits"] == 2 and t["vol_active"]])
    summarize("4. 双中 + 筹码干净(≤22%)", [t for t in trades if t["hits"] == 2 and t["chip_clean"]])
    summarize("5. 双中 + 筹码干净 + EMA5>60", [t for t in trades if t["hits"] == 2 and t["chip_clean"] and t["vol_active"]])
    summarize("6. 对照: 重套牢(≥45%)反面验证", [t for t in trades if t["chip_heavy"]])

    print("\n================ 分年份检验 (仅看【双中 + EMA5>60】稳健性) ================")
    by_year = defaultdict(list)
    for t in trades:
        if t["hits"] == 2 and t["vol_active"]:
            by_year[t["year"]].append(t)
    for yr in sorted(by_year.keys()):
        summarize(f"{yr} 年", by_year[yr])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="6 年跨牛熊因子回测")
    parser.parse_args()
    run_6y_backtest()
