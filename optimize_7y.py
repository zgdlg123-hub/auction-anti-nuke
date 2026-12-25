"""
7 年本地 SQLite 缓存自动网格寻优（带 2020~2024 样本内训练 + 2025~2026 样本外验证，防过拟合！）
寻优维度：
  1. gap 区间 (gap_low, gap_high)
  2. 重套牢剔除线 (chip_max: 上方 10% 套牢盘上限)
  3. 信号类型 (全部命中 vs 仅双中)
  4. 次日止盈纪律 (死拿次收 vs 触及 +3% / +4% / +5% / +6% 兑现，未触及则次收出)
"""

from typing import Dict, List, Tuple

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


def extract_all_candidates() -> List[Dict]:
    init_db()
    rows = []
    for sym, name in DEFAULT_POOL:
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
            ok_veto, _ = check_veto_gates(hist)
            if not ok_veto:
                continue

            hit_ll, _ = check_long_leg(hist, gap, vol_ratio=5.0, weibi=50.0)
            hit_an, _ = check_anti_nuke(hist, gap, weibi=50.0, prev_broken_board=False)
            hit_cnt = int(hit_ll) + int(hit_an)
            if hit_cnt == 0:
                continue

            chip_ratio, _ = calc_upper_chip_pressure(hist, b0["open"])
            vol_active, _ = calc_vol_regime(hist)
            op = b0["open"]
            rows.append({
                "date": b0["date"],
                "year": int(b0["date"][:4]),
                "gap": gap,
                "hit_cnt": hit_cnt,
                "chip": chip_ratio,
                "vol_active": vol_active,
                "d1o": (b1["open"] - op) / op * 100.0,
                "d1h": (b1["high"] - op) / op * 100.0,
                "d1l": (b1["low"] - op) / op * 100.0,
                "d1c": (b1["close"] - op) / op * 100.0,
            })
    return rows


def sim_return(t: Dict, tp: float) -> float:
    """
    模拟次日收益（无未来函数）：
      - tp == 0: 死拿到次日收盘
      - tp > 0 : 次日如果开盘已 >= tp，按次日开盘价兑现（跳空高开直接卖）；
                 否则若次日最高 >= tp，按 tp 挂单止盈成交；
                 否则拿至次日收盘兑现。
    """
    if tp <= 0:
        gross = t["d1c"]
    else:
        if t["d1o"] >= tp:
            gross = t["d1o"]
        elif t["d1h"] >= tp:
            gross = tp
        else:
            gross = t["d1c"]
    return gross - FEE


def eval_group(sub: List[Dict], tp: float) -> Tuple[int, float, float, float]:
    n = len(sub)
    if n == 0:
        return 0, 0.0, 0.0, 0.0
    rets = [sim_return(t, tp) for t in sub]
    wr = sum(1 for r in rets if r > 0) / n * 100.0
    ev = sum(rets) / n
    wins = [r for r in rets if r > 0]
    losses = [abs(r) for r in rets if r <= 0]
    pl = (sum(wins) / len(wins)) / (sum(losses) / len(losses)) if wins and losses else 0.0
    return n, wr, pl, ev


def main():
    all_rows = extract_all_candidates()
    train_rows = [r for r in all_rows if r["year"] <= 2024]
    test_rows = [r for r in all_rows if r["year"] >= 2025]
    print(f"加载完成：7 年总候选 {len(all_rows)} 笔（训练期 2020~2024: {len(train_rows)} 笔 | 样本外 2025~2026: {len(test_rows)} 笔）")

    gap_ranges = [
        (-10.3, -0.5),
        (-8.0, -1.0),
        (-7.0, -1.5),
        (-6.5, -2.0),
        (-6.0, -2.5),
        (-5.5, -1.5),
        (-5.0, -1.0),
    ]
    chip_caps = [1.0, 0.45, 0.40, 0.35, 0.30]
    hit_modes = [1, 2]  # 1=全部命中, 2=仅双中
    tp_targets = [0.0, 3.0, 4.0, 5.0, 6.0, 8.0]

    results = []
    for gl, gh in gap_ranges:
        for cmax in chip_caps:
            for hmin in hit_modes:
                tr_sub = [
                    r for r in train_rows
                    if gl <= r["gap"] <= gh and r["chip"] <= cmax and r["hit_cnt"] >= hmin
                ]
                te_sub = [
                    r for r in test_rows
                    if gl <= r["gap"] <= gh and r["chip"] <= cmax and r["hit_cnt"] >= hmin
                ]
                if len(tr_sub) < 120 or len(te_sub) < 40:
                    continue
                for tp in tp_targets:
                    tr_n, tr_wr, tr_pl, tr_ev = eval_group(tr_sub, tp)
                    te_n, te_wr, te_pl, te_ev = eval_group(te_sub, tp)
                    all_n, all_wr, all_pl, all_ev = eval_group(tr_sub + te_sub, tp)
                    # 按训练期 EV 排序，杜绝偷看样本外选参
                    results.append({
                        "gap": f"[{gl:.1f}%,{gh:.1f}%]",
                        "chip": "不限" if cmax >= 1.0 else f"≤{int(cmax*100)}%",
                        "hits": "双中" if hmin == 2 else "全部",
                        "tp": "次收" if tp == 0 else f"+{int(tp)}%止盈",
                        "tr_n": tr_n, "tr_wr": tr_wr, "tr_pl": tr_pl, "tr_ev": tr_ev,
                        "te_n": te_n, "te_wr": te_wr, "te_pl": te_pl, "te_ev": te_ev,
                        "all_n": all_n, "all_wr": all_wr, "all_pl": all_pl, "all_ev": all_ev,
                    })

    # 基线参考
    bn, bwr, bpl, bev = eval_group(train_rows, 0.0)
    tn, twr, tpl, tev = eval_group(test_rows, 0.0)
    print(f"\n[基线: 全部命中 + [-10.3%,-0.5%] + 不限筹码 + 拿次收]")
    print(f"  训练期(2020-24): 样本={bn} 胜率={bwr:.1f}% 盈亏比={bpl:.2f} 扣费EV={bev:+.2f}%")
    print(f"  样本外(2025-26): 样本={tn} 胜率={twr:.1f}% 盈亏比={tpl:.2f} 扣费EV={tev:+.2f}%")

    # 按训练期 EV 降序取前 12 名，再看它们在样本外(2025-26)的真实表现！
    results.sort(key=lambda x: x["tr_ev"], reverse=True)
    print("\n================ 训练期 Top 10 参数组合（附样本外 2025-26 真实验证）================")
    print("排名  gap区间          筹码上限  信号  止盈      | 训练(20-24) 笔数 胜率  盈亏比   EV   | 样本外(25-26) 笔数 胜率  盈亏比   EV")
    for idx, r in enumerate(results[:10], 1):
        print(
            f" #{idx:2d}  {r['gap']:15s} {r['chip']:6s}  {r['hits']:2s}  {r['tp']:7s} "
            f"| {r['tr_n']:4d} {r['tr_wr']:5.1f}% {r['tr_pl']:4.2f} {r['tr_ev']:+6.2f}% "
            f"| {r['te_n']:4d} {r['te_wr']:5.1f}% {r['te_pl']:4.2f} {r['te_ev']:+6.2f}%"
        )

    # 额外输出：单维度消融（只看 gap 区间、只看筹码上限、只看止盈点，避免交互过拟合）
    print("\n================ 单维度边际效果（7年全量，仅双中）================")
    both_all = [r for r in all_rows if r["hit_cnt"] == 2]
    print("【按 gap 区间】")
    for gl, gh in [(-10.3, -5.0), (-5.0, -3.0), (-3.0, -1.5), (-1.5, -0.5)]:
        sub = [r for r in both_all if gl <= r["gap"] < gh]
        n, wr, pl, ev = eval_group(sub, 0.0)
        print(f"  gap [{gl:5.1f}%, {gh:4.1f}%) : 样本={n:3d} | 胜率={wr:5.1f}% | 盈亏比={pl:4.2f} | 次收EV={ev:+6.2f}%")

    print("【按上方10%套牢盘】")
    for lo, hi in [(0.0, 0.25), (0.25, 0.35), (0.35, 0.45), (0.45, 1.0)]:
        sub = [r for r in both_all if lo <= r["chip"] < hi]
        n, wr, pl, ev = eval_group(sub, 0.0)
        print(f"  套牢 [{int(lo*100):2d}%, {int(hi*100):3d}%) : 样本={n:3d} | 胜率={wr:5.1f}% | 盈亏比={pl:4.2f} | 次收EV={ev:+6.2f}%")

    print("【按次日止盈策略】")
    for tp in [0.0, 3.0, 4.0, 5.0, 6.0, 8.0]:
        n, wr, pl, ev = eval_group(both_all, tp)
        lbl = "死拿次日收盘" if tp == 0 else f"次日挂+{int(tp)}%止盈"
        print(f"  {lbl:12s} : 样本={n:3d} | 胜率={wr:5.1f}% | 盈亏比={pl:4.2f} | 扣费EV={ev:+6.2f}%")


if __name__ == "__main__":
    main()
