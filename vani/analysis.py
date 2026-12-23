"""Spreadsheet analysis — local CSV/TSV/XLSX insights + PNG chart (0.22.0).

Reads a CSV/TSV or the first sheet of an XLSX with the standard library + openpyxl (no pandas, no AI, no upload),
computes column statistics (missing counts, numeric count/sum/mean/min/max), writes a Markdown report and draws a
bar chart of the first numeric column with PIL. Everything stays under ``%LOCALAPPDATA%\\Vani\\analysis``.
"""
from __future__ import annotations

import csv
import re
import time
from pathlib import Path

from .vault import data_dir

OUT_DIR = data_dir() / "analysis"


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("₹", "").replace("$", "").replace("€", "").replace("%", "")
    if not s:
        return None
    try:
        x = float(s)
        return x if x == x and x not in (float("inf"), float("-inf")) else None
    except ValueError:
        return None


def _clean_headers(raw: list, ncols: int) -> list[str]:
    out, seen = [], {}
    for i in range(ncols):
        h = " ".join(str(raw[i] if i < len(raw) and raw[i] is not None else "").split())[:80] or f"col{i + 1}"
        base = h
        if h in seen:
            seen[base] += 1
            h = f"{base} ({seen[base]})"
        else:
            seen[base] = 1
        out.append(h)
    return out


def read_table(path: str | Path) -> tuple[list[str], list[list]]:
    """Return (headers, rows) from CSV/TSV/TXT or the first sheet of an XLSX."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
        try:
            ws = wb.active
            raw = [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            try:
                wb.close()
            except Exception:
                pass
    else:
        text = p.read_text(encoding="utf-8-sig", errors="replace")
        delim = "\t" if ext == ".tsv" or (text.count("\t") > text.count(",") and ext in (".tsv", ".txt")) else ","
        raw = [row for row in csv.reader(text.splitlines(), delimiter=delim) if any(str(c).strip() for c in row)]
    if not raw:
        raise ValueError("The sheet/file is empty.")
    width = max(len(r) for r in raw)
    headers = _clean_headers(raw[0], width)
    rows = []
    for r in raw[1:]:
        vals = list(r) + [None] * (width - len(r))
        rows.append(vals[:width])
    return headers, rows


def analyze_table(headers: list[str], rows: list[list]) -> dict:
    """Pure: missing counts + numeric stats per column."""
    n = len(rows)
    missing: dict[str, int] = {}
    numeric: dict[str, dict] = {}
    for i, h in enumerate(headers):
        vals = [r[i] if i < len(r) else None for r in rows]
        nonempty = [v for v in vals if v is not None and str(v).strip() != ""]
        missing[h] = n - len(nonempty)
        nums = [x for x in (_num(v) for v in nonempty) if x is not None]
        if len(nums) >= max(1, int(len(nonempty) * 0.6)):
            numeric[h] = {"count": len(nums), "sum": round(sum(nums), 2), "mean": round(sum(nums) / len(nums), 2),
                          "min": round(min(nums), 2), "max": round(max(nums), 2), "_values": nums[:400]}
    return {"rows": n, "columns": len(headers), "missing": missing, "numeric": numeric}


def _summary_text(analysis: dict) -> str:
    nums = analysis.get("numeric") or {}
    parts = [f"{k}: sum {v['sum']:g}, mean {v['mean']:g}, range {v['min']:g}..{v['max']:g}"
             for k, v in list(nums.items())[:8]]
    miss = [f"{k} ({v})" for k, v in (analysis.get("missing") or {}).items() if v]
    out = f"Analyzed {analysis.get('rows', 0)} row(s) × {analysis.get('columns', 0)} column(s)."
    out += (" Numeric — " + "; ".join(parts) + ".") if parts else " No numeric columns found."
    out += (" Missing — " + ", ".join(miss[:8]) + ".") if miss else " No missing values."
    return out


def _chart(numeric: dict, path: Path) -> Path | None:
    if not numeric:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
        col, stats = next(iter(numeric.items()))
        vals = stats.get("_values") or []
        if not vals:
            return None
        W, H, padL, padB, padT = 900, 500, 70, 60, 56
        img = Image.new("RGB", (W, H), (11, 16, 30))
        dr = ImageDraw.Draw(img)
        try:
            f_title = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 22)
            f_lab = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 14)
        except Exception:
            f_title = f_lab = ImageFont.load_default()
        color = (232, 197, 107)
        dr.text((padL, 18), f"{col} — {len(vals)} value(s) · mean {stats['mean']:g}", font=f_title, fill=(235, 240, 250))
        vals = vals[:24]
        lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
        span = (hi - lo) or 1.0
        plotH, plotW = H - padT - padB, W - padL - 30
        zero_y = padT + plotH * (hi / span)
        dr.line((padL, padT, padL, H - padB), fill=(70, 85, 115), width=2)
        dr.line((padL, zero_y, W - 20, zero_y), fill=(70, 85, 115), width=1)
        slot = plotW / max(1, len(vals))
        bw = max(8, min(46, slot * 0.62))
        for i, v in enumerate(vals):
            y = padT + plotH * ((hi - v) / span)
            x0 = padL + i * slot + (slot - bw) / 2
            top, bottom = min(y, zero_y), max(y, zero_y)
            dr.rounded_rectangle((x0, top, x0 + bw, max(top + 1, bottom)), radius=3, fill=color)
            if len(vals) <= 14:
                dr.text((x0, min(top, bottom) - 18), f"{v:g}"[:9], font=f_lab, fill=(180, 195, 220))
        dr.text((padL, H - padB + 26), "rows (first 24) · made locally by Deep", font=f_lab, fill=(150, 165, 190))
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, "PNG")
        return path
    except Exception as e:
        print(f"[analysis] chart: {type(e).__name__}: {str(e)[:100]}")
        return None


def _report_md(source: Path, headers: list[str], rows: list[list], analysis: dict, chart_name: str) -> str:
    lines = [f"# Spreadsheet analysis — {source.name}", "",
             f"_Generated {time.strftime('%Y-%m-%d %H:%M')} · local only, no upload_", "",
             _summary_text(analysis), "", "## Numeric columns", ""]
    if analysis["numeric"]:
        lines += ["| Column | Count | Sum | Mean | Min | Max |", "|---|---:|---:|---:|---:|---:|"]
        for k, v in analysis["numeric"].items():
            lines.append(f"| {k} | {v['count']} | {v['sum']:g} | {v['mean']:g} | {v['min']:g} | {v['max']:g} |")
    else:
        lines.append("No numeric columns found.")
    lines += ["", "## Missing values", "", "| Column | Missing |", "|---|---:|"]
    for k, v in analysis["missing"].items():
        if v:
            lines.append(f"| {k} | {v} |")
    if not any(analysis["missing"].values()):
        lines.append("| (none) | 0 |")
    lines += ["", "## Preview (first 5 rows)", "", "| " + " | ".join(headers[:8]) + " |",
              "|" + "|".join(["---"] * min(8, len(headers))) + "|"]
    for r in rows[:5]:
        cells = [str(c if c is not None else "")[:28].replace("|", "/") for c in r[:8]]
        lines.append("| " + " | ".join(cells) + " |")
    if chart_name:
        lines += ["", f"![{headers[0]} chart]({chart_name})"]
    lines += ["", "## Caveats", "- Local arithmetic only; verify figures before filing or sharing.", ""]
    return "\n".join(lines)


def analyze(path: str, out_dir=None, now: float | None = None) -> dict:
    """Analyze a CSV/TSV/XLSX file: returns stats + saved Markdown report + PNG chart."""
    src = Path(str(path or "").strip().strip('"'))
    if not src.is_file():
        return {"ok": False, "error": f"Spreadsheet not found: {path}"}
    if src.suffix.lower() not in (".csv", ".tsv", ".txt", ".xlsx", ".xlsm"):
        return {"ok": False, "error": "Supported files: .csv, .tsv, .txt or .xlsx."}
    try:
        headers, rows = read_table(src)
    except Exception as e:
        return {"ok": False, "error": f"Could not read {src.name}: {type(e).__name__}: {str(e)[:140]}"}
    analysis = analyze_table(headers, rows)
    d = Path(out_dir) if out_dir else OUT_DIR
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))
    base = f"{re.sub(r'[^a-z0-9]+', '-', src.stem.lower()).strip('-') or 'sheet'}-{stamp}"
    chart_path = _chart(analysis["numeric"], d / f"{base}-chart.png")
    md = _report_md(src, headers, rows, analysis, chart_path.name if chart_path else "")
    rep = d / f"{base}.md"
    rep.write_text(md, encoding="utf-8")
    text = _summary_text(analysis) + f" Report: {rep}" + (f" · Chart: {chart_path}" if chart_path else "")
    numeric_public = {k: {kk: vv for kk, vv in v.items() if kk != "_values"} for k, v in analysis["numeric"].items()}
    return {"ok": True, "source": str(src), "headers": headers, "rows": analysis["rows"],
            "columns": analysis["columns"], "numeric": numeric_public, "missing": analysis["missing"],
            "text": text, "report_path": str(rep), "chart_path": str(chart_path) if chart_path else "",
            "markdown": md}


def reset_for_tests() -> None:
    try:
        if OUT_DIR.exists():
            for f in OUT_DIR.iterdir():
                if f.is_file():
                    f.unlink()
    except OSError:
        pass
