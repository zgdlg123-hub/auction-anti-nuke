"""
移动端 + 三星 Fold 8 Ultra 双屏作战终端本地服务
特性：
  - 监听 0.0.0.0:8765（电脑与手机连同一 Wi-Fi 即可直接访问，同时支持打包静态版发 GitHub Pages 5G 随时看）
  - 完整 API：
      GET  /                   -> 折叠屏双屏自适应作战看板
      GET  /api/latest         -> 今日选股 + 自动挂单优先级参谋
      GET  /api/portfolio      -> 模拟盘实时持仓、浮动盈亏与历史战绩
      POST /api/scan           -> 一键触发全市场扫描（?mode=live 或 ?mode=demo）
      POST /api/paper/buy      -> 模拟买入下单
      POST /api/paper/sell     -> 模拟卖出平仓
      POST /api/paper/reset    -> 重置模拟盘
      POST /api/sync           -> 一键同步最新选股与模拟账本到云盘 & GitHub
"""

import http.server
import json
import os
import socket
import socketserver
import subprocess
import sys
from urllib.parse import parse_qs, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from order_advisor import enrich_items_with_advice
from paper_trader import get_portfolio_snapshot, paper_buy, paper_sell, reset_ledger

LATEST_JSON = os.path.join(BASE_DIR, "output", "latest.json")
DASHBOARD_HTML = os.path.join(BASE_DIR, "dashboard.html")
PORT = 8765


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class Handler(http.server.BaseHTTPRequestHandler):
    def _send_json(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="ignore")
        return json.loads(raw) if raw else {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            with open(DASHBOARD_HTML, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/latest":
            if not os.path.exists(LATEST_JSON):
                self._send_json(404, {"error": "尚未出票，请先点击扫描"})
                return
            with open(LATEST_JSON, "r", encoding="utf-8") as f:
                payload = json.load(f)
            # 动态附带挂单建议与优先级
            port_snap = get_portfolio_snapshot(fetch_live=False)
            payload["items"] = enrich_items_with_advice(
                payload.get("items", []),
                payload.get("market", {}),
                total_capital=port_snap.get("total_equity", 100000.0),
            )
            self._send_json(200, payload)
            return

        if path == "/api/portfolio":
            snap = get_portfolio_snapshot(fetch_live=True)
            self._send_json(200, snap)
            return

        if path == "/api/kline":
            qs = parse_qs(parsed.query)
            code = (qs.get("code", [""])[0] or "").strip()
            if not code:
                self._send_json(400, {"error": "missing code"})
                return
            from db import load_daily_k
            from qt_realtime import to_tx_symbol
            sym = to_tx_symbol(code)
            bars = load_daily_k(sym)[-45:]
            if not bars:
                try:
                    import urllib.request as _ur
                    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,45,qfq"
                    raw = _ur.urlopen(url, timeout=6).read().decode("utf-8", errors="ignore")
                    node = json.loads(raw).get("data", {}).get(sym, {})
                    kl = node.get("qfqday") or node.get("day") or []
                    bars = [
                        {"date": k[0], "open": float(k[1]), "close": float(k[2]), "high": float(k[3]), "low": float(k[4]), "volume": float(k[5])}
                        for k in kl if len(k) >= 6
                    ]
                except Exception:
                    bars = []
            self._send_json(200, {"code": code, "bars": bars})
            return

        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/paper/buy":
                body = self._read_json()
                pos = paper_buy(
                    code=str(body["code"]),
                    name=str(body["name"]),
                    price=float(body["price"]),
                    shares=int(body["shares"]),
                    priority=str(body.get("priority", "P1")),
                    note=str(body.get("note", "")),
                )
                self._send_json(200, {"ok": True, "position": pos, "portfolio": get_portfolio_snapshot(fetch_live=False)})
                return

            if path == "/api/paper/sell":
                body = self._read_json()
                closed = paper_sell(
                    trade_id=int(body["id"]),
                    sell_price=float(body["price"]),
                    reason=str(body.get("reason", "手动模拟平仓")),
                )
                self._send_json(200, {"ok": True, "closed": closed, "portfolio": get_portfolio_snapshot(fetch_live=False)})
                return

            if path == "/api/paper/reset":
                body = self._read_json()
                reset_ledger(float(body.get("initial_cash", 100000.0)))
                self._send_json(200, {"ok": True, "portfolio": get_portfolio_snapshot(fetch_live=False)})
                return

            if path == "/api/scan":
                qs = parse_qs(parsed.query)
                mode = qs.get("mode", ["live"])[0]
                cmd = (
                    [sys.executable, os.path.join(BASE_DIR, "screener.py"), "--demo"]
                    if mode == "demo"
                    else [sys.executable, os.path.join(BASE_DIR, "daily_job.py"), "--morning"]
                )
                out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, timeout=90).decode("utf-8", errors="ignore")
                self._send_json(200, {"ok": True, "mode": mode, "log": out[-800:]})
                return

            if path == "/api/sync":
                cmd = [sys.executable, os.path.join(BASE_DIR, "cloud_sync.py")]
                out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, timeout=120).decode("utf-8", errors="ignore")
                self._send_json(200, {"ok": True, "log": out[-800:]})
                return

            self._send_json(404, {"error": "not found"})
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})

    def log_message(self, format, *args):
        pass


class ReusableTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True


if __name__ == "__main__":
    lan_ip = get_lan_ip()
    with ReusableTCPServer(("0.0.0.0", PORT), Handler) as httpd:
        print(f"[OK] 双屏作战终端已启动:")
        print(f"     本机电脑访问: http://127.0.0.1:{PORT}")
        print(f"     三星 Fold 8 Ultra 同 Wi-Fi 访问: http://{lan_ip}:{PORT}")
        httpd.serve_forever()
