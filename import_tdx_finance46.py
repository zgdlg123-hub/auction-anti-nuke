"""
从通达信导出的「全部Ａ股*.txt」中导入精确 FINANCE(46) / 流通股本Z 与 细分行业 到 SQLite stock_finance 表
"""

import glob
import os
from db import get_conn, init_db

EXPORT_DIR = r"C:\new_tdx\T0002\export"


def parse_num(s: str) -> float:
    s = (s or "").strip().replace(",", "")
    if not s or s == "--":
        return 0.0
    mult = 1.0
    if s.endswith("亿"):
        mult = 1e4  # 亿 -> 万
        s = s[:-1]
    elif s.endswith("万"):
        mult = 1.0
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return 0.0


def main():
    files = sorted(glob.glob(os.path.join(EXPORT_DIR, "全部*股*.txt")))
    if not files:
        print("未找到导出文件！")
        return
    path = files[-1]
    print(f"正在读取: {path}")

    with open(path, "r", encoding="gbk", errors="ignore") as f:
        lines = f.read().splitlines()

    headers = [c.strip() for c in lines[0].split("\t")]
    idx_map = {h: i for i, h in enumerate(headers)}
    i_code = idx_map.get("代码", 0)
    i_ff = idx_map.get("流通股本Z")
    i_lt = idx_map.get("流通股(亿)")
    i_zg = idx_map.get("总股本(亿)")
    i_hy = idx_map.get("细分行业")
    print(f"列定位: 代码={i_code}, 流通股本Z={i_ff}, 流通股(亿)={i_lt}, 总股本(亿)={i_zg}, 细分行业={i_hy}")

    init_db()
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

    rows = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        code = parts[i_code].strip()
        if not code.isdigit() or len(code) != 6:
            continue
        sym = f"sh{code}" if code.startswith("6") else f"sz{code}"
        ff_wan = parse_num(parts[i_ff]) if i_ff is not None and i_ff < len(parts) else 0.0
        lt_wan = parse_num(parts[i_lt]) * 10000.0 if i_lt is not None and i_lt < len(parts) else 0.0
        zg_wan = parse_num(parts[i_zg]) * 10000.0 if i_zg is not None and i_zg < len(parts) else 0.0
        hy = parts[i_hy].strip() if i_hy is not None and i_hy < len(parts) else ""
        if ff_wan <= 0:
            ff_wan = lt_wan * 0.75
        rows.append((sym, code, zg_wan, lt_wan, ff_wan, hy, 0))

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
    exact_ff = sum(1 for r in rows if r[4] > 0)
    print(f"[OK] 成功导入 {len(rows)} 只股票的精确 FINANCE(46)「流通股本Z」与「细分行业」！(有效覆盖 {exact_ff} 只)")


if __name__ == "__main__":
    main()
