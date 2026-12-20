"""Run with python3 financials_server.py. Set SEC_USER_AGENT privately."""
import json
import os
import re
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

ORIGIN = os.getenv("SCREENER_ORIGIN", "https://11mmac.github.io")

@lru_cache(maxsize=128)
def sec_json(url, day):
    request = Request(url, headers={"User-Agent": os.environ["SEC_USER_AGENT"]})
    with urlopen(request, timeout=20) as response:
        return json.load(response)

def insider_activity(ticker):
    day = int(time.time() // 86400)
    companies = sec_json("https://www.sec.gov/files/company_tickers.json", day)
    cik = next((entry["cik_str"] for entry in companies.values() if entry["ticker"] == ticker), None)
    if cik is None:
        return []
    data = sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", day)
    recent = data.get("filings", {}).get("recent", {})
    cutoff = time.time() - 365 * 86400
    out = []
    for i, form in enumerate(recent.get("form", [])):
        if form not in ("3", "4", "5"):
            continue
        filed = recent.get("filingDate", [])[i]
        if time.mktime(time.strptime(filed, "%Y-%m-%d")) < cutoff:
            continue
        out.append({"form": form, "filed": filed, "accession": recent.get("accessionNumber", [])[i],
                    "reporting_owner": recent.get("reportingOwnerName", [])[i] if i < len(recent.get("reportingOwnerName", [])) else None,
                    "primary_document": recent.get("primaryDocument", [])[i]})
    return out[:100]

def buyback_activity(ticker):
    facts = statements(ticker)
    for tag in ("PaymentsForRepurchaseOfCommonStock", "StockRepurchasedAndRetiredDuringPeriodValue"):
        units = facts.get(tag, {}).get("units", {}).get("USD", [])
        annual = [x for x in units if x.get("form") in ("10-K", "10-K/A")]
        if annual:
            latest = sorted(annual, key=lambda x: x.get("end", ""))[-1]
            return {"reported": True, "tag": tag, "end": latest.get("end"), "value": latest.get("val")}
    return {"reported": False}

def sec_summary(ticker):
    day = int(time.time() // 86400)
    companies = sec_json("https://www.sec.gov/files/company_tickers.json", day)
    cik = next((entry["cik_str"] for entry in companies.values() if entry["ticker"] == ticker), None)
    if cik is None:
        return {}
    facts = sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", day)
    dei = facts.get("facts", {}).get("dei", {})
    us = facts.get("facts", {}).get("us-gaap", {})
    shares = []
    for share_tag in ("EntityCommonStockSharesOutstanding", "CommonStockSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"):
        shares.extend(dei.get(share_tag, {}).get("units", {}).get("shares", []))
        shares.extend(us.get(share_tag, {}).get("units", {}).get("shares", []))
    shares = sorted(shares, key=lambda x: (x.get("end", ""), x.get("filed", "")))[-1].get("val") if shares else None
    div_tags = ("PaymentsOfDividends", "PaymentsOfDividendsCommonStock", "DividendsCommonStockCash", "Dividends", "CommonStockDividendsPerShareDeclared")
    div = None
    for tag in div_tags:
        items = [x for x in us.get(tag, {}).get("units", {}).get("USD", []) if x.get("form") in ("10-K", "10-K/A")]
        if items:
            div = sorted(items, key=lambda x: x.get("end", ""))[-1].get("val")
            break
    return {"shares_outstanding": shares, "dividends_paid": div}

def market_snapshot(ticker):
    payload = {"symbols": {"tickers": ["NASDAQ:" + ticker, "NYSE:" + ticker]},
               "columns": ["price_book_fq", "dividend_payout_ratio_ttm"]}
    request = Request("https://scanner.tradingview.com/america/scan",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "User-Agent": "GPT-Screener/1.0"})
    with urlopen(request, timeout=15) as response:
        result = json.load(response)
    for row in result.get("data", []):
        values = row.get("d", [])
        if any(value is not None for value in values):
            return {"price_to_book": values[0], "payout_ratio": values[1]}
    return {"price_to_book": None, "payout_ratio": None}

def statements(ticker):
    day = int(time.time() // 86400)
    companies = sec_json("https://www.sec.gov/files/company_tickers.json", day)
    cik = next((entry["cik_str"] for entry in companies.values() if entry["ticker"] == ticker), None)
    if cik is None:
        raise LookupError
    facts = sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", day)
    return facts.get("facts", {}).get("us-gaap", {})

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = urlsplit(self.path)
        if route.path != "/api/financials":
            return self.send_error(404)
        ticker = parse_qs(route.query).get("ticker", [""])[0]
        if self.headers.get("Origin") != ORIGIN or not re.fullmatch(r"[A-Z0-9.-]{1,16}", ticker):
            return self.send_error(403)
        try:
            statement_data = statements(ticker)
            try:
                insider_data = insider_activity(ticker)
            except Exception:
                insider_data = []
            try:
                buyback_data = buyback_activity(ticker)
            except Exception:
                buyback_data = {"reported": False}
            try:
                summary_data = sec_summary(ticker)
            except Exception:
                summary_data = {}
            status, data = 200, {"statements": statement_data, "summary": summary_data, "insiders": insider_data, "buybacks": buyback_data}
        except LookupError:
            status, data = 404, {"error": "Ticker unavailable in SEC company facts."}
        except (OSError, ValueError, KeyError):
            status, data = 503, {"error": "SEC data is temporarily unavailable."}
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Access-Control-Allow-Origin", ORIGIN)
        self.send_header("Vary", "Origin")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler).serve_forever()
