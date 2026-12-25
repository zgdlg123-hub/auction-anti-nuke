"""
B 池（低开反核 / 长腿低吸）配置与阈值参数
包含：四道硬闸、融合版硬风控、筹码峰压力与均量体制、反推打分权重。
"""

CFG = {
    # 四道硬闸 (prefilter)
    "price_min": 1.5,              # 开盘价下限 (元)
    "price_max": 150.0,            # 开盘价上限 (元)
    "fmv_min_yi": 8.0,             # 流通市值下限 (亿)
    "fmv_max_yi": 800.0,           # 流通市值上限 (亿)
    "min_amt_wan": 300.0,          # 竞价成交额下限 (万)
    "gap_min": -7.0,               # 7年寻优冠军区间下限 (%)：过滤极端核按钮
    "gap_max": -1.5,               # 7年寻优冠军区间上限 (%)：砍掉胜率垫底的浅低开

    # 两步排序截断
    "cap_b": 16,                   # 第一步：按竞价成交额 K0 截断前 N 只
    "display_top_n": 5,            # 第二步：命中九式并打分后，表内只显示前 N 只

    # 气质二次判定阈值 (昨日未板且低开 <= -0.5%)
    "temper_gap_threshold": -0.5,
    "weibi_grab_chip": 70.0,       # 委比 >= 70% -> 低开抢筹
    "weibi_support": 40.0,         # 委比 40~70% -> 低开承接

    # 低吸长腿 8 (F8_long_leg)
    "ll_active_lookback": 10,      # 近 N 日内存在活跃涨停/大阳
    "ll_big_yang_pct": 6.0,        # 大阳线定义: 涨幅 >= 6%
    "ll_lower_shadow_min": 0.25,   # 近 5 日下影线占当日振幅比例 >= 25%
    "ll_pullback_from_high": 0.0,  # 允许 0% ~ -18% (不误杀昨日涨停今日低开分歧的龙头)
    "ll_pullback_max_depth": -18.0,# 跌破 -18% 视为破位弱势股，不接飞刀
    "ll_vol_ratio_min": 3.0,       # 今日竞价量比下限

    # 反核标 8 (F8_anti_nuke)
    "an_drop_pct": -4.0,           # 昨日大阴/重挫跌幅 <= -4%
    "an_strong_trend_20d": 25.0,   # 强趋势人气股定义：近 20 日涨幅 >= 25%
    "an_strong_yang_pct": 3.5,     # 强趋势股昨日收中阳 >= 3.5% 且今日反常低开也计入强分歧
    "an_gap_min": -6.5,            # 拒绝极端一字核按钮
    "an_weibi_min": 30.0,          # 委比承接下限

    # 筹码峰上方套牢压力 & 均量线体制 (来自评价系统精华融合)
    "chip_lookback_days": 60,      # 筹码估算回看 60 日
    "chip_upper_band_pct": 0.10,   # 上方 10% 区间套牢比例
    "chip_clean_threshold": 0.22,  # 上方 10% 套牢盘 <= 22% 视为“筹码干净”
    "chip_hard_max": 0.30,         # 7年样本外验证冠军硬过滤：上方 10% 套牢盘 > 30% 直接剔除
    "chip_heavy_threshold": 0.45,  # 上方 10% 套牢盘 >= 45% 视为“重套牢压力”
    "vol_ema_fast": 5,
    "vol_ema_slow": 60,

    # 融合版硬风控红线 + 11,498笔无偏检验防大面双盾
    "risk_max_20d_gain": 85.0,     # 近 20 日涨幅 >= 85% 禁入 (防接高位妖股顶)
    "risk_max_5d_gain": 25.0,      # 防大面盾1：近 5 日涨幅 >= 25% 禁入 (砍掉高位退潮接刀)
    "risk_max_bias20": 20.0,       # 防大面盾2：开盘偏离 MA20 >= 20% 禁入 (砍掉21%大面)
    "risk_min_avg_amt_20d_wan": 5000.0,  # 近 20 日日均成交额下限 (万，防僵尸股)
    "risk_min_amt_wan": 1800.0,    # 融合版参考竞价额下限 (万)

    # 深洗✓ 严选过滤阈值 (对齐 15 样本 2/15 严选标准)
    "dw_require_both_hits": True,
    "dw_gap_max": -2.5,
    "dw_weibi_min": 70.0,
    "dw_chengjie_min": 0.70,
    "dw_vr_min": 15.0,

    # B 池综合打分权重 (基于 15 样本回归 R² ≈ 0.981 + 筹码/量能修正)
    "score_base": 18.0,
    "score_hit_long_leg": 16.0,    # 11,498笔无偏验证：反核标 8 胜率/EV 显著领先，适当向反核倾斜
    "score_hit_anti_nuke": 22.0,
    "score_gap_depth_coef": 2.6,
    "score_gap_depth_cap": 6.5,
    "score_vr_log_coef": 3.5,
    "score_grab_chip_bonus": 8.0,
    "score_track_weight": 0.9,
    "score_temp_coef": 0.08,
    "score_chip_clean_bonus": 4.0,   # 上方筹码干净加分
    "score_chip_heavy_penalty": -5.0,# 上方重套牢扣分
    "score_vol_ema_bonus": 3.0,      # EMA5 > EMA60 资金活跃周期加分

    # 盘中熔断阈值
    "circuit_breaker_limit_down": 25,
}
