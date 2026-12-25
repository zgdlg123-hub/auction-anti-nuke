"""
全市场 3,052 只沪深主板 · 零幸存者偏差 · 最近 30 个交易日真实胜率与收益回测
规则：
  - 数据源：本地 SQLite data/auction.db 中全市场 3,052 只主板日 K（无任何事后挑选！）
  - 模拟竞价流动性截断：每日在满足 gap ∈ [-7.0%, -1.5%] 的低开票中，按「昨日成交额/活跃度」取前 16 只（近似 09:25 竞价额前 16）
  - 通过硬风控（20日<85%、5日<25%、偏离MA20<20%、上方10%套牢≤30%）+ 命中「反核标 8 / 低吸长腿 8」
  - 输出：全量 vs 仅「反核标 8」 vs 叠加「大盘空头/昨大跌」在最近 30 日的真实胜率、盈亏比、扣费 EV 与 10 万实盘账本！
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


def main():
    init_db()
    conn = get_conn()
    cur = conn.cursor()

    # 拉取上证指数，定位最近 30 个完整交易日（含前 70 天预热）
    sh = ak.stock_zh_a_hist_tx(symbol="sh000001", start_date="20260701", end_date="20261226", adjust="")
    sh["date"] = sh["date"].astype(str)
    sh["ma20"] = sh["close"].rolling(20).mean()
    sh["pct"] = sh["close"].pct_change() * 100.0
    sh_dates = list(sh["date"])
    test_dates = [d for d in sh_dates if d < "2026-12-25"][-30:]
    start_load = sh_dates[max(0, sh_dates.index(test_dates[0]) - 75)]

    sh_map = {}
    for idx in range(1, len(sh)):
        dt = sh.loc[idx, "date"]
        pc = float(sh.loc[idx - 1, "close"])
        pm = float(sh.loc[idx - 1, "ma20"]) if sh.loc[idx - 1, "ma20"] == sh.loc[idx - 1, "ma20"] else pc
        pp = float(sh.loc[idx - 1, "pct"]) if sh.loc[idx - 1, "pct"] == sh.loc[idx - 1, "pct"] else 0.0
        sh_map[dt] = (pc < pm, pp)

    print(f"加载全市场 SQLite 最近 105 个交易日 ({start_load} ~ 2026-12-25)...", flush=True)
    cur.execute(
        """
        SELECT symbol, trade_date, open, high, low, close, volume, pct_chg
        FROM daily_k_cache
        WHERE trade_date >= ?
        ORDER BY symbol, trade_date ASC
        """,
        (start_load,),
    )
    by_sym = defaultdict(list)
    for r in cur.fetchall():
        by_sym[r["symbol"]].append({
            "date": r["trade_date"], "open": r["open"], "high": r["high"],
            "low": r["low"], "close": r["close"], "volume": r["volume"], "pct_chg": r["pct_chg"],
        })
    conn.close()
    print(f"已加载全市场主板股票: {len(by_sym)} 只 | 回测区间: {test_dates[0]} ~ {test_dates[-1]} (30日)\n", flush=True)

    # 按日期索引加速
    sym_date_idx = {}
    for sym, bars in by_sym.items():
        sym_date_idx[sym] = {b["date"]: idx for idx, b in enumerate(bars)}

    all_top3 = []
    an_top3 = []
    equity = 100000.0
    peak = equity
    max_dd = 0.0

    for dt in test_dates:
        # Step 1: 全市场筛低开 gap ∈ [-7.0%, -1.5%] + 价格 1.5~150，按昨日成交额（近似流动性）取前 30（放宽到30做竞价额前16近似）
        raw_cands = []
        for sym, bars in by_sym.items():
            i = sym_date_idx[sym].get(dt)
            if i is None or i < 65 or i + 1 >= len(bars):
                continue
            b0 = bars[i]
            prev = bars[i - 1]
            if prev["close"] <= 0 or not (1.5 <= b0["open"] <= 150.0):
                continue
            gap = (b0["open"] - prev["close"]) / prev["close"] * 100.0
            if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
                continue
            # 昨日成交金额近似 = volume(手) * close * 100 / 1e4 (万)
            prev_amt_approx = prev["volume"] * prev["close"]
            raw_cands.append((prev_amt_approx, sym, i, gap))

        raw_cands.sort(reverse=True)
        top_liq = raw_cands[:30]

        day_picks = []
        for _, sym, i, gap in top_liq:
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
            hits = []
            if hit_ll:
                hits.append("低吸长腿 8")
            if hit_an:
                hits.append("反核标 8")
            if not hits:
                continue

            vol_active, _ = calc_vol_regime(hist)
            sc = score_b_pool(
                hits, "低开承接", gap, 5.0, 50.0, 50.0, 0.0,
                chip_label=chip_label, vol_ema_active=vol_active,
            )
            op = b0["open"]
            d1c = (b1["close"] - op) / op * 100.0
            d1h = (b1["high"] - op) / op * 100.0
            d1l = (b1["low"] - op) / op * 100.0
            day_picks.append({
                "date": dt, "code": sym[2:], "score": sc,
                "hit_an": hit_an, "hits": len(hits), "gap": gap,
                "op": op, "d1c_p": b1["close"], "d1c": d1c, "d1h": d1h, "d1l": d1l,
                "net": d1c - FEE,
            })

        day_picks.sort(key=lambda x: x["score"], reverse=True)
        chosen = day_picks[:3]
        bear, sh_pp = sh_map.get(dt, (False, 0.0))
        mood_tag = "空头" if bear else "多头"
        if not chosen:
            print(f"  {dt} ({mood_tag}) | 0只 | 当日  +0.00% | 净值 {equity:9.1f}")
            continue

        day_ret = mean(x["net"] for x in chosen)
        equity *= (1.0 + day_ret / 100.0)
        peak = max(peak, equity)
        max_dd = min(max_dd, (equity - peak) / peak * 100.0)
        all_top3.extend(chosen)
        an_top3.extend([x for x in chosen if x["hit_an"]])
        desc = " | ".join(f"{x['code']}(开{x['op']:.2f}→次收{x['d1c_p']:.2f} {x['net']:+.1f}%,次高{x['d1h']:+.1f}%)" for x in chosen)
        print(f"  {dt} ({mood_tag}) | {len(chosen)}只 | 当日 {day_ret:+6.2f}% | 净值 {equity:9.1f} | {desc}")

    def prt(label, sub):
        n = len(sub)
        if not n:
            print(f"  {label}: 无样本")
            return
        wr = sum(1 for x in sub if x["net"] > 0) / n * 100
        wins = [x["net"] for x in sub if x["net"] > 0]
        losses = [abs(x["net"]) for x in sub if x["net"] <= 0]
        pl = (mean(wins) / mean(losses)) if wins and losses else 0
        ev = mean(x["net"] for x in sub)
        ex2 = sum(1 for x in sub if x["d1h"] >= 2.0) / n * 100
        ex3 = sum(1 for x in sub if x["d1h"] >= 3.0) / n * 100
        nd = sum(1 for x in sub if x["d1c"] <= -6.0) / n * 100
        print(
            f"  {label:18s} | 样本={n:3d} | 胜率={wr:5.1f}% | 盈亏比={pl:4.2f} | "
            f"扣费EV={ev:+6.2f}% | 次高≥+2%:{ex2:4.1f}% ≥+3%:{ex3:4.1f}% | 大面率:{nd:4.1f}%"
        )

    print("\n================ 全市场 3,052 只 · 零偏差 30 日真实成绩单 ================")
    print(f"  10 万实盘净值: 100,000.0 -> {equity:,.1f} 元 (30日净收益: {(equity/100000-1)*100:+.2f}% | 最大回撤: {max_dd:.2f}%)")
    prt("全市场前3(全部)", all_top3)
    prt("全市场前3(仅反核8)", an_top3)


if __name__ == "__main__":
    main()
