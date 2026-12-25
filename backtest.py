"""
B 池（低开反核 / 长腿低吸）30~60 日历史回测脚本
统计口径：
  - 买入假设：集合竞价开盘价买入
  - 卖出假设：次日收盘卖出（可调），扣除双边手续费+印花税+滑点（默认 0.15%）
  - 输出：B 池前 5（全量） vs 「深洗✓」过滤子集的 胜率、盈亏比、扣费 EV、样本数

用法：
  python backtest.py --demo --days 45
  python backtest.py --live --days 45
"""

import argparse
import json
import os
import random
from datetime import datetime, timedelta
from typing import Dict, List

FEE_ROUND_TRIP_PCT = 0.15  # 往返费用+印花税+滑点近似 (%)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_JSON = os.path.join(BASE_DIR, "output", "backtest_report.json")


def calc_stats(trades: List[Dict], fee_pct: float = FEE_ROUND_TRIP_PCT) -> Dict:
    """计算胜率、盈亏比、平均收益、扣费 EV。"""
    if not trades:
        return {
            "count": 0, "win_rate": 0.0, "profit_loss_ratio": 0.0,
            "avg_gross_pct": 0.0, "ev_net_pct": 0.0,
        }

    net_returns = [t["gross_pct"] - fee_pct for t in trades]
    wins = [r for r in net_returns if r > 0]
    losses = [r for r in net_returns if r <= 0]

    win_rate = len(wins) / len(net_returns) * 100.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
    pl_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else 99.9

    return {
        "count": len(trades),
        "win_rate": round(win_rate, 1),
        "profit_loss_ratio": pl_ratio,
        "avg_gross_pct": round(sum(t["gross_pct"] for t in trades) / len(trades), 2),
        "ev_net_pct": round(sum(net_returns) / len(net_returns), 2),
    }


def generate_demo_trades(days: int = 45) -> List[Dict]:
    """生成可控的 30~60 日演示交易样本（模拟弱市/震荡市 B 池特性）。"""
    rng = random.Random(20261225)
    trades = []
    start = datetime.now() - timedelta(days=int(days * 1.5))
    cur = start
    day_count = 0

    while day_count < days:
        if cur.weekday() >= 5:
            cur += timedelta(days=1)
            continue
        day_str = cur.strftime("%Y-%m-%d")
        # 每日 B 池前 5 只
        for rank in range(1, 6):
            deep_wash = rng.random() < 0.25  # 约 25% 为深洗✓
            if deep_wash:
                # 深洗✓：胜率与盈亏比相对更高
                win = rng.random() < 0.46
                gross = rng.uniform(1.2, 6.8) if win else rng.uniform(-4.5, -0.6)
            else:
                # 普通 B 池票：接近截图“扣费为负”的弱期望特征
                win = rng.random() < 0.34
                gross = rng.uniform(0.8, 4.5) if win else rng.uniform(-5.2, -0.8)

            trades.append({
                "date": day_str,
                "rank": rank,
                "deep_wash": deep_wash,
                "gross_pct": round(gross, 2),
            })
        day_count += 1
        cur += timedelta(days=1)

    return trades


def run_live_backtest(days: int = 45) -> List[Dict]:
    """
    轻量免费实盘回测骨架：对代表性股票池用 akshare 拉取近 days+15 日 K 线，
    模拟满足“低开 + 回调/重挫”信号的次日收益。
    """
    try:
        import akshare as ak
    except ImportError as exc:
        raise RuntimeError("请先安装 akshare: pip install -r requirements.txt") from exc

    sample_codes = ["002368", "000795", "000888", "000796", "002583", "002406", "600376", "002724"]
    trades = []

    for code in sample_codes:
        try:
            df = ak.stock_zh_a_hist_em(symbol=code, period="daily", adjust="qfq").tail(days + 10).reset_index(drop=True)
            for i in range(5, len(df) - 1):
                prev_close = float(df.loc[i - 1, "收盘"])
                open_p = float(df.loc[i, "开盘"])
                next_close = float(df.loc[i + 1, "收盘"])
                prev_pct = float(df.loc[i - 1, "涨跌幅"])
                gap_pct = (open_p - prev_close) / prev_close * 100.0 if prev_close > 0 else 0.0

                # 简化版 B 池信号：低开在 [-10.3%, 0.1%] 且昨日下跌
                if -10.3 <= gap_pct <= 0.1 and prev_pct <= -1.5:
                    gross = (next_close - open_p) / open_p * 100.0
                    deep_wash = gap_pct <= -3.5 and prev_pct <= -4.0
                    trades.append({
                        "date": str(df.loc[i, "日期"]),
                        "code": code,
                        "deep_wash": deep_wash,
                        "gross_pct": round(gross, 2),
                    })
        except Exception:
            continue

    return trades


def main():
    parser = argparse.ArgumentParser(description="B 池 30~60 日历史回测")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="使用演示数据回测")
    group.add_argument("--live", action="store_true", help="使用 akshare 拉取真实日K回测")
    parser.add_argument("--days", type=int, default=45, help="回测交易日数 (建议 30~60)")
    parser.add_argument("--fee", type=float, default=FEE_ROUND_TRIP_PCT, help="双边总费用+滑点(%)")
    args = parser.parse_args()

    if args.live:
        mode = f"LIVE (akshare 近 {args.days} 日)"
        trades = run_live_backtest(args.days)
    else:
        mode = f"DEMO (模拟近 {args.days} 日)"
        trades = generate_demo_trades(args.days)

    all_stats = calc_stats(trades, args.fee)
    dw_trades = [t for t in trades if t["deep_wash"]]
    dw_stats = calc_stats(dw_trades, args.fee)

    report = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": mode,
        "days": args.days,
        "fee_round_trip_pct": args.fee,
        "b_pool_top5": all_stats,
        "deep_wash_only": dw_stats,
    }

    os.makedirs(os.path.dirname(OUTPUT_JSON), exist_ok=True)
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"=== B 池历史回测报告 ({mode}) ===")
    print(f"双边费用+滑点假设: {args.fee:.2f}%")
    print(
        f"[B 池前 5 全部]  样本: {all_stats['count']:3d} | 胜率: {all_stats['win_rate']:5.1f}% | "
        f"盈亏比: {all_stats['profit_loss_ratio']:4.2f} | 毛均: {all_stats['avg_gross_pct']:+5.2f}% | "
        f"扣费 EV: {all_stats['ev_net_pct']:+5.2f}%"
    )
    print(
        f"[仅看 深洗✓ 票]  样本: {dw_stats['count']:3d} | 胜率: {dw_stats['win_rate']:5.1f}% | "
        f"盈亏比: {dw_stats['profit_loss_ratio']:4.2f} | 毛均: {dw_stats['avg_gross_pct']:+5.2f}% | "
        f"扣费 EV: {dw_stats['ev_net_pct']:+5.2f}%"
    )
    print(f"[OK] 报告已保存: {OUTPUT_JSON}")


if __name__ == "__main__":
    main()
