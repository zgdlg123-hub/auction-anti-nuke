"""
通达信本地 .day 二进制文件极速导入器（5 秒把全市场 3,052 只沪深主板 6 年日 K 全部导进 SQLite！）
默认读取路径: C:\\new_tdx\\vipdoc\\{sh,sz}\\lday\\*.day
用法:
  python import_tdx_day.py
  python import_tdx_day.py --tdx-dir D:\\new_tdx --start 2020-01-01
"""

import argparse
import os
import struct
import time
from typing import List, Tuple

from db import get_conn, init_db
from qt_realtime import load_main_board_symbols


def parse_day_file(filepath: str, symbol: str, start_int: int) -> List[tuple]:
    """
    通达信 .day 文件每条记录固定 32 字节 (little-endian):
      date(I), open(I), high(I), low(I), close(I), amount(f), volume(I), reserved(I)
    价格单位为分（需除以 100.0）；volume 单位为股（除以 100.0 转为手）。
    """
    rows: List[tuple] = []
    prev_c = None
    with open(filepath, "rb") as f:
        data = f.read()
    n = len(data) // 32
    for i in range(n):
        rec = struct.unpack_from("<IIIIIfII", data, i * 32)
        d_int, op_i, hi_i, lo_i, cl_i, _amt, vol_i, _res = rec
        if d_int < start_int:
            prev_c = cl_i / 100.0
            continue
        op = op_i / 100.0
        hi = hi_i / 100.0
        lo = lo_i / 100.0
        cl = cl_i / 100.0
        vol_hand = vol_i / 100.0
        if cl <= 0 or op <= 0:
            continue
        dt_str = f"{d_int // 10000:04d}-{(d_int // 100) % 100:02d}-{d_int % 100:02d}"
        pct = ((cl - prev_c) / prev_c * 100.0) if (prev_c and prev_c > 0) else 0.0
        prev_c = cl
        rows.append((symbol, dt_str, op, hi, lo, cl, vol_hand, round(pct, 4)))
    return rows


def main():
    parser = argparse.ArgumentParser(description="导入通达信本地 .day 日线到 SQLite")
    parser.add_argument("--tdx-dir", default=r"C:\new_tdx", help="通达信安装目录")
    parser.add_argument("--start", default="2020-01-01", help="起始日期 YYYY-MM-DD")
    args = parser.parse_args()

    init_db()
    start_int = int(args.start.replace("-", ""))
    symbols = load_main_board_symbols()
    print(f"目标沪深主板股票: {len(symbols)} 只 | 读取目录: {args.tdx_dir} | 起始日期: {args.start}")

    t0 = time.perf_counter()
    ok = 0
    total_bars = 0
    buf: List[tuple] = []

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("PRAGMA synchronous = OFF")
    cur.execute("PRAGMA journal_mode = WAL")

    for sym in symbols:
        market = sym[:2]  # sh / sz
        fp = os.path.join(args.tdx_dir, "vipdoc", market, "lday", f"{sym}.day")
        if not os.path.exists(fp):
            continue
        rows = parse_day_file(fp, sym, start_int)
        if not rows:
            continue
        buf.extend(rows)
        ok += 1
        total_bars += len(rows)
        if len(buf) >= 100000:
            cur.executemany(
                "INSERT OR REPLACE INTO daily_k_cache (symbol, trade_date, open, high, low, close, volume, pct_chg) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                buf,
            )
            buf.clear()

    if buf:
        cur.executemany(
            "INSERT OR REPLACE INTO daily_k_cache (symbol, trade_date, open, high, low, close, volume, pct_chg) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            buf,
        )
    conn.commit()
    conn.close()

    print(f"[DONE] 极速导入完成！成功 {ok}/{len(symbols)} 只，共写入 {total_bars:,} 根日 K，耗时 {time.perf_counter() - t0:.2f} 秒！")


if __name__ == "__main__":
    main()
