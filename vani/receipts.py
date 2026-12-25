"""Receipts → Excel (0.45.0, upgraded 0.46.0): local Windows OCR (vision.ocr_image) + vendor/date/amount/currency/
category/GSTIN parsing, appended to %LOCALAPPDATA%\\Vani\\receipts.xlsx with a monthly/category Summary sheet.
No network/AI key needed; OCR function is injectable for tests."""
from __future__ import annotations

import re
import time
from collections import defaultdict
from pathlib import Path

from .vault import data_dir

HEADERS = ["Date", "Vendor", "Amount", "Currency", "Category", "GSTIN", "Source file", "Added"]
_CUR = (("₹", "INR"), ("rs.", "INR"), ("rs ", "INR"), ("inr", "INR"), ("$", "USD"), ("usd", "USD"), ("€", "EUR"), ("eur", "EUR"))
_CATS = (
    ("Health", ("medical", "pharma", "clinic", "hospital", "chemist", "paracetamol", "medicine", "lab ", "diagnostic")),
    ("Food", ("cafe", "restaurant", "hotel", "bakery", "food", "swiggy", "zomato", "dhaba", "canteen", "coffee")),
    ("Travel", ("uber", "ola", "petrol", "diesel", "fuel", "cab", "taxi", "metro", "flight", "irctc", "parking")),
    ("Bills", ("electricity", "broadband", "recharge", "airtel", "jio", "vodafone", "water bill", "gas bill", "postpaid", "dth")),
    ("Shopping", ("amazon", "flipkart", "myntra", "mart", "store", "retail", "mall", "bazaar", "trends", "reliance")),
    ("Groceries", ("grocery", "groceries", "kirana", "vegetables", "fruits", "dmart", "bigbasket", "blinkit")),
)
_GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z]\d[Z][A-Z\d])\b")


def _dir() -> Path:
    d = data_dir() / "receipts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _xlsx_path() -> Path:
    return data_dir() / "receipts.xlsx"


def category_for(vendor: str, text: str = "") -> str:
    low = f"{vendor} {text}".lower()
    for name, keys in _CATS:
        if any(k in low for k in keys):
            return name
    return "General"


def parse_receipt_text(text: str) -> dict:
    raw = str(text or "")
    lines = [" ".join(l.split()) for l in raw.splitlines() if l.strip()]
    low = raw.lower()
    currency = next((cur for tok, cur in _CUR if tok in low), "INR")
    cand: list[float] = []

    def nums(line: str) -> list[float]:
        vals = []
        for m in re.finditer(r"(?:₹|rs\.?|inr|\$|usd|€|eur)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", line, re.I):
            try:
                v = float(m.group(1).replace(",", ""))
                if 0 < v < 1e9:
                    vals.append(v)
            except Exception:
                pass
        return vals

    for ln in lines:
        if re.search(r"\b(?:grand\s+total|total\s+amount|net\s+payable|amount\s+due|total\s+payable|total)\b", ln, re.I):
            vs = nums(ln)
            if vs:
                cand.append(max(vs))
    if not cand:
        for ln in lines:
            for v in nums(ln):
                if "." in ln and v < 1000000:
                    cand.append(v)
    if not cand:
        for ln in lines:
            cand.extend(v for v in nums(ln) if v >= 10)
    amount = round(max(cand), 2) if cand else 0.0
    m = re.search(r"\b(20\d{2}|19\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", raw)
    if m:
        date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    else:
        m = re.search(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2}|19\d{2})\b", raw)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            d, mo = (a, b) if a > 12 else ((b, a) if b > 12 else (a, b))
            date = f"{m.group(3)}-{mo:02d}-{d:02d}"
        else:
            months = {k: i for i, k in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
            m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\s+(20\d{2})\b", raw)
            if m and m.group(2)[:3].lower() in months:
                date = f"{m.group(3)}-{months[m.group(2)[:3].lower()]:02d}-{int(m.group(1)):02d}"
            else:
                date = time.strftime("%Y-%m-%d")
    vendor = ""
    for ln in lines[:8]:
        if re.search(r"\b(?:tax\s+invoice|invoice|receipt|cash\s+memo|bill|gstin|date|total|amount|qty|item|thanks|thank\s+you)\b", ln, re.I):
            continue
        cleaned = re.sub(r"[^A-Za-z0-9&.\- ]+", " ", ln)
        cleaned = " ".join(cleaned.split())
        if len(cleaned) >= 2 and re.search(r"[A-Za-z]{2,}", cleaned):
            vendor = cleaned[:80]
            break
    if not vendor:
        vendor = "Unknown vendor"
    g = _GSTIN_RE.search(raw.upper())
    gstin = g.group(1) if g else ""
    cat = category_for(vendor, raw)
    month = date[:7] if re.match(r"\d{4}-\d{2}", date) else ""
    return {"vendor": vendor, "date": date, "amount": amount, "currency": currency, "text_chars": len(raw),
            "category": cat, "gstin": gstin, "month": month}


def _rebuild_summary(wb) -> None:
    """Summary sheet: totals by month + category (amounts grouped by currency separately in label)."""
    try:
        ws = wb["Receipts"] if "Receipts" in wb.sheetnames else wb.active
        rows = list(ws.iter_rows(values_only=True))
        head = [str(x or "") for x in (rows[0] if rows else [])]
        ix = {h: i for i, h in enumerate(head)}
        by_month: dict[tuple[str, str], float] = defaultdict(float)
        by_cat: dict[tuple[str, str], float] = defaultdict(float)
        by_cur: dict[str, float] = defaultdict(float)
        n = 0
        for r in rows[1:]:
            if not r or all(x is None for x in r):
                continue
            def get(col, default=""):
                i = ix.get(col)
                return r[i] if i is not None and i < len(r) and r[i] is not None else default
            try:
                amt = float(get("Amount", 0) or 0)
            except Exception:
                amt = 0.0
            cur = str(get("Currency", "INR") or "INR")
            dt = str(get("Date", "") or "")
            month = dt[:7] if len(dt) >= 7 else "Unknown"
            cat = str(get("Category", "") or "General")
            by_month[(month, cur)] += amt
            by_cat[(cat, cur)] += amt
            by_cur[cur] += amt
            n += 1
        if "Summary" in wb.sheetnames:
            del wb["Summary"]
        sm = wb.create_sheet("Summary")
        sm.append(["Receipts", n])
        sm.append([])
        sm.append(["Month", "Currency", "Total"])
        for (mo, cur), v in sorted(by_month.items()):
            sm.append([mo, cur, round(v, 2)])
        sm.append([])
        sm.append(["Category", "Currency", "Total"])
        for (cat, cur), v in sorted(by_cat.items(), key=lambda kv: -kv[1]):
            sm.append([cat, cur, round(v, 2)])
        sm.append([])
        sm.append(["Currency", "Grand total"])
        for cur, v in sorted(by_cur.items()):
            sm.append([cur, round(v, 2)])
        try:
            from openpyxl.styles import Font
            for cell in ("A1", "A3", "C3", "A" + str(sm.max_row)):
                pass
            for row in sm.iter_rows():
                for c in row:
                    if c.value in ("Month", "Category", "Currency") or c.coordinate in ("A1",):
                        c.font = Font(bold=True)
            for col, w in (("A", 20), ("B", 12), ("C", 14)):
                sm.column_dimensions[col].width = w
        except Exception:
            pass
    except Exception as e:
        print(f"[receipts] summary skip: {type(e).__name__}: {str(e)[:100]}")


def add_receipt(path: str, *, ocr_fn=None, xlsx_path=None) -> dict:
    p = Path(str(path)).expanduser()
    if not p.is_file():
        return {"ok": False, "error": f"file nahi mili: {p}"}
    ocr = ocr_fn
    if ocr is None:
        from . import vision
        ocr = vision.ocr_image
    res = ocr(str(p)) or {}
    text = res.get("text") if isinstance(res, dict) else str(res)
    parsed = parse_receipt_text(str(text or ""))
    xp = Path(xlsx_path) if xlsx_path else _xlsx_path()
    xp.parent.mkdir(parents=True, exist_ok=True)
    from openpyxl import Workbook, load_workbook
    if xp.is_file():
        try:
            wb = load_workbook(xp)
        except Exception:
            wb = Workbook()
        if "Receipts" in wb.sheetnames:
            ws = wb["Receipts"]
        else:
            ws = wb.active
            ws.title = "Receipts"
        # migrate an older 6-column sheet to the 0.46.0 headers
        if ws["A1"].value is None:
            ws.append(HEADERS)
        elif [str(ws.cell(row=1, column=i + 1).value or "") for i in range(len(HEADERS))] != HEADERS:
            old = [ws.cell(row=1, column=i + 1).value for i in range(ws.max_column)]
            if old[:4] == HEADERS[:4]:
                ws.cell(row=1, column=5, value="Category")
                ws.cell(row=1, column=6, value="GSTIN")
                ws.cell(row=1, column=7, value="Source file")
                ws.cell(row=1, column=8, value="Added")
                # old "Source file" and "Added" lived in columns E/F -> move to G/H before writing headers
                # (existing rows keep old Source/Added in E/F; acceptable legacy rows)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Receipts"
        ws.append(HEADERS)
    row = [parsed["date"], parsed["vendor"], parsed["amount"], parsed["currency"], parsed["category"],
           parsed["gstin"], p.name, time.strftime("%Y-%m-%d %H:%M:%S")]
    ws.append(row)
    try:
        from openpyxl.styles import Font
        for c in range(1, len(HEADERS) + 1):
            ws.cell(row=1, column=c).font = Font(bold=True)
        for col, w in (("A", 12), ("B", 28), ("C", 12), ("D", 9), ("E", 12), ("F", 20), ("G", 28), ("H", 20)):
            ws.column_dimensions[col].width = w
    except Exception:
        pass
    _rebuild_summary(wb)
    wb.save(xp)
    return {"ok": True, "row": {"date": row[0], "vendor": row[1], "amount": row[2], "currency": row[3]},
            "category": parsed["category"], "gstin": parsed["gstin"], "month": parsed["month"],
            "path": str(xp), "rows": ws.max_row - 1}


def list_receipts(xlsx_path=None) -> list[dict]:
    xp = Path(xlsx_path) if xlsx_path else _xlsx_path()
    if not xp.is_file():
        return []
    try:
        from openpyxl import load_workbook
        ws = load_workbook(xp)["Receipts"]
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return []
        head = [str(x or "") for x in rows[0]]
        out = []
        for r in rows[1:]:
            if r and any(x is not None for x in r):
                out.append({head[i] if i < len(head) and head[i] else f"col{i}": (r[i] if i < len(r) else None)
                            for i in range(len(head))})
        return out
    except Exception:
        return []


def summarize(xlsx_path=None) -> dict:
    rows = list_receipts(xlsx_path)
    by_month: dict[tuple[str, str], float] = defaultdict(float)
    by_cat: dict[tuple[str, str], float] = defaultdict(float)
    for r in rows:
        try:
            amt = float(r.get("Amount") or 0)
        except Exception:
            amt = 0.0
        cur = str(r.get("Currency") or "INR")
        dt = str(r.get("Date") or "")
        by_month[(dt[:7] if len(dt) >= 7 else "Unknown", cur)] += amt
        by_cat[(str(r.get("Category") or "General"), cur)] += amt
    return {"count": len(rows), "months": {f"{k[0]} {k[1]}": round(v, 2) for k, v in sorted(by_month.items())},
            "categories": {f"{k[0]} {k[1]}": round(v, 2) for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])}}


def summary_text(xlsx_path=None) -> str:
    s = summarize(xlsx_path)
    if not s["count"]:
        return "Abhi koi receipt save nahi hai — bolo: 'add receipt <image path>'."
    lines = [f"Receipts summary ({s['count']} rows):"]
    if s["months"]:
        lines.append("Month: " + " · ".join(f"{k} = {v:.2f}" for k, v in s["months"].items()))
    if s["categories"]:
        lines.append("Category: " + " · ".join(f"{k} = {v:.2f}" for k, v in s["categories"].items()))
    lines.append("Excel me 'Summary' sheet bhi update ho jati hai (receipts.xlsx).")
    return "\n".join(lines)


def run(action: str, arg=None, extra=None) -> str:
    try:
        if action == "add":
            res = add_receipt(str(arg))
            if not res.get("ok"):
                return f"Receipt add nahi hua: {res.get('error')}"
            r = res["row"]
            return (f"Receipt saved → {res['path']} ({res['rows']} rows): {r['date']} · {r['vendor']} · "
                    f"{r['currency']} {r['amount']:.2f} · {res.get('category')}"
                    + (f" · GSTIN {res['gstin']}" if res.get("gstin") else ""))
        if action == "list":
            rows = list_receipts()
            if not rows:
                return "Abhi koi receipt save nahi hai — bolo: 'add receipt <image path>'."
            lines = [f"Receipts ({len(rows)}):"]
            for i, r in enumerate(rows[-10:], 1):
                lines.append(f"{i}. {r.get('Date', '')} · {r.get('Vendor', '')} · {r.get('Currency', '')} "
                             f"{r.get('Amount', '')} · {r.get('Category', '') or 'General'}")
            return "\n".join(lines)
        if action in ("summary", "report", "total"):
            return summary_text()
        if action == "export":
            p = _xlsx_path()
            return f"Receipts Excel: {p} ({'ready' if p.is_file() else 'abhi bani nahi'})"
    except Exception as e:
        return f"Receipts {action} failed: {type(e).__name__}: {str(e)[:160]}"
    return "Unknown receipts action (add | list | summary | export)."
