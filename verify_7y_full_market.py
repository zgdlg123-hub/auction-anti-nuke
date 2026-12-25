"""
终极验证：2020~2026 全市场 3,052 只沪深主板 · 489 万根通达信真数据 · 退潮熔断刹车 7 年实测
"""

from collections import defaultdict
from statistics import mean
import time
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


def main():
    t0 = time.perf_counter()
    init_db()
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("SELECT symbol, ltag_wan, free_float_wan FROM stock_finance")
    fin_map = {r["symbol"]: (float(r["ltag_wan"] or 0.0), float(r["free_float_wan"] or 0.0)) for r in cur.fetchall()}

    print("正在加载 SQLite 全市场 3,052 只 × 7 年日 K（约 489 万根）...", flush=True)
    # 按股票流式处理，避免一次性构建过多 dict 占内存
    cur.execute("SELECT DISTINCT symbol FROM daily_k_cache ORDER BY symbol")
    symbols = [r["symbol"] for r in cur.fetchall()]

    # daily_cands[date] -> list of (prev_amt_approx, score, hit_an, d1c, d1h, net)
    daily_cands = defaultdict(list)

    for s_idx, sym in enumerate(symbols, 1):
        ltag_wan, ff_wan = fin_map.get(sym, (0.0, 0.0))
        cur.execute(
            "SELECT trade_date, open, high, low, close, volume, pct_chg FROM daily_k_cache WHERE symbol=? ORDER BY trade_date ASC",
            (sym,),
        )
        rows = cur.fetchall()
        n = len(rows)
        if n < 70:
            continue
        bars = [
            {
                "date": r[0], "open": r[1], "high": r[2], "low": r[3],
                "close": r[4], "volume": r[5], "pct_chg": r[6],
            }
            for r in rows
        ]
        for i in range(65, n - 1):
            b0 = bars[i]
            prev = bars[i - 1]
            op = b0["open"]
            pc = prev["close"]
            if pc <= 0 or op < 1.5 or op > 150.0:
                continue
            gap = (op - pc) / pc * 100.0
            if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
                continue
            if ltag_wan > 0:
                fmv_yi = (ltag_wan * op) / 10000.0
                if fmv_yi < 8.0 or fmv_yi > 800.0:
                    continue

            hist = bars[i - 65: i]
            ok_veto, _ = check_veto_gates(hist, open_price=op)
            if not ok_veto:
                continue
            chip, chip_label = calc_upper_chip_pressure(hist, op)
            if chip > CFG["chip_hard_max"]:
                continue
            hit_ll, _ = check_long_leg(hist, gap, vol_ratio=5.0, weibi=50.0)
            hit_an, _ = check_anti_nuke(hist, gap, weibi=50.0, prev_broken_board=False)
            if not (hit_ll or hit_an):
                continue

            hits = (["低吸长腿 8"] if hit_ll else []) + (["反核标 8"] if hit_an else [])
            vol_active, _ = calc_vol_regime(hist)
            sc = score_b_pool(hits, "低开承接", gap, 5.0, 50.0, 50.0, 0.0, chip_label=chip_label, vol_ema_active=vol_active)
            b1 = bars[i + 1]
            d1c = (b1["close"] - op) / op * 100.0
            d1h = (b1["high"] - op) / op * 100.0
            prev_amt = prev["volume"] * pc
            daily_cands[b0["date"]].append((prev_amt, sc, hit_an, d1c, d1h, d1c - FEE))

        if s_idx % 600 == 0 or s_idx == len(symbols):
            print(f"  已扫描 {s_idx}/{len(symbols)} 只 | 耗时 {time.perf_counter() - t0:.1f}s", flush=True)

    conn.close()
    dates = sorted(daily_cands.keys())
    print(f"\n扫描完成！共覆盖 {len(dates)} 个交易日 ({dates[0]} ~ {dates[-1]})，总耗时 {time.perf_counter() - t0:.1f}s\n")

    def simulate(use_brake=False, only_an=False):
        equity = 100000.0
        peak = equity
        max_dd = 0.0
        prev_ret = 0.0
        skip_days = 0
        all_tr = []
        by_year = defaultdict(list)

        for dt in dates:
            if use_brake and prev_ret <= -4.0:
                skip_days += 1
                prev_ret = 0.0
                continue
            # 模拟竞价流动性截断：先按昨日成交额取前 30，再按 B 池指数取前 3
            liq = sorted(daily_cands[dt], key=lambda x: x[0], reverse=True)[:30]
            if only_an:
                liq = [x for x in liq if x[2]]
            liq.sort(key=lambda x: x[1], reverse=True)
            chosen = liq[:3]
            if not chosen:
                prev_ret = 0.0
                continue
            dr = mean(x[5] for x in chosen)
            equity *= (1.0 + dr / 100.0)
            peak = max(peak, equity)
            max_dd = min(max_dd, (equity - peak) / peak * 100.0)
            all_tr.extend(chosen)
            by_year[dt[:4]].extend(chosen)
            prev_ret = dr

        n = len(all_tr)
        wr = sum(1 for x in all_tr if x[5] > 0) / n * 100 if n else 0
        ev = mean(x[5] for x in all_tr) if n else 0
        wins = [x[5] for x in all_tr if x[5] > 0]
        losses = [abs(x[5]) for x in all_tr if x[5] <= 0]
        pl = (mean(wins) / mean(losses)) if wins and losses else 0
        nd = sum(1 for x in all_tr if x[3] <= -6.0) / n * 100 if n else 0
        ex2 = sum(1 for x in all_tr if x[4] >= 2.0) / n * 100 if n else 0
        return equity, max_dd, skip_days, n, wr, pl, ev, ex2, nd, by_year

    print("================ 2020~2026 全市场 3,052 只终极 7 年总表 ================")
    for label, use_brake, only_an in [
        ("1. 无刹车 · 全部前3", False, False),
        ("2. 加退潮熔断刹车 · 全部前3", True, False),
        ("3. 加退潮熔断刹车 · 仅反核8前3", True, True),
    ]:
        eq, mdd, sk, n, wr, pl, ev, ex2, nd, by_yr = simulate(use_brake, only_an)
        print(
            f"  {label:28s} | 笔数 {n:4d} | 休战 {sk:3d}天 | 胜率 {wr:4.1f}% | 盈亏比 {pl:4.2f} | "
            f"扣费EV {ev:+5.2f}% | 可走≥+2% {ex2:4.1f}% | 大面 {nd:4.1f}% | 最大回撤 {mdd:6.2f}% | 10万净值 {eq:,.0f}"
        )
        if label.startswith("2."):
            print("\n  --- 「2. 加退潮熔断刹车 · 全部前3」分年份成绩 ---")
            for yr in sorted(by_yr.keys()):
                sub = by_yr[yr]
                yn = len(sub)
                ywr = sum(1 for x in sub if x[5] > 0) / yn * 100
                yev = mean(x[5] for x in sub)
                ynd = sum(1 for x in sub if x[3] <= -6.0) / yn * 100
                print(f"    {yr} 年 | 笔数 {yn:3d} | 胜率 {ywr:4.1f}% | 扣费EV {yev:+5.2f}% | 大面率 {ynd:4.1f}%")
            print()


if __name__ == "__main__":
    main()
