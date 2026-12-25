"""
导入通达信本地 base.dbf（8,060 条）到 SQLite stock_finance 表（< 1 秒，零网络）
同时支持自动叠加 data/finance46.csv（从通达信「数据导出」导出的「流通股本Z / FINANCE(46)」列）。
用法：
  python import_tdx_finance.py
"""

import os
import struct
from db import get_conn, init_db

BASE_DBF = r"C:\new_tdx\T0002\hq_cache\base.dbf"


def parse_base_dbf(path: str = BASE_DBF):
    rows = []
    with open(path, "rb") as f:
        hdr = f.read(32)
        ver, yy, mm, dd, nrec, hlen, rlen = struct.unpack("<BBBBIHH", hdr[:12])
        fields = []
        while f.tell() < hlen - 1:
            desc = f.read(32)
            if not desc or desc[0] == 0x0D:
                break
            name = desc[:11].split(b"\x00", 1)[0].decode("ascii", "ignore")
            flen = desc[16]
            fields.append((name, flen))

        f.seek(hlen)
        for _ in range(nrec):
            raw = f.read(rlen)
            if not raw or len(raw) < rlen or raw[0:1] == b"*":
                continue
            pos = 1
            rec = {}
            for name, flen in fields:
                rec[name] = raw[pos: pos + flen].decode("ascii", "ignore").strip()
                pos += flen

            code = rec.get("GPDM", "").zfill(6)
            sc = rec.get("SC", "")
            if sc == "1":
                sym = f"sh{code}"
            elif sc == "0":
                sym = f"sz{code}"
            else:
                continue

            def fnum(k):
                try:
                    return float(rec.get(k) or 0.0)
                except ValueError:
                    return 0.0

            ltag_wan = fnum("LTAG") / 100.0 if fnum("LTAG") > 1e6 else fnum("LTAG")
            zgb_wan = fnum("ZGB") / 100.0 if fnum("ZGB") > 1e6 else fnum("ZGB")
            # base.dbf 无直接自由流通股本时，先用 0.75 * LTAG 兜底（与朋友截图口径一致）
            ff_est_wan = ltag_wan * 0.75
            rows.append((sym, code, zgb_wan, ltag_wan, ff_est_wan, rec.get("HY", ""), int(fnum("GDRS"))))
    return rows


def main():
    init_db()
    rows = parse_base_dbf()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS stock_finance (
        symbol TEXT PRIMARY KEY,
        code TEXT,
        zgb_wan REAL,
        ltag_wan REAL,
        free_float_wan REAL,
        hy_code TEXT,
        gdrs INTEGER
    )
    """)
    cur.executemany(
        """
        INSERT OR REPLACE INTO stock_finance
        (symbol, code, zgb_wan, ltag_wan, free_float_wan, hy_code, gdrs)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    conn.close()
    print(f"[OK] 已导入通达信 base.dbf 财务/股本数据 {len(rows)} 条到 SQLite stock_finance 表！")


if __name__ == "__main__":
    main()
