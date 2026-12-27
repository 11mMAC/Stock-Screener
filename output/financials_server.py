"""Run with python3 financials_server.py. Set SEC_USER_AGENT privately."""
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

ORIGIN = os.getenv("SCREENER_ORIGIN", "https://11mmac.github.io")
ANNUAL_FORMS = ("10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A")
FORM4_CODE_LABELS = {
    "P": "Buy",
    "S": "Sale",
    "A": "Grant",
    "F": "Tax Withheld",
    "M": "Option/RSU Exercise",
    "G": "Gift",
    "D": "Disposition to Issuer",
    "C": "Conversion",
    "J": "Other",
}
GOVERNANCE_8K_ITEMS = {
    "5.02": "Officer / Director Change",
    "5.03": "Bylaws / Charter Amendment",
    "5.07": "Shareholder Vote Results",
}

@lru_cache(maxsize=128)
def sec_json(url, day):
    request = Request(url, headers={"User-Agent": os.environ["SEC_USER_AGENT"]})
    with urlopen(request, timeout=20) as response:
        return json.load(response)

@lru_cache(maxsize=512)
def sec_text(url, day):
    time.sleep(0.11)
    request = Request(url, headers={"User-Agent": os.environ["SEC_USER_AGENT"]})
    with urlopen(request, timeout=8) as response:
        return response.read().decode("utf-8", errors="replace")

def lookup_cik(ticker, day):
    companies = sec_json("https://www.sec.gov/files/company_tickers.json", day)
    return next((entry["cik_str"] for entry in companies.values() if entry["ticker"] == ticker), None)

def edgar_doc_url(cik, accession, primary_document):
    if not cik or not accession or not primary_document:
        return None
    accn_nodash = accession.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn_nodash}/{primary_document}"

def format_person_name(raw_name):
    name = (raw_name or "").strip()
    if not name:
        return ""
    if name == name.upper() and "," not in name:
        parts = name.split()
        if len(parts) >= 2 and not any(w in parts for w in ("LLC", "LP", "INC", "CORP", "TRUST", "FUND", "PARTNERS", "CAPITAL", "MANAGEMENT", "HOLDINGS")):
            reordered = parts[1:] + [parts[0]]
            return " ".join(p.title() if len(p) > 1 else p.upper() + "." for p in reordered)
        return " ".join(p.title() for p in parts)
    return name

def _xml_text(node, path):
    found = node.find(path) if node is not None else None
    return found.text.strip() if found is not None and found.text else ""

def _xml_flag(node, path):
    return _xml_text(node, path).lower() in ("1", "true", "yes")

def parse_form4_xml(cik, accession, primary_document, day):
    if not primary_document:
        return None
    raw_doc = primary_document.split("/")[-1]
    if not raw_doc.lower().endswith(".xml"):
        return None
    xml_url = edgar_doc_url(cik, accession, raw_doc)
    xml_body = sec_text(xml_url, day)
    root = ET.fromstring(xml_body)
    issuer_cik_raw = _xml_text(root, "issuer/issuerCik")
    if issuer_cik_raw:
        try:
            if int(issuer_cik_raw) != int(cik):
                return {"skip_non_issuer": True}
        except ValueError:
            pass
    owner = root.find("reportingOwner")
    raw_name = _xml_text(owner, "reportingOwnerId/rptOwnerName")
    owner_cik = _xml_text(owner, "reportingOwnerId/rptOwnerCik")
    is_director = _xml_flag(owner, "reportingOwnerRelationship/isDirector")
    is_officer = _xml_flag(owner, "reportingOwnerRelationship/isOfficer")
    is_ten_pct = _xml_flag(owner, "reportingOwnerRelationship/isTenPercentOwner")
    officer_title = _xml_text(owner, "reportingOwnerRelationship/officerTitle")
    if officer_title:
        role = officer_title
    elif is_director and is_ten_pct:
        role = "Director · 10% Owner"
    elif is_director:
        role = "Director"
    elif is_ten_pct:
        role = "10% Owner"
    elif is_officer:
        role = "Officer"
    else:
        role = "Insider"

    grouped = {}
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        tx_date = _xml_text(tx, "transactionDate/value")
        code = _xml_text(tx, "transactionCoding/transactionCode").upper()
        acq_disp = _xml_text(tx, "transactionAmounts/transactionAcquiredDisposedCode/value").upper()
        shares_str = _xml_text(tx, "transactionAmounts/transactionShares/value")
        price_str = _xml_text(tx, "transactionAmounts/transactionPricePerShare/value")
        try:
            shares = float(shares_str) if shares_str else 0.0
        except ValueError:
            shares = 0.0
        try:
            price = float(price_str) if price_str else None
        except ValueError:
            price = None
        if not code and shares == 0.0:
            continue
        key = (tx_date, code, acq_disp)
        entry = grouped.setdefault(key, {"shares": 0.0, "priced_shares": 0.0, "value": 0.0, "has_price": False})
        entry["shares"] += shares
        if price is not None:
            entry["has_price"] = True
            entry["priced_shares"] += shares
            entry["value"] += shares * price

    transactions = []
    for (tx_date, code, acq_disp), agg in grouped.items():
        avg_price = (agg["value"] / agg["priced_shares"]) if agg["has_price"] and agg["priced_shares"] > 0 else None
        total_value = round(agg["value"], 2) if agg["has_price"] else None
        transactions.append({
            "date": tx_date,
            "code": code,
            "action": FORM4_CODE_LABELS.get(code, code or "Filing"),
            "open_market": code in ("P", "S"),
            "acquired_disposed": acq_disp,
            "shares": round(agg["shares"], 4),
            "price": round(avg_price, 4) if avg_price is not None else None,
            "value": total_value,
        })
    return {
        "raw_name": raw_name,
        "owner_name": format_person_name(raw_name),
        "owner_cik": owner_cik,
        "role": role,
        "is_director": is_director,
        "is_officer": is_officer,
        "is_ten_percent_owner": is_ten_pct,
        "transactions": transactions,
    }

def insider_activity(ticker):
    day = int(time.time() // 86400)
    cik = lookup_cik(ticker, day)
    if cik is None:
        return []
    data = sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", day)
    recent = data.get("filings", {}).get("recent", {})
    cutoff = time.time() - 365 * 86400
    out = []
    parsed_count = 0
    fetched_count = 0
    skipped_count = 0
    deadline = time.time() + 10.0
    for i, form in enumerate(recent.get("form", [])):
        if form not in ("3", "4", "5", "4/A"):
            continue
        filed = recent.get("filingDate", [])[i]
        if time.mktime(time.strptime(filed, "%Y-%m-%d")) < cutoff:
            continue
        accession = recent.get("accessionNumber", [])[i]
        primary_document = recent.get("primaryDocument", [])[i]
        item = {
            "form": form,
            "filed": filed,
            "accession": accession,
            "reporting_owner": None,
            "primary_document": primary_document,
            "url": edgar_doc_url(cik, accession, primary_document),
            "transactions": [],
        }
        if form in ("4", "4/A") and parsed_count < 15 and fetched_count < 35 and time.time() < deadline:
            fetched_count += 1
            try:
                parsed = parse_form4_xml(cik, accession, primary_document, day)
                if parsed and parsed.get("skip_non_issuer"):
                    skipped_count += 1
                    continue
                if parsed:
                    item["reporting_owner"] = parsed["owner_name"] or None
                    item.update(parsed)
                    parsed_count += 1
            except Exception:
                pass
        elif skipped_count > 0:
            break
        out.append(item)
        if len(out) >= 100:
            break
    return out

def governance_profile(ticker, insiders):
    day = int(time.time() // 86400)
    cik = lookup_cik(ticker, day)
    if cik is None:
        return {}
    data = sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", day)
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    dates = recent.get("filingDate", [])
    accessions = recent.get("accessionNumber", [])
    docs = recent.get("primaryDocument", [])
    descs = recent.get("primaryDocDescription", [])
    items_col = recent.get("items", [])
    cutoff = time.time() - 365 * 86400

    has_10k = any(f in ("10-K", "10-K/A") for f in forms)
    has_foreign_annual = any(f in ("20-F", "20-F/A", "40-F", "40-F/A") for f in forms)
    is_foreign_issuer = has_foreign_annual and not has_10k

    proxy_filing = None
    fallback_proxy = None
    annual_filing = None
    quarterly_filing = None
    ipo_filing = None
    gov_8ks = []
    fallback_8ks = []
    recent_6ks = []
    recent_6k_count = 0
    for i, form in enumerate(forms):
        filed = dates[i] if i < len(dates) else ""
        accession = accessions[i] if i < len(accessions) else ""
        doc = docs[i] if i < len(docs) else ""
        desc = descs[i] if i < len(descs) else ""
        url = edgar_doc_url(cik, accession, doc)
        if not proxy_filing and form == "DEF 14A":
            proxy_filing = {
                "form": form,
                "filed": filed,
                "accession": accession,
                "url": url,
                "title": "Annual Proxy Statement",
                "description": "Official biographies for the CEO and all board members, director independence, executive pay, and voting structure.",
            }
        elif not fallback_proxy and form in ("PRE 14A", "DEF 14C"):
            fallback_proxy = {
                "form": form,
                "filed": filed,
                "accession": accession,
                "url": url,
                "title": "Proxy / Information Statement",
                "description": "Board of directors, executive officers, and corporate governance disclosures.",
            }
        elif not annual_filing and form in ANNUAL_FORMS:
            if form.startswith("20-F"):
                a_title = "Annual Report (Form 20-F · Foreign Issuer)"
                a_desc = "Item 6 (Directors, Senior Management & Employees — full CEO/board bios, pay & ownership) and Item 16G (Corporate Governance)."
            elif form.startswith("40-F"):
                a_title = "Annual Report (Form 40-F · Canadian Issuer)"
                a_desc = "Annual Information Form, executive & board biographies, governance disclosures, and audited financial statements."
            else:
                a_title = "Annual Report"
                a_desc = "Item 10 (Directors, Executive Officers & Corporate Governance) and Item 12 (Management Ownership)."
            annual_filing = {
                "form": form,
                "filed": filed,
                "accession": accession,
                "url": url,
                "title": a_title,
                "description": a_desc,
            }
        elif not quarterly_filing and form in ("10-Q", "10-Q/A"):
            quarterly_filing = {
                "form": form,
                "filed": filed,
                "accession": accession,
                "url": url,
                "title": "Quarterly Report (Form 10-Q)",
                "description": "Latest quarterly financial statements, management discussion, and recent governance updates.",
            }
        elif not ipo_filing and form in ("424B4", "S-1", "S-1/A", "F-1", "F-1/A"):
            ipo_filing = {
                "form": form,
                "filed": filed,
                "accession": accession,
                "url": url,
                "title": "IPO Prospectus / Registration (" + form + ")",
                "description": "Full executive & board biographies, ownership structure, risk factors, and pre-IPO financial history.",
            }
        elif form in ("8-K", "8-K/A") and filed:
            try:
                is_recent = time.mktime(time.strptime(filed, "%Y-%m-%d")) >= cutoff
            except ValueError:
                is_recent = False
            if not is_recent:
                continue
            raw_items = items_col[i] if i < len(items_col) else []
            item_list = raw_items if isinstance(raw_items, list) else [x.strip() for x in str(raw_items).split(",") if x.strip()]
            matched = [f"Item {code} ({GOVERNANCE_8K_ITEMS[code]})" for code in item_list if code in GOVERNANCE_8K_ITEMS]
            entry = {
                "form": form,
                "filed": filed,
                "accession": accession,
                "url": url,
                "items": item_list,
                "title": " · ".join(matched) if matched else "Current Report",
                "description": "Material governance, leadership, or shareholder vote update." if matched else "Recent material company event.",
            }
            if matched and len(gov_8ks) < 5:
                gov_8ks.append(entry)
            elif len(fallback_8ks) < 3:
                fallback_8ks.append(entry)
        elif form in ("6-K", "6-K/A") and filed:
            try:
                is_recent = time.mktime(time.strptime(filed, "%Y-%m-%d")) >= cutoff
            except ValueError:
                is_recent = False
            if not is_recent:
                continue
            recent_6k_count += 1
            if len(recent_6ks) < 5:
                recent_6ks.append({
                    "form": form,
                    "filed": filed,
                    "accession": accession,
                    "url": url,
                    "title": desc if desc and desc.upper() != form else "Foreign Issuer Current Report",
                    "description": "Material foreign-issuer disclosure (share buybacks, AGM/proxy notices, dividends, or leadership updates).",
                })

    proxy_filing = proxy_filing or fallback_proxy
    if is_foreign_issuer:
        filings = [f for f in (annual_filing, proxy_filing, ipo_filing) if f] + recent_6ks
    else:
        core_filings = [f for f in (proxy_filing, annual_filing) if f]
        if not annual_filing:
            core_filings.extend(f for f in (quarterly_filing, ipo_filing) if f)
        filings = core_filings + (gov_8ks if gov_8ks else fallback_8ks[:2])

    people_map = {}
    for filing in insiders or []:
        name = filing.get("owner_name") or filing.get("reporting_owner")
        if not name:
            continue
        key = filing.get("owner_cik") or name.lower()
        person = people_map.setdefault(key, {
            "name": name,
            "raw_name": filing.get("raw_name") or name,
            "owner_cik": filing.get("owner_cik") or "",
            "role": filing.get("role") or "Insider",
            "is_director": bool(filing.get("is_director")),
            "is_officer": bool(filing.get("is_officer")),
            "is_ten_percent_owner": bool(filing.get("is_ten_percent_owner")),
            "buys_count": 0,
            "buys_value": 0.0,
            "sales_count": 0,
            "sales_value": 0.0,
            "latest_date": filing.get("filed") or "",
        })
        if filing.get("role") and person["role"] in ("Insider", "Officer", "Director") and filing["role"] != person["role"]:
            person["role"] = filing["role"]
        person["is_director"] = person["is_director"] or bool(filing.get("is_director"))
        person["is_officer"] = person["is_officer"] or bool(filing.get("is_officer"))
        person["is_ten_percent_owner"] = person["is_ten_percent_owner"] or bool(filing.get("is_ten_percent_owner"))
        if (filing.get("filed") or "") > person["latest_date"]:
            person["latest_date"] = filing.get("filed") or ""
        for tx in filing.get("transactions") or []:
            if tx.get("code") == "P":
                person["buys_count"] += 1
                person["buys_value"] = round(person["buys_value"] + (tx.get("value") or 0.0), 2)
            elif tx.get("code") == "S":
                person["sales_count"] += 1
                person["sales_value"] = round(person["sales_value"] + (tx.get("value") or 0.0), 2)

    def person_rank(p):
        role_low = (p.get("role") or "").lower()
        if "chief executive" in role_low or re.search(r"\bceo\b", role_low):
            return (0, p["name"])
        if "chair" in role_low or "president" in role_low or "chief financial" in role_low or re.search(r"\bcfo\b", role_low):
            return (1, p["name"])
        if p.get("is_officer"):
            return (2, p["name"])
        if p.get("is_director"):
            return (3, p["name"])
        return (4, p["name"])

    people = sorted(people_map.values(), key=person_rank)
    return {
        "cik": f"{int(cik):010d}",
        "cik_num": int(cik),
        "company_name": data.get("name") or ticker,
        "website": data.get("website") or data.get("investorWebsite") or "",
        "state_of_incorporation": data.get("stateOfIncorporation") or "",
        "sic_description": data.get("sicDescription") or "",
        "is_foreign_issuer": is_foreign_issuer,
        "proxy": proxy_filing,
        "annual_report": annual_filing or quarterly_filing or ipo_filing,
        "governance_8k_count": len(gov_8ks),
        "recent_6k_count": recent_6k_count,
        "filings": filings,
        "people": people,
    }

def _currency_units(units_dict):
    if not isinstance(units_dict, dict):
        return []
    keys = [k for k in units_dict if k not in ("shares", "pure") and "/" not in k]
    if "USD" in keys:
        keys.remove("USD")
        keys.insert(0, "USD")
    return keys

def buyback_activity(ticker):
    facts = statements(ticker)
    for tag in (
        "PaymentsForRepurchaseOfCommonStock",
        "StockRepurchasedAndRetiredDuringPeriodValue",
        "PaymentsToAcquireOrRedeemEntitysShares",
        "PurchaseOfTreasuryShares",
    ):
        units_map = facts.get(tag, {}).get("units", {})
        for unit in _currency_units(units_map):
            annual = [x for x in units_map.get(unit, []) if x.get("form") in ANNUAL_FORMS and x.get("val") is not None]
            if annual:
                latest = sorted(annual, key=lambda x: x.get("end", ""))[-1]
                return {"reported": True, "tag": tag, "end": latest.get("end"), "value": abs(latest.get("val")), "currency": unit}
    return {"reported": False}

def sec_summary(ticker):
    day = int(time.time() // 86400)
    cik = lookup_cik(ticker, day)
    if cik is None:
        return {}
    facts = sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", day)
    all_facts = facts.get("facts", {})
    dei = all_facts.get("dei", {})
    merged = {}
    merged.update(all_facts.get("ifrs-full", {}))
    merged.update(all_facts.get("us-gaap", {}))
    shares = []
    for share_tag in (
        "EntityCommonStockSharesOutstanding",
        "CommonStockSharesOutstanding",
        "WeightedAverageNumberOfSharesOutstandingBasic",
        "NumberOfSharesIssued",
        "NumberOfSharesOutstanding",
        "WeightedAverageShares",
    ):
        shares.extend(dei.get(share_tag, {}).get("units", {}).get("shares", []))
        shares.extend(merged.get(share_tag, {}).get("units", {}).get("shares", []))
    shares = sorted(shares, key=lambda x: (x.get("end", ""), x.get("filed", "")))[-1].get("val") if shares else None
    div_tags = (
        "PaymentsOfDividends",
        "PaymentsOfDividendsCommonStock",
        "DividendsCommonStockCash",
        "Dividends",
        "DividendsPaid",
        "DividendsPaidClassifiedAsFinancingActivities",
        "DividendsPaidToEquityHoldersOfParentClassifiedAsFinancingActivities",
    )
    div = None
    div_currency = None
    for tag in div_tags:
        units_map = merged.get(tag, {}).get("units", {})
        for unit in _currency_units(units_map):
            items = [x for x in units_map.get(unit, []) if x.get("form") in ANNUAL_FORMS and x.get("val") is not None]
            if items:
                div = abs(sorted(items, key=lambda x: x.get("end", ""))[-1].get("val"))
                div_currency = unit
                break
        if div is not None:
            break
    return {"shares_outstanding": shares, "dividends_paid": div, "currency": div_currency}

@lru_cache(maxsize=256)
def market_quote(ticker, quarter_hour):
    symbol = ticker.replace("-", ".")
    candidates = [f"{venue}:{symbol}" for venue in ("NYSE", "NASDAQ", "AMEX", "OTC")]
    if symbol != ticker:
        candidates.extend(f"{venue}:{ticker}" for venue in ("NYSE", "NASDAQ", "AMEX", "OTC"))
    columns = [
        "close",
        "market_cap_basic",
        "price_earnings_ttm",
        "price_book_fq",
        "dividends_yield",
        "free_cash_flow_ttm",
        "total_cash_dividends_paid_ttm",
        "sector",
        "industry",
        "currency",
    ]
    payload = {"symbols": {"tickers": candidates}, "columns": columns}
    request = Request(
        "https://scanner.tradingview.com/america/scan",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "GPT-Screener/1.0"},
    )
    with urlopen(request, timeout=10) as response:
        result = json.load(response)
    for row in result.get("data", []):
        values = row.get("d", [])
        if values and values[0] is not None:
            symbol_full = row.get("s", "")
            exchange = symbol_full.split(":")[0] if ":" in symbol_full else ""
            return {
                "exchange": exchange,
                "price": values[0],
                "market_cap": values[1],
                "pe_ttm": values[2],
                "pb": values[3],
                "dividend_yield": values[4],
                "free_cash_flow_ttm": values[5],
                "dividends_paid_ttm": values[6],
                "sector": values[7],
                "industry": values[8],
                "currency": values[9] or "USD",
            }
    return {}

def market_snapshot(ticker):
    quote = market_quote(ticker, int(time.time() // 900))
    return {"price_to_book": quote.get("pb"), "payout_ratio": None}

def statements(ticker):
    day = int(time.time() // 86400)
    cik = lookup_cik(ticker, day)
    if cik is None:
        raise LookupError
    facts = sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", day)
    all_facts = facts.get("facts", {})
    merged = {}
    merged.update(all_facts.get("ifrs-full", {}))
    merged.update(all_facts.get("us-gaap", {}))
    dei_shares = all_facts.get("dei", {}).get("EntityCommonStockSharesOutstanding")
    if dei_shares and "EntityCommonStockSharesOutstanding" not in merged:
        merged["EntityCommonStockSharesOutstanding"] = dei_shares
    return merged

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = urlsplit(self.path)
        if route.path != "/api/financials":
            return self.send_error(404)
        ticker = parse_qs(route.query).get("ticker", [""])[0]
        if self.headers.get("Origin") != ORIGIN or not re.fullmatch(r"[A-Z0-9.-]{1,16}", ticker):
            return self.send_error(403)
        try:
            quote_data = market_quote(ticker, int(time.time() // 900))
        except Exception:
            quote_data = {}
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
            try:
                governance_data = governance_profile(ticker, insider_data)
            except Exception:
                governance_data = {}
            status, data = 200, {
                "statements": statement_data,
                "summary": summary_data,
                "insiders": insider_data,
                "buybacks": buyback_data,
                "governance": governance_data,
                "quote": quote_data,
                "sec_available": True,
            }
        except LookupError:
            if quote_data:
                status, data = 200, {
                    "statements": {},
                    "summary": {},
                    "insiders": [],
                    "buybacks": {"reported": False},
                    "governance": {"company_name": quote_data.get("name") or ticker},
                    "quote": quote_data,
                    "sec_available": False,
                }
            else:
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
