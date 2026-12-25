"""
高速多源断点续传 6~7 年日 K 入库脚本（支持 baostock 零限流长连接 & 腾讯直连）
用法：
  # 推荐：baostock 多进程零限流，一口气补齐全部 3,052 只沪深主板 6 年日 K
  python sync_6y_pool.py --all --source baostock --workers 4

  # 备用：腾讯直连
  python sync_6y_pool.py --all --source tx --workers 4
"""

import argparse
import json
import random
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from typing import List, Tuple

from db import get_conn, init_db
from qt_realtime import load_main_board_symbols


def get_cached_symbols(min_rows: int = 200) -> set:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT symbol FROM daily_k_cache GROUP BY symbol HAVING COUNT(*) >= ?",
        (min_rows,),
    )
    done = {r["symbol"] for r in cur.fetchall()}
    conn.close()
    return done


def bulk_insert(batch_rows: List[tuple]) -> None:
    if not batch_rows:
        return
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("PRAGMA synchronous = OFF")
    cur.execute("PRAGMA journal_mode = WAL")
    cur.executemany(
        """
        INSERT OR REPLACE INTO daily_k_cache
        (symbol, trade_date, open, high, low, close, volume, pct_chg)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        batch_rows,
    )
    conn.commit()
    conn.close()


def _bs_worker_chunk(args: Tuple[List[str], str, str]) -> Tuple[int, List[tuple]]:
    """每个独立子进程维护一个 baostock TCP 长连接，彻底零 HTTP 限流。"""
    syms, start_date, end_date = args
    import baostock as bs

    lg = bs.login()
    if lg.error_code != "0":
        return 0, []

    ok = 0
    rows: List[tuple] = []
    try:
        for sym in syms:
            bs_code = f"{sym[:2]}.{sym[2:]}"  # sh600000 -> sh.600000
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,open,high,low,close,volume,pctChg",
                start_date=start_date,
                end_date=end_date,
                frequency="d",
                adjustflag="2",  # 前复权
            )
            if rs.error_code != "0":
                continue
            sym_rows = []
            while rs.next():
                r = rs.get_row_data()
                if len(r) < 7 or not r[1] or not r[4]:
                    continue
                try:
                    sym_rows.append((
                        sym,
                        r[0],
                        float(r[1]),
                        float(r[2]),
                        float(r[3]),
                        float(r[4]),
                        float(r[5] or 0.0) / 100.0,  # 股 -> 手（对齐腾讯口径）
                        round(float(r[6] or 0.0), 4),
                    ))
                except ValueError:
                    continue
            if sym_rows:
                rows.extend(sym_rows)
                ok += 1
    finally:
        bs.logout()
    return ok, rows


def fetch_tx_6y_direct(sym: str, start_year: int = 2020, end_year: int = 2026) -> Tuple[str, List[tuple]]:
    ranges = [
        (f"{start_year}-01-01", f"{start_year + 2}-06-30"),
        (f"{start_year + 2}-07-01", f"{start_year + 4}-12-31"),
        (f"{start_year + 5}-01-01", f"{end_year}-12-31"),
    ]
    by_date = {}
    for sd, ed in ranges:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,{sd},{ed},640,qfq"
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                raw = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", errors="ignore")
                obj = json.loads(raw)
                node = obj.get("data", {}).get(sym, {})
                klines = node.get("qfqday") or node.get("day") or []
                for k in klines:
                    if len(k) < 6:
                        continue
                    by_date[str(k[0])] = (float(k[1]), float(k[3]), float(k[4]), float(k[2]), float(k[5]))
                break
            except Exception:
                if attempt == 0:
                    time.sleep(0.5)
        time.sleep(0.08)

    if not by_date:
        return sym, []
    dates = sorted(by_date.keys())
    rows = []
    prev_c = None
    for dt in dates:
        op, hi, lo, cl, vol = by_date[dt]
        pct = ((cl - prev_c) / prev_c * 100.0) if (prev_c and prev_c > 0) else 0.0
        prev_c = cl
        rows.append((sym, dt, op, hi, lo, cl, vol, round(pct, 4)))
    return sym, rows


def run_baostock(targets: List[str], workers: int, start_date: str, end_date: str) -> None:
    t0 = time.perf_counter()
    # 每 25 只切一片交给进程池，每完成一片立即落盘 SQLite（随时中断不丢进度）
    chunk_size = 25
    chunks = [targets[i: i + chunk_size] for i in range(0, len(targets), chunk_size)]
    done_syms = 0
    ok_total = 0
    bars_total = 0

    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_bs_worker_chunk, (ch, start_date, end_date)): len(ch) for ch in chunks}
        for fut in as_completed(futs):
            sz = futs[fut]
            done_syms += sz
            try:
                ok, rows = fut.result()
                if rows:
                    bulk_insert(rows)
                    ok_total += ok
                    bars_total += len(rows)
            except Exception:
                pass
            if done_syms % 100 < chunk_size or done_syms == len(targets):
                elapsed = time.perf_counter() - t0
                rate = done_syms / elapsed if elapsed > 0 else 0
                eta = (len(targets) - done_syms) / rate if rate > 0 else 0
                print(
                    f"  [baostock] 进度 {done_syms:4d}/{len(targets)} | 成功 {ok_total:4d} | "
                    f"入库 {bars_total:9,d} 根 | {rate:4.1f} 只/秒 | 预计剩余 {eta:.0f}s",
                    flush=True,
                )
    print(f"[DONE] baostock 全量同步完成！成功 {ok_total}/{len(targets)} 只，耗时 {time.perf_counter() - t0:.1f}s", flush=True)


def run_tx(targets: List[str], workers: int) -> None:
    t0 = time.perf_counter()
    ok_cnt = 0
    total_bars = 0
    buf: List[tuple] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_tx_6y_direct, s): s for s in targets}
        for idx, fut in enumerate(as_completed(futs), 1):
            sym, rows = fut.result()
            if rows:
                buf.extend(rows)
                ok_cnt += 1
                total_bars += len(rows)
            if len(buf) >= 40000 or idx == len(targets):
                bulk_insert(buf)
                buf.clear()
            if idx % 100 == 0 or idx == len(targets):
                elapsed = time.perf_counter() - t0
                rate = idx / elapsed if elapsed > 0 else 0
                print(f"  [tx] 进度 {idx:4d}/{len(targets)} | 成功 {ok_cnt:4d} | 入库 {total_bars:9,d} 根 | {rate:.1f} 只/秒", flush=True)
    print(f"[DONE] tx 同步完成！成功 {ok_cnt}/{len(targets)} 只，耗时 {time.perf_counter() - t0:.1f}s", flush=True)


def main():
    parser = argparse.ArgumentParser(description="多源 6~7 年日 K 入库 SQLite")
    parser.add_argument("--source", choices=["baostock", "tx"], default="baostock", help="数据源")
    parser.add_argument("--limit", type=int, default=0, help="同步数量 (0 表示全量)")
    parser.add_argument("--all", action="store_true", help="同步全市场 3,052 只沪深主板")
    parser.add_argument("--workers", type=int, default=4, help="并发数")
    args = parser.parse_args()

    init_db()
    all_syms = load_main_board_symbols()
    done = get_cached_symbols()
    if args.all or args.limit <= 0:
        targets = [s for s in all_syms if s not in done]
    else:
        rng = random.Random(20261225)
        shuffled = list(all_syms)
        rng.shuffle(shuffled)
        targets = [s for s in shuffled[: args.limit] if s not in done]

    print(f"全市场主板: {len(all_syms)} 只 | 已入库: {len(done)} 只 | 待补齐: {len(targets)} 只 | 渠道={args.source} | 并发={args.workers}", flush=True)
    if not targets:
        print("[OK] 全部 3,052 只沪深主板已入库完毕！", flush=True)
        return

    if args.source == "baostock":
        run_baostock(targets, args.workers, "2020-01-01", "2026-12-26")
    else:
        run_tx(targets, args.workers)


if __name__ == "__main__":
    main()
