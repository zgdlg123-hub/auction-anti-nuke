"""
冠军参数（gap ∈ [-7.0%, -1.5%] + 上方10%套牢筹码 ≤ 30%）最近 30 个交易日逐笔实盘账本模拟
规则：
  - 初始本金：100,000 元
  - 每日最多买排名前 3 只（等权分配仓位，比如当天出 2 只则每只半仓、出 3 只则各 1/3 仓；无票则空仓）
  - 买入价：当日开盘价；卖出价：次日收盘价（同时列示次日最高/最低价供参考）
  - 严格扣除双边交易摩擦（佣金+印花税+滑点 = 0.15%）
"""

from config import CFG
from db import init_db, load_daily_k
from indicators import (
    calc_upper_chip_pressure,
    calc_vol_regime,
    check_anti_nuke,
    check_long_leg,
    check_veto_gates,
    score_b_pool,
)
from backtest_6y import DEFAULT_POOL, FEE


def main():
    init_db()
    cache = {sym: (name, load_daily_k(sym)) for sym, name in DEFAULT_POOL}
    all_dates = sorted(list({b["date"] for _, bars in cache.values() for b in bars}))
    test_dates = [d for d in all_dates if d < "2026-12-25"][-30:]

    equity = 100000.0
    peak = equity
    max_dd = 0.0
    all_trades = []
    daily_logs = []

    for dt in test_dates:
        picks = []
        for sym, (name, bars) in cache.items():
            idx_list = [i for i, b in enumerate(bars) if b["date"] == dt]
            if not idx_list:
                continue
            i = idx_list[0]
            if i < 65 or i + 1 >= len(bars):
                continue
            hist = bars[i - 65: i]
            b0, b1 = bars[i], bars[i + 1]
            prev = hist[-1]
            if prev["close"] <= 0 or b0["open"] <= 0:
                continue
            gap = (b0["open"] - prev["close"]) / prev["close"] * 100.0
            if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
                continue
            ok_veto, _ = check_veto_gates(hist)
            if not ok_veto:
                continue
            chip_ratio, chip_label = calc_upper_chip_pressure(hist, b0["open"])
            if chip_ratio > CFG["chip_hard_max"]:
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
            d1h = (b1["high"] - op) / op * 100.0
            d1l = (b1["low"] - op) / op * 100.0
            d1c = (b1["close"] - op) / op * 100.0
            net = d1c - FEE
            picks.append({
                "date": dt, "code": sym[2:], "name": name, "score": sc,
                "hits": "+".join("长腿" if "长腿" in h else "反核" for h in hits),
                "gap": gap, "chip": chip_ratio * 100.0,
                "op": op, "d0c": b0["close"], "d1h_p": b1["high"], "d1c_p": b1["close"],
                "d1h": d1h, "d1l": d1l, "d1c": d1c, "net": net,
            })

        picks.sort(key=lambda x: x["score"], reverse=True)
        chosen = picks[:3]  # 每日最多分散买前 3 只
        if not chosen:
            daily_logs.append((dt, 0, 0.0, equity, "空仓观望"))
            continue

        day_ret = sum(t["net"] for t in chosen) / len(chosen)
        equity *= (1.0 + day_ret / 100.0)
        peak = max(peak, equity)
        dd = (equity - peak) / peak * 100.0
        max_dd = min(max_dd, dd)

        all_trades.extend(chosen)
        desc = " | ".join(
            f"{t['name']}(开{t['op']:.2f}→次收{t['d1c_p']:.2f} {t['net']:+.1f}%,次高{t['d1h']:+.1f}%)"
            for t in chosen
        )
        daily_logs.append((dt, len(chosen), day_ret, equity, desc))

    print(f"=== 冠军参数最近 30 日实盘账本 ({test_dates[0]} ~ {test_dates[-1]}) ===")
    print(f"参数: gap ∈ [{CFG['gap_min']}%, {CFG['gap_max']}%] | 上方10%套牢 ≤ {int(CFG['chip_hard_max']*100)}% | 每日最多买前3只 | 扣费 {FEE}%\n")
    for dt, cnt, dr, eq, desc in daily_logs:
        if cnt == 0:
            print(f"  {dt} | 0只 | 当日  +0.00% | 净值 {eq:9.1f} | 空仓")
        else:
            print(f"  {dt} | {cnt}只 | 当日 {dr:+6.2f}% | 净值 {eq:9.1f} | {desc}")

    n = len(all_trades)
    wins = [t["net"] for t in all_trades if t["net"] > 0]
    losses = [abs(t["net"]) for t in all_trades if t["net"] <= 0]
    wr = len(wins) / n * 100.0 if n else 0.0
    pl = (sum(wins) / len(wins)) / (sum(losses) / len(losses)) if wins and losses else 0.0
    ev = sum(t["net"] for t in all_trades) / n if n else 0.0
    ex2 = sum(1 for t in all_trades if t["d1h"] >= 2.0) / n * 100.0 if n else 0.0
    ex3 = sum(1 for t in all_trades if t["d1h"] >= 3.0) / n * 100.0 if n else 0.0

    print("\n================ 30 日实盘账本最终汇总 ================")
    print(f"  初始资金: 100,000.0 元  -->  期末资金: {equity:,.1f} 元  (累计净收益: {(equity/100000-1)*100:+.2f}%)")
    print(f"  期间最大回撤: {max_dd:.2f}% | 总成交笔数: {n} 笔 (30天内有票 {sum(1 for x in daily_logs if x[1]>0)} 天 / 空仓 {sum(1 for x in daily_logs if x[1]==0)} 天)")
    print(f"  单笔次收胜率: {wr:.1f}% ({len(wins)}盈/{len(losses)}亏) | 盈亏比: {pl:.2f} | 单笔扣费 EV: {ev:+.2f}%")
    print(f"  次日盘中曾 ≥ +2% 占比: {ex2:.1f}% | ≥ +3% 占比: {ex3:.1f}%")


if __name__ == "__main__":
    main()
