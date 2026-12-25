"""
去幸存者偏差 · 有条件 vs 无条件 6~7 年全面 A/B 检验
核心原则：
  - 剔除之前手动选出的 24 只热门票，仅使用 SQLite 里随机抽取的普通沪深主板股进行盲测！
  - 同时把「无条件基线」与「逐层加条件」并排对比，并且切分 2020~2024 vs 2025~2026 样本外！
"""

from statistics import mean
import akshare as ak
from db import get_conn, init_db, load_daily_k
from indicators import (
    calc_upper_chip_pressure,
    check_anti_nuke,
    check_long_leg,
    check_veto_gates,
)
from backtest_6y import DEFAULT_POOL, FEE


def main():
    init_db()
    hot_set = {s for s, _ in DEFAULT_POOL}

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT symbol FROM daily_k_cache GROUP BY symbol HAVING COUNT(*) >= 500")
    all_cached = [r["symbol"] for r in cur.fetchall()]
    conn.close()

    unbiased_syms = [s for s in all_cached if s not in hot_set]
    print(f"SQLite 总入库股数: {len(all_cached)} 只 | 剔除24只热门后「纯随机无偏主板样本」: {len(unbiased_syms)} 只")
    if not unbiased_syms:
        print("请先运行: python sync_6y_pool.py --limit 120")
        return

    # 拉取上证指数 7 年日 K
    sh = ak.stock_zh_a_hist_tx(symbol="sh000001", start_date="20200101", end_date="20261226", adjust="")
    sh["date"] = sh["date"].astype(str)
    sh["ma20"] = sh["close"].rolling(20).mean()
    sh["pct"] = sh["close"].pct_change() * 100.0
    sh_map = {}
    for idx in range(1, len(sh)):
        dt = sh.loc[idx, "date"]
        pc = float(sh.loc[idx - 1, "close"])
        pm = float(sh.loc[idx - 1, "ma20"]) if sh.loc[idx - 1, "ma20"] == sh.loc[idx - 1, "ma20"] else pc
        pp = float(sh.loc[idx - 1, "pct"]) if sh.loc[idx - 1, "pct"] == sh.loc[idx - 1, "pct"] else 0.0
        sh_map[dt] = (pc < pm, pp)

    # 在纯随机无偏主板样本上提取全部低开候选 (gap ∈ [-10.3%, -0.5%])
    rows = []
    for sym in unbiased_syms:
        bars = load_daily_k(sym)
        if len(bars) < 80:
            continue
        for i in range(65, len(bars) - 1):
            hist = bars[i - 65: i]
            b0, b1 = bars[i], bars[i + 1]
            prev = hist[-1]
            if prev["close"] <= 0 or b0["open"] <= 0:
                continue
            gap = (b0["open"] - prev["close"]) / prev["close"] * 100.0
            if not (-10.3 <= gap <= -0.5):
                continue

            # 临时用宽松 gap 跑两套公式，记录所有原始特征，后面统一做有/无条件 A/B 对比
            # 检查 20 日涨幅、5 日涨幅、MA20 偏离、筹码
            ok_veto, _ = check_veto_gates(hist)
            ma20 = mean(x["close"] for x in hist[-20:])
            bias20 = (b0["open"] - ma20) / ma20 * 100.0
            g5 = (prev["close"] - hist[-6]["close"]) / hist[-6]["close"] * 100.0 if hist[-6]["close"] > 0 else 0
            chip, _ = calc_upper_chip_pressure(hist, b0["open"])

            # 用原宽区间检查公式命中
            hit_ll = False
            hit_an = False
            # 长腿形态：近10日大阳>=6% + 未破位<-18% + 近5日下影>=25%
            recent10 = hist[-10:]
            if any(x["pct_chg"] >= 6.0 for x in recent10):
                mx = max(x["high"] for x in recent10)
                pb = (prev["close"] - mx) / mx * 100.0 if mx > 0 else 0
                if pb >= -18.0:
                    def lsh(b):
                        a = b["high"] - b["low"]
                        return (min(b["open"], b["close"]) - b["low"]) / a if a > 0 else 0
                    if any(lsh(x) >= 0.25 for x in hist[-5:]):
                        hit_ll = True

            # 反核形态：昨跌<=-4% 或 2日<=-5.5% 或 昨大涨>=7% 或 20日>=25%且昨阳>=3.5%
            g20 = (prev["close"] - hist[-21]["close"]) / hist[-21]["close"] * 100.0 if hist[-21]["close"] > 0 else 0
            two_d = prev["pct_chg"] + hist[-2]["pct_chg"]
            if (prev["pct_chg"] <= -4.0 or two_d <= -5.5 or prev["pct_chg"] >= 7.0 or (g20 >= 25.0 and prev["pct_chg"] >= 3.5)):
                if gap >= -7.0:
                    hit_an = True

            if not (hit_ll or hit_an):
                continue

            op = b0["open"]
            d1c = (b1["close"] - op) / op * 100.0
            d1h = (b1["high"] - op) / op * 100.0
            bear, sh_pp = sh_map.get(b0["date"], (False, 0.0))

            rows.append({
                "year": int(b0["date"][:4]),
                "gap": gap,
                "hit_ll": hit_ll,
                "hit_an": hit_an,
                "ok_veto": ok_veto,
                "chip": chip,
                "g5": g5,
                "bias20": bias20,
                "bear": bear,
                "sh_drop": sh_pp <= -0.8,
                "net": d1c - FEE,
                "d1c": d1c,
                "d1h": d1h,
            })

    print(f"纯随机主板 7 年共触发候选: {len(rows):,} 笔\n")

    configs = [
        ("A. 无任何条件 (全命中 + gap[-10.3,-0.5])", lambda r: True),
        ("B. 仅加 gap ∈ [-7.0%, -1.5%]", lambda r: -7.0 <= r["gap"] <= -1.5),
        ("C. B + 上方10%筹码套牢 ≤ 30%", lambda r: -7.0 <= r["gap"] <= -1.5 and r["chip"] <= 0.30),
        ("D. C + 防大面双盾(5日<25% & bias20<20%)", lambda r: -7.0 <= r["gap"] <= -1.5 and r["chip"] <= 0.30 and r["ok_veto"] and r["g5"] < 25.0 and r["bias20"] < 20.0),
        ("E. D + 仅看「反核标 8」", lambda r: -7.0 <= r["gap"] <= -1.5 and r["chip"] <= 0.30 and r["ok_veto"] and r["g5"] < 25.0 and r["bias20"] < 20.0 and r["hit_an"]),
        ("F. E + 仅大盘空头(上证<MA20)", lambda r: -7.0 <= r["gap"] <= -1.5 and r["chip"] <= 0.30 and r["ok_veto"] and r["g5"] < 25.0 and r["bias20"] < 20.0 and r["hit_an"] and r["bear"]),
        ("G. E + 仅大盘昨日大跌(≤-0.8%)", lambda r: -7.0 <= r["gap"] <= -1.5 and r["chip"] <= 0.30 and r["ok_veto"] and r["g5"] < 25.0 and r["bias20"] < 20.0 and r["hit_an"] and r["sh_drop"]),
    ]

    print(f"{'策略版本 (纯随机无偏主板股)':42s} | {'7年笔数':>6s} | {'胜率':>5s} | {'盈亏比':>5s} | {'扣费EV':>7s} | {'大面率':>5s} | {'25-26样本外EV':>12s}")
    print("-" * 108)
    for name, fn in configs:
        sub = [r for r in rows if fn(r)]
        n = len(sub)
        if n == 0:
            continue
        wr = sum(1 for r in sub if r["net"] > 0) / n * 100
        ev = mean(r["net"] for r in sub)
        wins = [r["net"] for r in sub if r["net"] > 0]
        losses = [abs(r["net"]) for r in sub if r["net"] <= 0]
        pl = (mean(wins) / mean(losses)) if wins and losses else 0
        nd = sum(1 for r in sub if r["d1c"] <= -6.0) / n * 100
        oos = [r for r in sub if r["year"] >= 2025]
        oos_ev = f"{mean(r['net'] for r in oos):+6.2f}%({len(oos)})" if oos else "  --"
        print(f"{name:42s} | {n:6d} | {wr:4.1f}% | {pl:5.2f} | {ev:+6.2f}% | {nd:4.1f}% | {oos_ev:>12s}")


if __name__ == "__main__":
    main()
