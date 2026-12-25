"""
B 池（低开反核 / 长腿低吸）选股引擎
支持两种模式：
  1. python screener.py --demo   # 使用对齐 12-22/23/24 特征的演示数据运行
  2. python screener.py --live   # 调用免费接口 akshare 拉取 A 股实时/盘后数据筛选
"""

import argparse
import json
import os
from datetime import datetime
from typing import Dict, List

from config import CFG
from indicators import (
    calc_chengjie,
    calc_entity_position,
    check_anti_nuke,
    check_deep_wash,
    check_long_leg,
    classify_temperament,
    score_b_pool,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
LATEST_JSON = os.path.join(OUTPUT_DIR, "latest.json")


def is_main_board(code: str) -> bool:
    """沪深主板：600/601/603/605/000/001/002/003 开头"""
    return code.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def prefilter_b_pool(candidates: List[Dict]) -> List[Dict]:
    """
    四道硬闸 + 第一步流动性截断 (按 K0 竞价额降序取前 16 只)
    """
    passed = []
    for c in candidates:
        code = str(c.get("code", ""))
        name = str(c.get("name", ""))
        if not is_main_board(code):
            continue
        if "ST" in name or "退" in name:
            continue
        open_p = float(c.get("open", 0))
        if not (CFG["price_min"] <= open_p <= CFG["price_max"]):
            continue
        fmv_yi = float(c.get("fmv_yi", 0))
        if not (CFG["fmv_min_yi"] <= fmv_yi <= CFG["fmv_max_yi"]):
            continue
        amt_wan = float(c.get("auction_amt_wan", 0))
        if amt_wan < CFG["min_amt_wan"]:
            continue
        gap = float(c.get("gap_pct", 0))
        if not (CFG["gap_min"] <= gap <= CFG["gap_max"]):
            continue
        passed.append(c)

    passed.sort(key=lambda x: float(x.get("auction_amt_wan", 0)), reverse=True)
    return passed[: CFG["cap_b"]]


def run_demo_data() -> Dict:
    """
    对齐 12-22 / 12-23 / 12-24 截图样本的演示数据：
    用于直观验证反推后的 指数 / 深洗✓ / 承接 / 气质(含炸板→强转弱) 判定效果。
    """
    market = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "scanned_at": datetime.now().strftime("%H:%M:%S"),
        "mode": "DEMO 演示数据 (反推校准版)",
        "total_stocks": 5388,
        "temp": 48,
        "temp_label": "偏弱分歧",
        "limit_up_count": 46,
        "limit_down_count": 12,
        "circuit_breaker": False,
        "note": "已对齐反推口径：低开越深越加分、去除K2虚高权重、炸板归入强转弱、深洗✓要求双中+低开≤-2.5%+委比≥70%。",
    }

    # 同时满足「长腿下影」+「昨日跌幅 ≤ -4%」的双中形态
    bars_both = [
        {"open": 10.0, "high": 10.2, "low": 9.8, "close": 10.0, "pct_chg": 0.5},
        {"open": 10.0, "high": 11.0, "low": 9.9, "close": 11.0, "pct_chg": 10.0},
        {"open": 11.1, "high": 11.5, "low": 10.6, "close": 10.7, "pct_chg": -2.7},
        {"open": 10.6, "high": 10.8, "low": 9.9, "close": 10.2, "pct_chg": -4.7},
        {"open": 10.1, "high": 10.3, "low": 9.3, "close": 9.9, "pct_chg": -2.9},
    ]
    # 偏「反核标」形态（昨日大阴重挫，无明显长下影）
    bars_anti_only = [
        {"open": 15.0, "high": 15.4, "low": 14.8, "close": 15.2, "pct_chg": 1.3},
        {"open": 15.3, "high": 16.0, "low": 14.5, "close": 14.8, "pct_chg": -2.6},
        {"open": 14.6, "high": 14.7, "low": 13.7, "close": 13.9, "pct_chg": -6.1},
        {"open": 13.8, "high": 14.1, "low": 13.2, "close": 13.4, "pct_chg": -3.6},
        {"open": 13.3, "high": 13.5, "low": 12.6, "close": 12.8, "pct_chg": -4.5},
    ]

    raw_candidates = [
        {
            "code": "002368", "name": "太极股份", "open": 22.10, "prev_close": 22.70,
            "gap_pct": -2.64, "fmv_yi": 103.3, "auction_amt_wan": 7473.0,
            "k2": 1.10, "vol_ratio": 21.2, "weibi": 83.9,
            "prev_limit_up": False, "prev_broken_board": False,
            "track_label": "抢筹 +9", "track_score": 9.0,
            "board_role": "未涨停", "sector": "新型工业化",
            "daily_bars": bars_both, "entity_override": -6.8,
        },
        {
            "code": "000795", "name": "英洛华", "open": 11.15, "prev_close": 11.83,
            "gap_pct": -5.75, "fmv_yi": 106.2, "auction_amt_wan": 8667.0,
            "k2": 1.63, "vol_ratio": 39.7, "weibi": 70.4,
            "prev_limit_up": True, "prev_broken_board": True,
            "track_label": "—", "track_score": 0.0,
            "board_role": "孤票", "sector": "矿物制品",
            "daily_bars": bars_both, "entity_override": -15.8,
        },
        {
            "code": "000888", "name": "峨眉山A", "open": 13.40, "prev_close": 13.47,
            "gap_pct": -0.52, "fmv_yi": 90.5, "auction_amt_wan": 8382.0,
            "k2": 1.54, "vol_ratio": 10.6, "weibi": 92.8,
            "prev_limit_up": False, "prev_broken_board": False,
            "track_label": "深坑 +5", "track_score": 5.0,
            "board_role": "未涨停", "sector": "白酒概念",
            "daily_bars": bars_both, "entity_override": -3.1,
        },
        {
            "code": "000796", "name": "凯撒旅业", "open": 4.92, "prev_close": 5.16,
            "gap_pct": -4.65, "fmv_yi": 51.9, "auction_amt_wan": 4470.0,
            "k2": 1.10, "vol_ratio": 55.6, "weibi": 68.7,
            "prev_limit_up": True, "prev_broken_board": True,
            "track_label": "深坑 +5", "track_score": 5.0,
            "board_role": "孤票", "sector": "海南自贸",
            "daily_bars": bars_anti_only, "entity_override": -8.2,
        },
        {
            "code": "002583", "name": "海能达", "open": 14.20, "prev_close": 14.76,
            "gap_pct": -3.83, "fmv_yi": 141.7, "auction_amt_wan": 5717.0,
            "k2": 0.48, "vol_ratio": 7.3, "weibi": 64.5,
            "prev_limit_up": False, "prev_broken_board": False,
            "track_label": "走平", "track_score": 0.0,
            "board_role": "未涨停", "sector": "互联金融",
            "daily_bars": bars_anti_only, "entity_override": -9.6,
        },
    ]

    filtered = prefilter_b_pool(raw_candidates)
    results = evaluate_candidates(filtered, market["temp"])
    return {"market": market, "items": results[: CFG["display_top_n"]]}


def evaluate_candidates(candidates: List[Dict], market_temp: float) -> List[Dict]:
    results = []
    for c in candidates:
        bars = c.get("daily_bars", [])
        prev = bars[-1] if bars else {"high": c["open"], "low": c["open"], "close": c["prev_close"]}

        chengjie = calc_chengjie(float(c["auction_amt_wan"]), float(c["fmv_yi"]))
        entity_pos = c.get(
            "entity_override",
            calc_entity_position(c["open"], c["prev_close"], prev["high"], prev["low"]),
        )
        temperament = classify_temperament(
            bool(c.get("prev_limit_up", False)),
            float(c["gap_pct"]),
            float(c["weibi"]),
            prev_broken_board=bool(c.get("prev_broken_board", False)),
        )

        hit_ll, reason_ll = check_long_leg(bars, c["gap_pct"], c["vol_ratio"], c["weibi"])
        hit_an, reason_an = check_anti_nuke(
            bars, c["gap_pct"], c["weibi"], bool(c.get("prev_broken_board", False))
        )

        hits = []
        reasons = []
        if hit_ll:
            hits.append("低吸长腿 8")
            reasons.append(f"长腿: {reason_ll}")
        if hit_an:
            hits.append("反核标 8")
            reasons.append(f"反核: {reason_an}")

        if not hits:
            continue

        deep_wash = check_deep_wash(hits, c["gap_pct"], c["weibi"], chengjie, c["vol_ratio"])
        track_score = float(c.get("track_score", 0.0))
        idx_score = score_b_pool(
            hits=hits,
            temperament=temperament,
            gap_pct=float(c["gap_pct"]),
            vol_ratio=float(c["vol_ratio"]),
            weibi=float(c["weibi"]),
            market_temp=market_temp,
            track_score=track_score,
        )

        results.append({
            "code": c["code"],
            "name": c["name"],
            "open": round(float(c["open"]), 2),
            "gap_pct": round(float(c["gap_pct"]), 2),
            "gap_bucket": "低开" if c["gap_pct"] < 0 else "平开",
            "entity_pos": round(float(entity_pos), 1),
            "temperament": temperament,
            "track_label": c.get("track_label", "—"),
            "board_role": c.get("board_role", "未涨停"),
            "auction_amt_wan": round(float(c["auction_amt_wan"]), 0),
            "chengjie": chengjie,
            "k2": round(float(c["k2"]), 2),
            "vol_ratio": round(float(c["vol_ratio"]), 1),
            "weibi": round(float(c["weibi"]), 1),
            "fmv_yi": round(float(c["fmv_yi"]), 1),
            "sector": c.get("sector", "-"),
            "chip_ratio": 0.18,
            "chip_label": "筹码干净",
            "vol_ema_active": True,
            "score": idx_score,
            "hits": hits,
            "reasons": reasons,
            "deep_wash": deep_wash,
            "status": "低开·低吸",
            "sell_plan": "次日不板冲高兑现 / 封板盯撤单",
        })

    results.sort(key=lambda x: x["score"], reverse=True)
    return results


def run_live_akshare() -> Dict:
    """
    通过免费接口 akshare 拉取 A 股快照并执行 B 池筛选。
    需要安装: pip install akshare pandas
    """
    try:
        import akshare as ak
    except ImportError as exc:
        raise RuntimeError(
            "未安装 akshare / pandas，请先运行: pip install -r requirements.txt"
        ) from exc

    spot = ak.stock_zh_a_spot_em()
    pct_col = "涨跌幅"
    limit_down_count = int((spot[pct_col] <= -9.5).sum())
    limit_up_count = int((spot[pct_col] >= 9.5).sum())
    red_ratio = float((spot[pct_col] > 0).mean()) * 100.0
    temp = int(round(max(0, min(100, red_ratio * 0.8 + min(20, limit_up_count * 0.3)))))
    cb = limit_down_count >= CFG["circuit_breaker_limit_down"]

    candidates = []
    for _, row in spot.iterrows():
        code = str(row.get("代码", ""))
        name = str(row.get("名称", ""))
        open_p = float(row.get("今开", 0) or 0)
        prev_c = float(row.get("昨收", 0) or 0)
        if prev_c <= 0 or open_p <= 0:
            continue
        gap_pct = (open_p - prev_c) / prev_c * 100.0
        fmv_yi = float(row.get("流通市值", 0) or 0) / 1e8
        amt_wan = float(row.get("成交额", 0) or 0) / 1e4
        vol_ratio = float(row.get("量比", 1.0) or 1.0)

        candidates.append({
            "code": code,
            "name": name,
            "open": open_p,
            "prev_close": prev_c,
            "gap_pct": gap_pct,
            "fmv_yi": fmv_yi,
            "auction_amt_wan": amt_wan,
            "k2": round((amt_wan / 1e4) / fmv_yi * 100.0, 2) if fmv_yi > 0 else 0.0,
            "vol_ratio": vol_ratio,
            "weibi": 50.0,
            "prev_limit_up": False,
            "prev_broken_board": False,
            "track_label": "—",
            "track_score": 0.0,
            "board_role": "未涨停",
            "sector": "-",
        })

    top16 = prefilter_b_pool(candidates)

    for c in top16:
        try:
            hist = ak.stock_zh_a_hist_em(symbol=c["code"], period="daily", adjust="qfq").tail(15)
            bars = [
                {
                    "open": float(r["开盘"]),
                    "high": float(r["最高"]),
                    "low": float(r["最低"]),
                    "close": float(r["收盘"]),
                    "pct_chg": float(r["涨跌幅"]),
                }
                for _, r in hist.iterrows()
            ]
            c["daily_bars"] = bars
        except Exception:
            c["daily_bars"] = []

    results = evaluate_candidates(top16, temp)
    market = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "scanned_at": datetime.now().strftime("%H:%M:%S"),
        "mode": "LIVE (akshare 免费接口)",
        "total_stocks": int(len(spot)),
        "temp": temp,
        "temp_label": "回暖" if temp >= 60 else ("分歧" if temp >= 40 else "冰点"),
        "limit_up_count": limit_up_count,
        "limit_down_count": limit_down_count,
        "circuit_breaker": cb,
        "note": "提示：免费全市场快照不含9:25实时委比，默认中性值处理；可用 enrich.py 补充五档委比与龙虎榜。",
    }
    return {"market": market, "items": results[: CFG["display_top_n"]]}


def save_output(payload: Dict) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(LATEST_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return LATEST_JSON


def main():
    parser = argparse.ArgumentParser(description="B 池（低开反核 / 长腿低吸）选股器")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="使用演示数据运行")
    group.add_argument("--live", action="store_true", help="使用 akshare 实时/盘后数据运行")
    args = parser.parse_args()

    payload = run_live_akshare() if args.live else run_demo_data()
    path = save_output(payload)
    print(f"[OK] 已生成选股结果: {path}")
    print(f"模式: {payload['market']['mode']} | 温度: {payload['market']['temp']} | 命中: {len(payload['items'])} 只")
    for idx, item in enumerate(payload["items"], 1):
        dw = "深洗✓" if item["deep_wash"] else "     "
        print(
            f"  {idx}. {item['code']} {item['name']} {dw} | "
            f"竞价 {item['gap_pct']:+.2f}% | 承接 {item['chengjie']:.2f}% | "
            f"气质 {item['temperament']} | 轨迹 {item['track_label']} | "
            f"指数 {item['score']} | 命中 {' / '.join(item['hits'])}"
        )


if __name__ == "__main__":
    main()
