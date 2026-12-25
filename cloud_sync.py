"""
一键同步到 GitHub (自动发布 GitHub Pages 给三星 Fold 手机 5G 随时访问) + Google Drive 云盘
用法：
  python cloud_sync.py
"""

import json
import os
import shutil
import subprocess
from datetime import datetime

from order_advisor import enrich_items_with_advice
from paper_trader import get_portfolio_snapshot

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCS_DIR = os.path.join(BASE_DIR, "docs")
DOCS_DATA = os.path.join(DOCS_DIR, "data")
LATEST_JSON = os.path.join(BASE_DIR, "output", "latest.json")
LEDGER_JSON = os.path.join(BASE_DIR, "data", "paper_ledger.json")
DRIVE_FOLDER_ID = "1Hk_YijpLswj2g7A_7YWccODOhwu7lNBw"


def build_static_site():
    os.makedirs(DOCS_DATA, exist_ok=True)
    shutil.copy2(os.path.join(BASE_DIR, "dashboard.html"), os.path.join(DOCS_DIR, "index.html"))

    if os.path.exists(LATEST_JSON):
        with open(LATEST_JSON, "r", encoding="utf-8") as f:
            payload = json.load(f)
        snap = get_portfolio_snapshot(fetch_live=False)
        payload["items"] = enrich_items_with_advice(
            payload.get("items", []), payload.get("market", {}), total_capital=snap.get("total_equity", 100000.0)
        )
        with open(os.path.join(DOCS_DATA, "latest.json"), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    if os.path.exists(LEDGER_JSON):
        shutil.copy2(LEDGER_JSON, os.path.join(DOCS_DATA, "paper_ledger.json"))
    print("[OK] 已生成 GitHub Pages 静态包: docs/index.html + docs/data/*.json")


def sync_github():
    if not os.path.exists(os.path.join(BASE_DIR, ".git")):
        print("[SKIP] 尚未初始化 Git 仓库，跳过 GitHub 推送。")
        return
    try:
        subprocess.run(["git", "add", "-A"], cwd=BASE_DIR, check=True)
        status = subprocess.check_output(["git", "status", "--porcelain"], cwd=BASE_DIR).decode("utf-8").strip()
        if not status:
            print("[OK] GitHub 已是最新，无需新提交。")
            return
        msg = f"auto: sync picks & paper ledger {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        subprocess.run(["git", "commit", "-m", msg], cwd=BASE_DIR, check=True)
        subprocess.run(["git", "push", "origin", "main"], cwd=BASE_DIR, check=True)
        print("[OK] 已自动推送到 GitHub 并触发 Pages 更新！")
    except Exception as e:
        print(f"[WARN] GitHub 推送提示: {e}")


def sync_gdrive():
    """把最新选股 JSON、模拟账本与核心页面同步上传到 Google Drive auction_anti_nuke 文件夹。"""
    targets = [
        os.path.join(DOCS_DATA, "latest.json"),
        os.path.join(DOCS_DATA, "paper_ledger.json"),
        os.path.join(BASE_DIR, "dashboard.html"),
    ]
    for fp in targets:
        if not os.path.exists(fp):
            continue
        try:
            subprocess.run(
                ["gdrive", "mutate", "upload", fp, "--parent", DRIVE_FOLDER_ID],
                shell=True,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print(f"[OK] 已同步到 Google Drive: {os.path.basename(fp)}")
        except Exception as e:
            print(f"[WARN] Drive 同步跳过 {os.path.basename(fp)}: {e}")


def main():
    build_static_site()
    sync_github()
    sync_gdrive()


if __name__ == "__main__":
    main()
