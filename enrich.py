"""
免费接口增强模块：
1. 昨日龙虎榜（东方财富接口，通过 akshare 拉取）
2. 五档盘口委比（东方财富接口，通过 akshare 拉取）
所有函数均带容错，接口超时或无数据时安全降级，不影响主流程。
"""

from typing import Dict, List, Optional


def fetch_orderbook_weibi(code: str) -> Optional[float]:
    """
    通过 akshare 拉取个股五档盘口，计算委比 (%) = (委买总量 - 委卖总量) / (委买总量 + 委卖总量) * 100
    """
    try:
        import akshare as ak
        df = ak.stock_bid_ask_em(symbol=code)
        buy_sum = 0.0
        sell_sum = 0.0
        for _, row in df.iterrows():
            item = str(row.get("item", ""))
            val = float(row.get("value", 0) or 0)
            if item.startswith("buy_") and item.endswith("_vol"):
                buy_sum += val
            elif item.startswith("sell_") and item.endswith("_vol"):
                sell_sum += val
        total = buy_sum + sell_sum
        if total <= 0:
            return None
        return round((buy_sum - sell_sum) / total * 100.0, 1)
    except Exception:
        return None


def fetch_recent_lhb_map(start_date: str, end_date: str) -> Dict[str, Dict]:
    """
    拉取指定日期区间内的龙虎榜摘要，返回 {code: {net_amt_yi, reason, tag}}
    start_date / end_date 格式: 'YYYYMMDD'
    """
    result: Dict[str, Dict] = {}
    try:
        import akshare as ak
        df = ak.stock_lhb_detail_em(start_date=start_date, end_date=end_date)
        if df is None or df.empty:
            return result
        for _, row in df.iterrows():
            code = str(row.get("代码", ""))
            if not code:
                continue
            net_buy = float(row.get("龙虎榜净买额", 0) or 0) / 1e8  # 转为亿元
            reason = str(row.get("上榜原因", ""))
            if code not in result:
                result[code] = {
                    "net_amt_yi": round(net_buy, 2),
                    "reason": reason[:20],
                    "tag": "龙虎·净买" if net_buy > 0 else "龙虎·净卖",
                }
    except Exception:
        pass
    return result


def enrich_candidates(candidates: List[Dict], lhb_date: str) -> List[Dict]:
    """
    为 B 池候选（最多 16 只）补充五档委比与昨日龙虎榜信息。
    """
    lhb_map = fetch_recent_lhb_map(lhb_date, lhb_date)
    for c in candidates:
        wb = fetch_orderbook_weibi(c["code"])
        if wb is not None:
            c["weibi"] = wb
        lhb = lhb_map.get(c["code"])
        if lhb:
            c["lhb"] = lhb
    return candidates
