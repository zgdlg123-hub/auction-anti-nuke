"""
全市场 3,052 只沪深主板 · 489 万根通达信真数据 · 流通市值过滤 + 退潮熔断刹车 终极 30 日对比
"""

from collections import defaultdict
from statistics import mean
import akshare as ak
from config import CFG
from db import get_conn, init_db
from indicators import (
    calc_upper_chip_pressure,
    calc_vol_regime,
    check_anti_nuke,
    check_long_leg,
    check_veto_gates,
    score_b_pool,
)

FEE = 0.15


def run_sim(daily_picks_map, test_dates, use_brake=False, only_an=False):
    equity = 100000.0
    peak = equity
    max_dd = 0.0
    trades = []
    prev_day_ret = 0.0
    skip_days = 0

    for dt in test_dates:
        if use_brake and prev_day_ret <= -4.0:
            skip_days += 1
            prev_day_ret = 0.0  # 刹车休息一天后恢复观察
            continue
        cands = daily_picks_map[dt]
        if only_an:
            cands = [x for x in cands if x["hit_an"]]
        chosen = cands[:3]
        if not chosen:
            prev_day_ret = 0.0
            continue
        dr = mean(x["net"] for x in chosen)
        equity *= (1.0 + dr / 100.0)
        peak = max(peak, equity)
        max_dd = min(max_dd, (equity - peak) / peak * 100.0)
        trades.extend(chosen)
        prev_day_ret = dr

    n = len(trades)
    wr = sum(1 for x in trades if x["net"] > 0) / n * 100 if n else 0
    ev = mean(x["net"] for x in trades) if n else 0
    wins = [x["net"] for x in trades if x["net"] > 0]
    losses = [abs(x["net"]) for x in trades if x["net"] <= 0]
    pl = (mean(wins) / mean(losses)) if wins and losses else 0
    nd = sum(1 for x in trades if x["d1c"] <= -6.0) / n * 100 if n else 0
    ex2 = sum(1 for x in trades if x["d1h"] >= 2.0) / n * 100 if n else 0
    return {
        "equity": equity, "ret_pct": (equity / 100000.0 - 1.0) * 100.0,
        "max_dd": max_dd, "n": n, "skip_days": skip_days,
        "wr": wr, "pl": pl, "ev": ev, "nd": nd, "ex2": ex2,
    }


def main():
    init_db()
    conn = get_conn()
    cur = conn.cursor()

    # 读取通达信本地流通A股 (万股)
    cur.execute("SELECT symbol, ltag_wan, hy_code FROM stock_finance")
    fin_map = {r["symbol"]: (float(r["ltag_wan"] or 0.0), r["hy_code"]) for r in cur.fetchall()}

    sh = ak.stock_zh_a_hist_tx(symbol="sh000001", start_date="20260701", end_date="20261226", adjust="")
    sh["date"] = sh["date"].astype(str)
    sh_dates = list(sh["date"])
    test_dates = [d for d in sh_dates if d < "2026-12-25"][-30:]
    start_load = sh_dates[max(0, sh_dates.index(test_dates[0]) - 75)]

    cur.execute(
        "SELECT symbol, trade_date, open, high, low, close, volume, pct_chg FROM daily_k_cache WHERE trade_date >= ? ORDER BY symbol, trade_date ASC",
        (start_load,),
    )
    by_sym = defaultdict(list)
    for r in cur.fetchall():
        by_sym[r["symbol"]].append({
            "date": r["trade_date"], "open": r["open"], "high": r["high"],
            "low": r["low"], "close": r["close"], "volume": r["volume"], "pct_chg": r["pct_chg"],
        })
    conn.close()

    sym_date_idx = {s: {b["date"]: idx for idx, b in enumerate(bars)} for s, bars in by_sym.items()}
    daily_picks_map = {}

    for dt in test_dates:
        raw_cands = []
        for sym, bars in by_sym.items():
            i = sym_date_idx[sym].get(dt)
            if i is None or i < 65 or i + 1 >= len(bars):
                continue
            b0, prev = bars[i], bars[i - 1]
            if prev["close"] <= 0 or not (1.5 <= b0["open"] <= 150.0):
                continue
            ltag_wan, _ = fin_map.get(sym, (0.0, ""))
            if ltag_wan > 0:
                fmv_yi = (ltag_wan * b0["open"]) / 10000.0
                if not (8.0 <= fmv_yi <= 800.0):
                    continue
            gap = (b0["open"] - prev["close"]) / prev["close"] * 100.0
            if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
                continue
            prev_amt_approx = prev["volume"] * prev["close"]
            raw_cands.append((prev_amt_approx, sym, i, gap))

        raw_cands.sort(reverse=True)
        day_picks = []
        for _, sym, i, gap in raw_cands[:30]:
            bars = by_sym[sym]
            hist = bars[i - 65: i]
            b0, b1 = bars[i], bars[i + 1]
            ok_veto, _ = check_veto_gates(hist, open_price=b0["open"])
            if not ok_veto:
                continue
            chip, chip_label = calc_upper_chip_pressure(hist, b0["open"])
            if chip > CFG["chip_hard_max"]:
                continue
            hit_ll, _ = check_long_leg(hist, gap, vol_ratio=5.0, weibi=50.0)
            hit_an, _ = check_anti_nuke(hist, gap, weibi=50.0, prev_broken_board=False)
            hits = (["低吸长腿 8"] if hit_ll else []) + (["反核标 8"] if hit_an else [])
            if not hits:
                continue
            vol_active, _ = calc_vol_regime(hist)
            sc = score_b_pool(hits, "低开承接", gap, 5.0, 50.0, 50.0, 0.0, chip_label=chip_label, vol_ema_active=vol_active)
            op = b0["open"]
            d1c = (b1["close"] - op) / op * 100.0
            d1h = (b1["high"] - op) / op * 100.0
            day_picks.append({
                "date": dt, "code": sym[2:], "score": sc, "hit_an": hit_an,
                "d1c": d1c, "d1h": d1h, "net": d1c - FEE,
            })
        day_picks.sort(key=lambda x: x["score"], reverse=True)
        daily_picks_map[dt] = day_picks

    print(f"=== 全市场 3,052 只 + 通达信股本过滤（8~800亿）· 30 日实测 ({test_dates[0]} ~ {test_dates[-1]}) ===")
    for label, use_brake, only_an in [
        ("1. 无刹车 · 全部前3", False, False),
        ("2. 加退潮熔断刹车 · 全部前3", True, False),
        ("3. 加退潮熔断刹车 · 仅反核8前3", True, True),
    ]:
        r = run_sim(daily_picks_map, test_dates, use_brake=use_brake, only_an=only_an)
        print(
            f"  {label:28s} | 期末 {r['equity']:9,.1f} ({r['ret_pct']:+6.2f}%) | "
            f"最大回撤 {r['max_dd']:6.2f}% | 休战 {r['skip_days']}天 | "
            f"笔数 {r['n']:2d} | 胜率 {r['wr']:4.1f}% | 盈亏比 {r['pl']:4.2f} | "
            f"EV {r['ev']:+5.2f}% | 可走≥+2% {r['ex2']:4.1f}% | 大面 {r['nd']:4.1f}%"
        )


if __name__ == "__main__":
    main()
