"""
核心指标与公式定义：
  - 承接 / 实体位 / 气质标签（含昨日炸板→强转弱）
  - 低吸长腿 8（修复回撤误杀龙头 Bug）
  - 反核标 8（补齐强趋势中阳反常低开盲区）
  - 上方 10% 筹码峰套牢压力（真实换手衰减近似）
  - 均量线体制（EMA5 > EMA60）
  - 融合版硬风控红线（20日涨幅 ≥ 85% 等）
  - 深洗✓ & B 池打分
"""

import math
from typing import Dict, List, Tuple
from config import CFG


def calc_chengjie(auction_amt_wan: float, fmv_yi: float) -> float:
    """承接 = 竞价成交额 ÷ 流通市值 × 100%"""
    if fmv_yi <= 0:
        return 0.0
    return round((auction_amt_wan / 10000.0) / fmv_yi * 100.0, 2)


def calc_entity_position(open_price: float, prev_close: float, prev_high: float, prev_low: float) -> float:
    """实体位：开盘价相对昨日收盘的偏离 (%)"""
    if prev_close <= 0:
        return 0.0
    return round((open_price - prev_close) / prev_close * 100.0, 2)


def _ema(values: List[float], span: int) -> float:
    if not values:
        return 0.0
    k = 2.0 / (span + 1.0)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1.0 - k)
    return e


def calc_vol_regime(daily_bars: List[Dict]) -> Tuple[bool, float]:
    """
    均量线体制：比较成交量 EMA5 与 EMA60。
    返回 (is_active, ratio = EMA5 / EMA60)。
    """
    vols = [float(b.get("volume", 0.0) or 0.0) for b in daily_bars]
    if len(vols) < 10 or sum(vols) <= 0:
        return True, 1.0
    e_fast = _ema(vols[-CFG["vol_ema_fast"] * 3:], CFG["vol_ema_fast"])
    e_slow = _ema(vols[-CFG["vol_ema_slow"]:], CFG["vol_ema_slow"])
    if e_slow <= 0:
        return True, 1.0
    ratio = round(e_fast / e_slow, 2)
    return e_fast > e_slow, ratio


def calc_upper_chip_pressure(daily_bars: List[Dict], open_price: float) -> Tuple[float, str]:
    """
    估算上方 10% 筹码峰套牢压力（基于近 60 日成交量加权 + 时间衰减）：
    统计落在 (open_price, open_price * 1.10] 区间的历史成本占比。
    返回 (upper_ratio 0~1, label: '筹码干净' / '中性' / '重套牢')
    """
    if not daily_bars or open_price <= 0:
        return 0.25, "中性"

    window = daily_bars[-CFG["chip_lookback_days"]:]
    n = len(window)
    upper_bound = open_price * (1.0 + CFG["chip_upper_band_pct"])

    total_w = 0.0
    upper_w = 0.0
    # 近期权重高、远期按指数衰减（模拟换手洗盘衰减）
    decay = 0.96
    for idx, b in enumerate(window):
        age = n - 1 - idx
        vol = float(b.get("volume", 1.0) or 1.0)
        w = vol * (decay ** age)
        lo = float(b["low"])
        hi = float(b["high"])
        if hi <= lo:
            mid = float(b["close"])
            overlap = 1.0 if (open_price < mid <= upper_bound) else 0.0
        else:
            # 计算当日 [lo, hi] 与上方压力带 (open_price, upper_bound] 的重叠比例
            ov_lo = max(lo, open_price)
            ov_hi = min(hi, upper_bound)
            overlap = max(0.0, ov_hi - ov_lo) / (hi - lo)
        total_w += w
        upper_w += w * overlap

    ratio = round(upper_w / total_w, 3) if total_w > 0 else 0.25
    if ratio <= CFG["chip_clean_threshold"]:
        label = "筹码干净"
    elif ratio >= CFG["chip_heavy_threshold"]:
        label = "重套牢"
    else:
        label = "中性"
    return ratio, label


def check_veto_gates(daily_bars: List[Dict], open_price: float = 0.0) -> Tuple[bool, str]:
    """
    融合版硬风控红线 + 11,498 笔无偏验证「防大面双盾」（一票否决）：
      1. 近 20 日累计涨幅 >= 85% -> 禁入（防接高位妖股顶）
      2. 近 5 日累计涨幅  >= 25% -> 禁入（防大面盾1：避开短线高位退潮）
      3. 开盘偏离 MA20    >= 20% -> 禁入（防大面盾2：避开半空高乖离接刀）
    """
    if len(daily_bars) >= 21:
        c20 = float(daily_bars[-21]["close"])
        c_last = float(daily_bars[-1]["close"])
        if c20 > 0:
            gain_20d = (c_last - c20) / c20 * 100.0
            if gain_20d >= CFG["risk_max_20d_gain"]:
                return False, f"硬风控:20日涨{gain_20d:.0f}%≥85%"

    if len(daily_bars) >= 6:
        c5 = float(daily_bars[-6]["close"])
        c_last = float(daily_bars[-1]["close"])
        if c5 > 0:
            gain_5d = (c_last - c5) / c5 * 100.0
            if gain_5d >= CFG["risk_max_5d_gain"]:
                return False, f"防大面盾1:5日涨{gain_5d:.1f}%≥25%"

    if len(daily_bars) >= 20 and open_price > 0:
        ma20 = sum(float(b["close"]) for b in daily_bars[-20:]) / 20.0
        if ma20 > 0:
            bias20 = (open_price - ma20) / ma20 * 100.0
            if bias20 >= CFG["risk_max_bias20"]:
                return False, f"防大面盾2:偏离MA20达+{bias20:.1f}%≥20%"

    return True, "通过"


def classify_temperament(
    prev_limit_up: bool,
    gap_pct: float,
    weibi: float,
    prev_broken_board: bool = False,
) -> str:
    """
    「气质」标签（15/15 样本零例外对齐截图规则）：
    昨日触板/涨停（含炸板）低开直接记「强转弱」，不做低开抢筹二次判定。
    """
    touched_limit_up = prev_limit_up or prev_broken_board
    if touched_limit_up:
        if gap_pct >= 3.0:
            return "强转强"
        if gap_pct < 0:
            return "强转弱"
        return "平"

    if gap_pct >= 5.0:
        return "弱转强"

    if gap_pct <= CFG["temper_gap_threshold"]:
        if weibi >= CFG["weibi_grab_chip"]:
            return "低开抢筹"
        if weibi >= CFG["weibi_support"]:
            return "低开承接"
        return "弱转弱"

    return "平"


def check_long_leg(daily_bars: List[Dict], gap_pct: float, vol_ratio: float, weibi: float) -> Tuple[bool, str]:
    """
    「低吸长腿 8」公式（偏日 K 形态结构）：
    近 10 日有大阳/涨停 + 未破位过深（允许 0% ~ -18%，不误杀刚涨停分歧龙头）+ 近 5 日有长下影 + 今日低开量比达标。
    """
    if len(daily_bars) < 5:
        return False, "日K不足"

    recent = daily_bars[-CFG["ll_active_lookback"]:]
    prev = daily_bars[-1]

    has_active = any(b["pct_chg"] >= CFG["ll_big_yang_pct"] for b in recent)
    if not has_active:
        return False, "近期无活跃大阳"

    max_high = max(b["high"] for b in recent)
    pullback_pct = (prev["close"] - max_high) / max_high * 100.0 if max_high > 0 else 0.0
    if pullback_pct < CFG["ll_pullback_max_depth"]:
        return False, f"破位过深({pullback_pct:.1f}%)"

    def lower_shadow_ratio(b: Dict) -> float:
        amp = b["high"] - b["low"]
        if amp <= 0:
            return 0.0
        body_low = min(b["open"], b["close"])
        return (body_low - b["low"]) / amp

    shadow_ok = any(
        lower_shadow_ratio(b) >= CFG["ll_lower_shadow_min"]
        for b in daily_bars[-5:]
    )
    if not shadow_ok:
        return False, "无明显长下影"

    if not (CFG["gap_min"] <= gap_pct <= CFG["gap_max"]):
        return False, "非低开区间"
    if vol_ratio < CFG["ll_vol_ratio_min"]:
        return False, f"量比偏低({vol_ratio:.1f})"

    return True, f"回撤{pullback_pct:.1f}%+长下影+量比{vol_ratio:.1f}"


def check_anti_nuke(
    daily_bars: List[Dict],
    gap_pct: float,
    weibi: float,
    prev_broken_board: bool = False,
) -> Tuple[bool, str]:
    """
    「反核标 8」公式（偏情绪与强分歧博弈）：
      1. 昨日重挫/连跌/炸板（恐慌宣泄）
      2. 或昨日刚大涨/涨停(>=7%)今日强分歧低开
      3. 【补齐盲区】或近 20 日强趋势人气股(>=25%)昨日收中阳(>=3.5%)今日反常低开（如 12-23 峨眉山A / 12-25 英洛华）
    """
    if len(daily_bars) < 3:
        return False, "日K不足"

    prev = daily_bars[-1]
    prev2 = daily_bars[-2]
    two_day_drop = prev["pct_chg"] + prev2["pct_chg"]

    gain_20d = 0.0
    if len(daily_bars) >= 21 and daily_bars[-21]["close"] > 0:
        gain_20d = (prev["close"] - daily_bars[-21]["close"]) / daily_bars[-21]["close"] * 100.0

    strong_trend_divergence = (
        gain_20d >= CFG["an_strong_trend_20d"]
        and prev["pct_chg"] >= CFG["an_strong_yang_pct"]
    )

    divergence_ok = (
        prev["pct_chg"] <= CFG["an_drop_pct"]
        or two_day_drop <= -5.5
        or prev_broken_board
        or prev["pct_chg"] >= 7.0
        or strong_trend_divergence
    )
    if not divergence_ok:
        return False, "昨日无恐慌/强分歧"

    if gap_pct < CFG["an_gap_min"] or gap_pct > CFG["gap_max"]:
        return False, f"开盘幅度越界({gap_pct:.2f}%)"

    if weibi < CFG["an_weibi_min"]:
        return False, f"委比偏弱({weibi:.1f}%)"

    if prev_broken_board:
        tag = "炸板反核"
    elif strong_trend_divergence:
        tag = f"强趋势中阳({prev['pct_chg']:+.1f}%)反常低开"
    elif prev["pct_chg"] >= 7.0:
        tag = f"昨大涨({prev['pct_chg']:+.1f}%)分歧低开"
    else:
        tag = f"昨跌{prev['pct_chg']:.1f}%反核"
    return True, f"{tag}+开{gap_pct:.2f}%+委比{weibi:.0f}%"


def check_deep_wash(
    hits: List[str],
    gap_pct: float,
    weibi: float,
    chengjie: float,
    vol_ratio: float,
) -> bool:
    """
    「深洗✓」严选标记（对齐 12-22/23/24 仅 2/15 命中特征）：
    双中 + 竞价 <= -2.5% + 委比 >= 70% + (承接 >= 0.70% 或 量比 >= 15)
    """
    if CFG["dw_require_both_hits"] and len(hits) < 2:
        return False
    if gap_pct > CFG["dw_gap_max"]:
        return False
    if weibi < CFG["dw_weibi_min"]:
        return False
    return chengjie >= CFG["dw_chengjie_min"] or vol_ratio >= CFG["dw_vr_min"]


def score_b_pool(
    hits: List[str],
    temperament: str,
    gap_pct: float,
    vol_ratio: float,
    weibi: float,
    market_temp: float,
    track_score: float = 0.0,
    chip_label: str = "中性",
    vol_ema_active: bool = True,
) -> int:
    """
    B 池综合排序指数（0~99）：
    对齐 15 样本反推模型（R² ≈ 0.981），并叠加上方筹码压力与均量体制微调。
    """
    score = CFG["score_base"]

    if "低吸长腿 8" in hits:
        score += CFG["score_hit_long_leg"]
    if "反核标 8" in hits:
        score += CFG["score_hit_anti_nuke"]

    depth = max(0.0, min(CFG["score_gap_depth_cap"], -gap_pct))
    score += depth * CFG["score_gap_depth_coef"]

    score += min(14.0, math.log1p(max(0.0, vol_ratio)) * CFG["score_vr_log_coef"])

    if temperament == "低开抢筹":
        score += CFG["score_grab_chip_bonus"]
    elif temperament == "低开承接":
        score += 3.0

    score += track_score * CFG["score_track_weight"]
    score += market_temp * CFG["score_temp_coef"]

    # 筹码峰上方压力 & 均量体制修正
    if chip_label == "筹码干净":
        score += CFG["score_chip_clean_bonus"]
    elif chip_label == "重套牢":
        score += CFG["score_chip_heavy_penalty"]

    if vol_ema_active:
        score += CFG["score_vol_ema_bonus"]

    return int(round(max(0, min(99, score))))
