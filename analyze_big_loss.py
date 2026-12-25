"""
大肉（次收 >= +7%）vs 大面（次收 <= -6%）法医级因子归因分析（基于本地 7 年 SQLite 真实数据）
找出“什么特征的票最容易吃大面”，以及“加哪几条防大面盾牌能把大面砍掉一半同时保留大肉”。
"""

from statistics import mean
from config import CFG
from db import init_db, load_daily_k
from indicators import (
    calc_upper_chip_pressure,
    calc_vol_regime,
    check_anti_nuke,
    check_long_leg,
    check_veto_gates,
)
from backtest_6y import DEFAULT_POOL, FEE


def main():
    init_db()
    cache = {sym: (name, load_daily_k(sym)) for sym, name in DEFAULT_POOL}

    # 先统计每天池内平均涨跌幅（模拟大盘/短线昨日情绪环境）
    day_pcts = {}
    for _, (_, bars) in cache.items():
        for b in bars:
            day_pcts.setdefault(b["date"], []).append(b["pct_chg"])
    day_mood = {dt: mean(vs) for dt, vs in day_pcts.items()}

    records = []
    for sym, (name, bars) in cache.items():
        if len(bars) < 80:
            continue
        for i in range(65, len(bars) - 1):
            hist = bars[i - 65: i]
            b0, b1 = bars[i], bars[i + 1]
            prev = hist[-1]
            prev2 = hist[-2]
            if prev["close"] <= 0 or b0["open"] <= 0:
                continue
            gap = (b0["open"] - prev["close"]) / prev["close"] * 100.0
            if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
                continue
            ok_veto, _ = check_veto_gates(hist)
            if not ok_veto:
                continue
            chip, _ = calc_upper_chip_pressure(hist, b0["open"])
            if chip > CFG["chip_hard_max"]:
                continue

            hit_ll, _ = check_long_leg(hist, gap, vol_ratio=5.0, weibi=50.0)
            hit_an, _ = check_anti_nuke(hist, gap, weibi=50.0, prev_broken_board=False)
            if not (hit_ll or hit_an):
                continue

            # 提取 12 个精细技术特征（全部严格 T-1 已知，零未来函数）
            ma5 = mean(x["close"] for x in hist[-5:])
            ma20 = mean(x["close"] for x in hist[-20:])
            bias5 = (b0["open"] - ma5) / ma5 * 100.0
            bias20 = (b0["open"] - ma20) / ma20 * 100.0
            g5 = (prev["close"] - hist[-6]["close"]) / hist[-6]["close"] * 100.0 if hist[-6]["close"] > 0 else 0
            g20 = (prev["close"] - hist[-21]["close"]) / hist[-21]["close"] * 100.0 if hist[-21]["close"] > 0 else 0

            amp = prev["high"] - prev["low"]
            upper_sh = (prev["high"] - max(prev["open"], prev["close"])) / amp * 100.0 if amp > 0 else 0
            lower_sh = (min(prev["open"], prev["close"]) - prev["low"]) / amp * 100.0 if amp > 0 else 0
            prev_body = (prev["close"] - prev["open"]) / prev["open"] * 100.0 if prev["open"] > 0 else 0

            v5 = mean(x["volume"] for x in hist[-6:-1])
            prev_v_ratio = prev["volume"] / v5 if v5 > 0 else 1.0
            prev_mood = day_mood.get(prev["date"], 0.0)
            prev_below_ma5 = int(prev["close"] < ma5)
            prev_big_red = int(prev["pct_chg"] <= -5.0 and prev_v_ratio >= 1.5)  # 昨日放量长阴砸盘

            op = b0["open"]
            d0 = (b0["close"] - op) / op * 100.0
            d1c = (b1["close"] - op) / op * 100.0
            d1h = (b1["high"] - op) / op * 100.0
            records.append({
                "date": b0["date"], "name": name, "gap": gap, "chip": chip * 100,
                "prev_pct": prev["pct_chg"], "prev_body": prev_body, "g5": g5, "g20": g20,
                "bias5": bias5, "bias20": bias20, "upper_sh": upper_sh, "lower_sh": lower_sh,
                "prev_vr": prev_v_ratio, "prev_mood": prev_mood, "below_ma5": prev_below_ma5,
                "big_red_vol": prev_big_red, "d0": d0, "d1c": d1c, "d1h": d1h,
                "hits": int(hit_ll) + int(hit_an),
            })

    meat = [r for r in records if r["d1c"] >= 7.0]
    noodle = [r for r in records if r["d1c"] <= -6.0]
    print(f"7 年冠军池总样本: {len(records)} 笔 | 大肉(≥+7%): {len(meat)} 笔 ({len(meat)/len(records)*100:.1f}%) | 大面(≤-6%): {len(noodle)} 笔 ({len(noodle)/len(records)*100:.1f}%)\n")

    feats = [
        ("gap(%)", "gap"),
        ("昨日涨跌幅(%)", "prev_pct"),
        ("昨日实体(%)", "prev_body"),
        ("近5日涨幅(%)", "g5"),
        ("近20日涨幅(%)", "g20"),
        ("开盘偏离MA5(%)", "bias5"),
        ("开盘偏离MA20(%)", "bias20"),
        ("昨日上影线占比(%)", "upper_sh"),
        ("昨日下影线占比(%)", "lower_sh"),
        ("昨日量能/5日均量", "prev_vr"),
        ("昨日短线情绪均涨(%)", "prev_mood"),
        ("上方10%套牢(%)", "chip"),
    ]
    print(f"{'特征':20s} | {'大肉均值(≥+7%)':>14s} | {'大面均值(≤-6%)':>14s} | {'差值(大面-大肉)':>14s}")
    print("-" * 72)
    for label, k in feats:
        m_v = mean(r[k] for r in meat)
        n_v = mean(r[k] for r in noodle)
        print(f"{label:20s} | {m_v:+14.2f} | {n_v:+14.2f} | {n_v - m_v:+14.2f}")

    # 测试 6 条具体「防大面盾牌」的真实效果！
    print("\n================ 防大面盾牌实测（7年真实数据）================")
    shields = [
        ("无盾牌(当前冠军池)", lambda r: True),
        ("盾1: 踢掉「昨日长上影≥40%」(避开拉高出货)", lambda r: r["upper_sh"] < 40.0),
        ("盾2: 踢掉「5日涨幅≥25%」(避开短线高位退潮)", lambda r: r["g5"] < 25.0),
        ("盾3: 踢掉「开盘偏离MA20≥20%」(避开高乖离接刀)", lambda r: r["bias20"] < 20.0),
        ("盾4: 踢掉「昨日放量长阴(跌≥5%且量≥1.5x)」", lambda r: r["big_red_vol"] == 0),
        ("盾5: 踢掉「昨日情绪暴跌(池均跌≤-2.5%)」", lambda r: r["prev_mood"] > -2.5),
        ("盾6: 组合(5日<25% + 偏离MA20<20% + 上影<40%)", lambda r: r["g5"] < 25.0 and r["bias20"] < 20.0 and r["upper_sh"] < 40.0),
        ("盾7: 组合 + 昨日情绪>-2.5%", lambda r: r["g5"] < 25.0 and r["bias20"] < 20.0 and r["upper_sh"] < 40.0 and r["prev_mood"] > -2.5),
    ]
    for name, fn in shields:
        sub = [r for r in records if fn(r)]
        n = len(sub)
        if n == 0: continue
        nd_rate = sum(1 for r in sub if r["d1c"] <= -6.0) / n * 100
        mt_rate = sum(1 for r in sub if r["d1c"] >= 7.0) / n * 100
        wr = sum(1 for r in sub if r["d1c"] - FEE > 0) / n * 100
        ev = mean(r["d1c"] - FEE for r in sub)
        print(f"  {name:44s} | 样本={n:4d} | 大面率={nd_rate:4.1f}% | 大肉率={mt_rate:4.1f}% | 胜率={wr:4.1f}% | 扣费EV={ev:+5.2f}%")


if __name__ == "__main__":
    main()
