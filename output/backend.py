"""Small live snapshot backend for the screener development set.

Run with `python3 backend.py`. It serves JSON on port 8000 and refreshes at
the US market open and close in America/New_York on weekdays.
"""
import json
import os
import sqlite3
import threading
from urllib.parse import urlparse, parse_qs
try:
    from sec_financials import statements
except Exception:
    statements = None
import time
from datetime import datetime, time as clock_time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PORT = int(os.getenv("SCREENER_BACKEND_PORT", "8000"))
DATABASE = Path(os.getenv("SCREENER_DATABASE", "snapshots.sqlite3"))
SYMBOLS = ["NASDAQ:AAPL", "NASDAQ:MSFT", "NASDAQ:NVDA", "NASDAQ:GOOGL", "NASDAQ:AMZN",
           "NASDAQ:TSLA", "NASDAQ:AMD", "NASDAQ:INTC", "NYSE:JPM", "NYSE:CAT",
           "NYSE:O", "NYSE:KO", "NYSE:WMT", "NYSE:DIS", "NYSE:BA", "NYSE:GM",
           "NYSE:TM", "NASDAQ:BABA", "NYSE:SHOP", "NYSE:AGM"]
FIELDS = ["name", "close", "market_cap_basic", "price_earnings_ttm", "sector",
          "industry", "average_volume_30d_calc", "Volatility.M",
          "price_book_fq", "dividends_yield", "operating_margin_ttm",
          "free_cash_flow_ttm", "cash_f_operating_activities_ttm",
          "total_cash_dividends_paid_ttm", "dividend_payout_ratio_ttm",
          "total_debt_to_ebitda_fq"]
EASTERN = ZoneInfo("America/New_York")


def fetch_snapshot():
    payload = {"symbols": {"tickers": SYMBOLS}, "columns": FIELDS}
    request = Request("https://scanner.tradingview.com/america/scan",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "User-Agent": "GPT-Screener/1.0"})
    with urlopen(request, timeout=30) as response:
        result = json.load(response)
    if result.get("totalCount") != len(SYMBOLS):
        raise RuntimeError("The market data provider returned an incomplete snapshot")
    return result["data"]


def save_snapshot(rows, session):
    with sqlite3.connect(DATABASE) as db:
        db.execute("CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, captured_at TEXT, session TEXT, data TEXT)")
        db.execute("INSERT INTO snapshots(captured_at, session, data) VALUES (?, ?, ?)",
                   (datetime.now(EASTERN).isoformat(), session, json.dumps(rows)))
        db.commit()


def latest_snapshot():
    with sqlite3.connect(DATABASE) as db:
        db.execute("CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, captured_at TEXT, session TEXT, data TEXT)")
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT captured_at, session, data FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return {"captured_at": None, "session": None, "rows": []}
    return {"captured_at": row["captured_at"], "session": row["session"], "rows": json.loads(row["data"])}


def refresh(session):
    save_snapshot(fetch_snapshot(), session)


def scheduler():
    seen = set()
    while True:
        now = datetime.now(EASTERN)
        session = None
        if now.weekday() < 5 and now.time() >= clock_time(9, 30) and now.time() < clock_time(9, 35):
            session = "open"
        if now.weekday() < 5 and now.time() >= clock_time(16, 0) and now.time() < clock_time(16, 5):
            session = "close"
        key = (now.date().isoformat(), session)
        if session and key not in seen:
            try:
                refresh(session)
            except Exception as error:
                print(f"Refresh failed: {error}", flush=True)
            seen.add(key)
        time.sleep(20)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/financials":
            ticker = parse_qs(parsed.query).get("ticker", [""])[0].upper()
            allowed = {s.split(":")[-1] for s in SYMBOLS}
            if not ticker or ticker not in allowed or statements is None:
                self.send_error(404)
                return
            try:
                body = {"ticker": ticker, "statements": statements(ticker)}
            except Exception as error:
                body = {"ticker": ticker, "error": str(error)}
        elif parsed.path == "/api/health":
            body = {"status": "ok", "symbols": len(SYMBOLS), "latest": latest_snapshot()["captured_at"]}
        elif self.path == "/api/snapshot":
            body = latest_snapshot()
        else:
            self.send_error(404)
            return
        content = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_):
        return


if __name__ == "__main__":
    threading.Thread(target=scheduler, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
