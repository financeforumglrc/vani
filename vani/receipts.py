"""Receipts → Excel (0.45.0): local Windows OCR (vision.ocr_image) + simple vendor/date/amount parsing, appended to
%LOCALAPPDATA%\\Vani\\receipts.xlsx. No network/AI key needed; OCR function is injectable for tests."""
from __future__ import annotations

import re
import time
from pathlib import Path

from .vault import data_dir

HEADERS = ["Date", "Vendor", "Amount", "Currency", "Source file", "Added"]
_CUR = (("₹", "INR"), ("rs.", "INR"), ("rs ", "INR"), ("inr", "INR"), ("$", "USD"), ("usd", "USD"), ("€", "EUR"), ("eur", "EUR"))


def _dir() -> Path:
    d = data_dir() / "receipts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _xlsx_path() -> Path:
    return data_dir() / "receipts.xlsx"


def parse_receipt_text(text: str) -> dict:
    raw = str(text or "")
    lines = [" ".join(l.split()) for l in raw.splitlines() if l.strip()]
    low = raw.lower()
    currency = next((cur for tok, cur in _CUR if tok in low), "INR")
    # amount: prefer lines containing total / net payable / grand total / amount due, else largest decimal number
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
                # ignore likely dates / phone-like numbers
                if "." in ln and v < 1000000:
                    cand.append(v)
    if not cand:
        for ln in lines:
            cand.extend(v for v in nums(ln) if v >= 10)
    amount = round(max(cand), 2) if cand else 0.0
    # date
    m = re.search(r"\b(20\d{2}|19\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", raw)
    if m:
        date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    else:
        m = re.search(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2}|19\d{2})\b", raw)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            d, mo = (a, b) if a > 12 else ((b, a) if b > 12 else (a, b))  # dd/mm if first > 12; else assume dd/mm
            date = f"{m.group(3)}-{mo:02d}-{d:02d}"
        else:
            months = {k: i for i, k in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
            m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\s+(20\d{2})\b", raw)
            if m and m.group(2)[:3].lower() in months:
                date = f"{m.group(3)}-{months[m.group(2)[:3].lower()]:02d}-{int(m.group(1)):02d}"
            else:
                date = time.strftime("%Y-%m-%d")
    # vendor: first meaningful line without amount keywords/digits; strip common labels
    vendor = ""
    for ln in lines[:8]:
        if re.search(r"\b(?:tax\s+invoice|invoice|receipt|cash\s+memo|bill|gstin|date|total|amount|qty|item|thanks|thank\s+you)\b", ln, re.I):
            continue
        cleaned = re.sub(r"[^A-Za-z0-9&.\- ]+", " ", ln)
        cleaned = re.sub(r"\b(?:pvt|private|ltd|limited|llp|inc|store|shop|retail)\b\.?", lambda m: m.group(0), cleaned, flags=re.I)
        cleaned = " ".join(cleaned.split())
        if len(cleaned) >= 2 and re.search(r"[A-Za-z]{2,}", cleaned):
            vendor = cleaned[:80]
            break
    if not vendor:
        vendor = "Unknown vendor"
    return {"vendor": vendor, "date": date, "amount": amount, "currency": currency, "text_chars": len(raw)}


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
        ws = wb["Receipts"] if "Receipts" in wb.sheetnames else wb.active
        if ws.title != "Receipts":
            ws.title = "Receipts"
        if ws.max_row == 1 and ws["A1"].value is None:
            ws.append(HEADERS)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Receipts"
        ws.append(HEADERS)
    row = [parsed["date"], parsed["vendor"], parsed["amount"], parsed["currency"], p.name, time.strftime("%Y-%m-%d %H:%M:%S")]
    ws.append(row)
    # simple bold header + width hints
    try:
        from openpyxl.styles import Font
        for c in range(1, len(HEADERS) + 1):
            ws.cell(row=1, column=c).font = Font(bold=True)
        for col, w in (("A", 12), ("B", 28), ("C", 12), ("D", 9), ("E", 28), ("F", 20)):
            ws.column_dimensions[col].width = w
    except Exception:
        pass
    wb.save(xp)
    return {"ok": True, "row": {"date": row[0], "vendor": row[1], "amount": row[2], "currency": row[3]},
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
                out.append({head[i] if i < len(head) and head[i] else f"col{i}": r[i] for i in range(len(r))})
        return out
    except Exception:
        return []


def run(action: str, arg=None, extra=None) -> str:
    try:
        if action == "add":
            res = add_receipt(str(arg))
            if not res.get("ok"):
                return f"Receipt add nahi hua: {res.get('error')}"
            r = res["row"]
            return (f"Receipt saved → {res['path']} ({res['rows']} rows): {r['date']} · {r['vendor']} · "
                    f"{r['currency']} {r['amount']:.2f}")
        if action == "list":
            rows = list_receipts()
            if not rows:
                return "Abhi koi receipt save nahi hai — bolo: 'add receipt <image path>'."
            lines = [f"Receipts ({len(rows)}):"]
            for i, r in enumerate(rows[-10:], 1):
                lines.append(f"{i}. {r.get('Date', '')} · {r.get('Vendor', '')} · {r.get('Currency', '')} {r.get('Amount', '')}")
            return "\n".join(lines)
    except Exception as e:
        return f"Receipts {action} failed: {type(e).__name__}: {str(e)[:160]}"
    return "Unknown receipts action (add | list)."
