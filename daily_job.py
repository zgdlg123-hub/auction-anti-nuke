"""
每日自动任务调度器（零东财限流：腾讯 qt.gtimg.cn 实时快照 + 腾讯日 K + SQLite 落库）
用法：
  1. 09:20 / 09:23 轨迹采样：
     python daily_job.py --snap 0920
     python daily_job.py --snap 0923
  2. 09:25:05 正式出票并写入数据库 + 刷新网页看板：
     python daily_job.py --morning
  3. 15:05 盘后自动回填历史出票的当日收/次日高/次日低/次日收：
     python daily_job.py --after-close
"""

import argparse
import json
import os
from datetime import datetime
from typing import Dict, List

import akshare as ak

from config import CFG
from db import get_conn, get_slot_gap_map, init_db, save_picks, save_snapshots, upsert_daily_k
from indicators import (
    calc_chengjie,
    calc_entity_position,
    calc_upper_chip_pressure,
    calc_vol_regime,
    check_anti_nuke,
    check_deep_wash,
    check_long_leg,
    check_veto_gates,
    classify_temperament,
    score_b_pool,
)
from order_advisor import enrich_items_with_advice
from qt_realtime import classify_trajectory, scan_market_tencent, to_tx_symbol
from screener import LATEST_JSON, prefilter_b_pool, save_output


def check_yesterday_brake() -> bool:
    """检查前一个已结算交易日 B 池前 3 只均亏是否 <= -4.0%（7年实测退潮熔断刹车）"""
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT trade_date, AVG(d1_ret_pct) AS avg_ret
            FROM b_pool_picks
            WHERE rank <= 3 AND d1_ret_pct IS NOT NULL
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT 1
        """)
        row = cur.fetchone()
        conn.close()
        if row and row["avg_ret"] is not None and float(row["avg_ret"]) <= -4.0:
            return True
    except Exception:
        pass
    return False


def fetch_tx_bars(tx_symbol: str, start_date: str = "20260901") -> List[Dict]:
    end_date = datetime.now().strftime("%Y%m%d")
    df = ak.stock_zh_a_hist_tx(symbol=tx_symbol, start_date=start_date, end_date=end_date, adjust="qfq")
    df["date"] = df["date"].astype(str)
    df["pct_chg"] = df["close"].pct_change() * 100.0
    bars = []
    for _, r in df.iterrows():
        bars.append({
            "date": str(r["date"]),
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "close": float(r["close"]),
            "volume": float(r.get("amount", 0.0) or 0.0),
            "pct_chg": float(r["pct_chg"]) if r["pct_chg"] == r["pct_chg"] else 0.0,
        })
    return bars


def run_snapshot(slot: str) -> None:
    init_db()
    today = datetime.now().strftime("%Y-%m-%d")
    rows, sec = scan_market_tencent()
    saved = save_snapshots(today, slot, rows)
    print(f"[SNAP {slot}] 已抓取并落库 {saved} 只主板股票，耗时 {sec}s")


def run_morning() -> None:
    init_db()
    today = datetime.now().strftime("%Y-%m-%d")
    rows, sec = scan_market_tencent()
    save_snapshots(today, "0925", rows)

    gap_920 = get_slot_gap_map(today, "0920")
    gap_923 = get_slot_gap_map(today, "0923")

    # 市场情绪统计
    total = len(rows)
    limit_up = sum(1 for r in rows if r["cur_pct"] >= 9.5)
    limit_down = sum(1 for r in rows if r["cur_pct"] <= -9.5)
    red_ratio = (sum(1 for r in rows if r["cur_pct"] > 0) / total * 100.0) if total else 50.0
    temp = int(round(max(0, min(100, red_ratio * 0.8 + min(20, limit_up * 0.3)))))
    cb = limit_down >= CFG["circuit_breaker_limit_down"]

    # 四道硬闸 + 竞价额前 16
    top16 = prefilter_b_pool(rows)
    items = []

    for c in top16:
        try:
            bars = fetch_tx_bars(c["tx_symbol"])
            upsert_daily_k(c["tx_symbol"], bars)
        except Exception:
            continue
        # 剔除当日未收盘 bar（若盘中拉到今天）
        hist_bars = [b for b in bars if b["date"] < today]
        if len(hist_bars) < 21:
            continue

        # 融合版硬风控红线 + 防大面双盾 (5日<25% & 偏离MA20<20%)
        ok_veto, _ = check_veto_gates(hist_bars, open_price=c["open"])
        if not ok_veto:
            continue

        prev = hist_bars[-1]
        prev_limit_up = prev["pct_chg"] >= 9.5
        prev_broken_board = (prev["high"] >= prev["close"] * 1.04) and (prev["pct_chg"] < 9.5) and (prev["high"] / hist_bars[-2]["close"] - 1 >= 0.095)

        chengjie = calc_chengjie(c["auction_amt_wan"], c["fmv_yi"])
        entity_pos = calc_entity_position(c["open"], c["prev_close"], prev["high"], prev["low"])
        temperament = classify_temperament(prev_limit_up, c["gap_pct"], c["weibi"], prev_broken_board)
        track_label, track_score = classify_trajectory(
            gap_920.get(c["code"]), gap_923.get(c["code"]), c["gap_pct"], c["weibi"]
        )

        hit_ll, reason_ll = check_long_leg(hist_bars, c["gap_pct"], c["vol_ratio"], c["weibi"])
        hit_an, reason_an = check_anti_nuke(hist_bars, c["gap_pct"], c["weibi"], prev_broken_board)
        hits = []
        if hit_ll:
            hits.append("低吸长腿 8")
        if hit_an:
            hits.append("反核标 8")
        if not hits:
            continue

        chip_ratio, chip_label = calc_upper_chip_pressure(hist_bars, c["open"])
        if chip_ratio > CFG["chip_hard_max"]:
            continue
        vol_ema_active, vol_ema_ratio = calc_vol_regime(hist_bars)
        deep_wash = check_deep_wash(hits, c["gap_pct"], c["weibi"], chengjie, c["vol_ratio"])

        sc = score_b_pool(
            hits=hits,
            temperament=temperament,
            gap_pct=c["gap_pct"],
            vol_ratio=c["vol_ratio"],
            weibi=c["weibi"],
            market_temp=temp,
            track_score=track_score,
            chip_label=chip_label,
            vol_ema_active=vol_ema_active,
        )

        items.append({
            "code": c["code"],
            "name": c["name"],
            "open": c["open"],
            "gap_pct": c["gap_pct"],
            "gap_bucket": "低开",
            "entity_pos": entity_pos,
            "temperament": temperament,
            "track_label": track_label,
            "board_role": "昨涨停" if prev_limit_up else ("昨炸板" if prev_broken_board else "未涨停"),
            "auction_amt_wan": round(c["auction_amt_wan"], 0),
            "chengjie": chengjie,
            "k2": chengjie,  # 未接自由流通股本时用承接近似
            "vol_ratio": c["vol_ratio"],
            "weibi": c["weibi"],
            "fmv_yi": c["fmv_yi"],
            "sector": "-",
            "chip_ratio": chip_ratio,
            "chip_label": chip_label,
            "vol_ema_active": vol_ema_active,
            "vol_ema_ratio": vol_ema_ratio,
            "score": sc,
            "hits": hits,
            "deep_wash": deep_wash,
            "status": "低开·低吸",
            "sell_plan": "次日冲高不板兑现 / 破VWAP出",
        })

    items.sort(key=lambda x: x["score"], reverse=True)
    top5 = items[: CFG["display_top_n"]]
    brake_active = check_yesterday_brake()
    market = {
        "date": today,
        "scanned_at": datetime.now().strftime("%H:%M:%S"),
        "mode": f"LIVE 腾讯全市场 ({sec}s)",
        "total_stocks": total,
        "temp": temp,
        "temp_label": "回暖" if temp >= 60 else ("分歧" if temp >= 40 else "冰点"),
        "limit_up_count": limit_up,
        "limit_down_count": limit_down,
        "circuit_breaker": cb,
        "brake_active": brake_active,
        "note": f"腾讯批量扫完 {total} 只主板仅耗时 {sec}s；已接入上方10%筹码≤30% + 防大面双盾 + 退潮熔断刹车。",
    }
    top5 = enrich_items_with_advice(top5, market)
    save_picks(today, market, top5)
    save_output({"market": market, "items": top5})
    print(f"[MORNING] 扫完 {total} 只主板({sec}s) -> 截断前16 -> 命中 {len(items)} 只 -> 展示前 {len(top5)} 只")
    for idx, it in enumerate(top5, 1):
        dw = "深洗✓" if it["deep_wash"] else "     "
        print(
            f"  #{idx} {it['code']} {it['name']:4s} {dw} | gap {it['gap_pct']:+6.2f}% | "
            f"承接 {it['chengjie']:.2f}% | 委比 {it['weibi']:+5.1f}% | "
            f"筹码 {it['chip_label']}({it['chip_ratio']*100:.0f}%) | 指数 {it['score']} | {'/'.join(it['hits'])}"
        )


def run_after_close() -> None:
    """盘后自动回填 SQLite 里尚未结算的当日收、次日高/低/收收益。"""
    init_db()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT trade_date, code, open_price FROM b_pool_picks WHERE d1_close IS NULL")
    pending = cur.fetchall()
    if not pending:
        print("[AFTER-CLOSE] 没有待回填的出票记录。")
        conn.close()
        return

    updated = 0
    cache: Dict[str, List[Dict]] = {}
    for row in pending:
        dt, code, op = row["trade_date"], row["code"], float(row["open_price"] or 0)
        sym = to_tx_symbol(code)
        if sym not in cache:
            try:
                cache[sym] = fetch_tx_bars(sym, start_date="20261101")
                upsert_daily_k(sym, cache[sym])
            except Exception:
                cache[sym] = []
        bars = cache[sym]
        idx_list = [i for i, b in enumerate(bars) if b["date"] == dt]
        if not idx_list:
            continue
        i = idx_list[0]
        b0 = bars[i]
        eff_op = op if op > 0 else b0["open"]
        d0_ret = round((b0["close"] - eff_op) / eff_op * 100.0, 2) if eff_op > 0 else 0.0
        if i + 1 < len(bars):
            b1 = bars[i + 1]
            cur.execute(
                """
                UPDATE b_pool_picks
                SET d0_close=?, d0_ret_pct=?, d1_high=?, d1_low=?, d1_close=?,
                    d1_high_pct=?, d1_low_pct=?, d1_ret_pct=?
                WHERE trade_date=? AND code=?
                """,
                (
                    b0["close"], d0_ret, b1["high"], b1["low"], b1["close"],
                    round((b1["high"] - eff_op) / eff_op * 100.0, 2),
                    round((b1["low"] - eff_op) / eff_op * 100.0, 2),
                    round((b1["close"] - eff_op) / eff_op * 100.0, 2),
                    dt, code,
                ),
            )
            updated += 1
        else:
            cur.execute(
                "UPDATE b_pool_picks SET d0_close=?, d0_ret_pct=? WHERE trade_date=? AND code=?",
                (b0["close"], d0_ret, dt, code),
            )
    conn.commit()
    conn.close()
    print(f"[AFTER-CLOSE] 已回填 {updated} 条次日完整收益到 SQLite。")


def main():
    parser = argparse.ArgumentParser(description="B 池每日自动任务")
    parser.add_argument("--snap", choices=["0920", "0923"], help="竞价轨迹采样")
    parser.add_argument("--morning", action="store_true", help="09:25 正式全市场扫描出票")
    parser.add_argument("--after-close", action="store_true", help="15:05 盘后自动回填收益")
    args = parser.parse_args()

    if args.snap:
        run_snapshot(args.snap)
    elif args.morning:
        run_morning()
    elif args.after_close:
        run_after_close()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
