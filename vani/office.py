"""Documents & Office for Deep: read and create Word (.docx), Excel (.xlsx), PowerPoint (.pptx) and PDF files.

Everything runs locally (python-docx, openpyxl, python-pptx, reportlab, pypdf); AI drafting uses the normal
provider fallback chain and can be turned off by disabling Settings → Features → Documents & Office. Files
are written to %LOCALAPPDATA%\\Vani\\documents unless a path is given.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import time
import xml.sax.saxutils as sx
from pathlib import Path

from . import features
from .vault import data_dir

DOCS_DIR = data_dir() / "documents"
MAX_CHARS = 16000

KINDS = {"doc": "docx", "word": "docx", "document": "docx", "docx": "docx",
         "excel": "xlsx", "sheet": "xlsx", "spreadsheet": "xlsx", "xlsx": "xlsx",
         "ppt": "pptx", "powerpoint": "pptx", "slides": "pptx", "presentation": "pptx", "pptx": "pptx",
         "pdf": "pdf"}
TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".rst"}


def _norm_kind(kind: str) -> str | None:
    return KINDS.get((kind or "").strip().lower().lstrip("."))


def _safe_title(title: str) -> str:
    t = re.sub(r"[^A-Za-z0-9 _-]+", "", title or "").strip().replace(" ", "-")[:50]
    return t or "document"


def _out_path(title: str, ext: str, out_dir: str | Path | None = None) -> Path:
    d = Path(out_dir) if out_dir else DOCS_DIR
    d.mkdir(parents=True, exist_ok=True)
    base = _safe_title(title)
    p = d / f"{base}.{ext}"
    n = 2
    while p.exists():
        p = d / f"{base}-{n}.{ext}"
        n += 1
    return p


# ---------------- reading ----------------
def _read_docx(path: Path) -> str:
    from docx import Document
    doc = Document(str(path))
    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for t in doc.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def _read_xlsx(path: Path) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    parts = []
    try:
        for ws in wb.worksheets:
            parts.append(f"## Sheet: {ws.title}")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 500:
                    parts.append("… (more rows)")
                    break
                vals = ["" if v is None else str(v) for v in row]
                while vals and vals[-1] == "":
                    vals.pop()
                if any(v.strip() for v in vals):
                    parts.append("\t".join(vals))
    finally:
        wb.close()
    return "\n".join(parts)


def _read_pptx(path: Path) -> str:
    from pptx import Presentation
    prs = Presentation(str(path))
    parts = []
    for i, slide in enumerate(prs.slides, 1):
        texts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                t = "\n".join(p.text for p in shape.text_frame.paragraphs if p.text.strip()).strip()
                if t:
                    texts.append(t)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    texts.append(" | ".join(c.text.strip() for c in row.cells))
        parts.append(f"## Slide {i}\n" + "\n".join(texts))
    return "\n\n".join(parts)


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    parts = []
    short = False
    for i, page in enumerate(reader.pages[:60]):
        try:
            t = (page.extract_text() or "").strip()
        except Exception:
            t = ""
        if len(t) < 20:
            short = True
        parts.append(f"## Page {i + 1}\n{t}")
    text = "\n\n".join(parts).strip()
    if short and features.on("screen_vision"):
        try:
            from . import vision
            ocr = vision.ocr_pdf(path, max_pages=12)
            if any(len(x["text"]) > len((parts[x["page"] - 1].split("\n", 1)[-1] if x["page"] - 1 < len(parts) else "").strip()) for x in ocr):
                parts = [f"## Page {x['page']}{' (OCR)' if x['ocr'] else ''}\n{x['text']}" for x in ocr]
                text = "\n\n".join(parts).strip()
        except Exception as e:
            print(f"[office] pdf OCR: {e}")
    return text


def read_document(path: str | Path) -> dict:
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"file not found: {p}")
    ext = p.suffix.lower()
    if ext == ".docx":
        kind, text = "docx", _read_docx(p)
    elif ext in (".xlsx", ".xlsm"):
        kind, text = "xlsx", _read_xlsx(p)
    elif ext == ".pptx":
        kind, text = "pptx", _read_pptx(p)
    elif ext == ".pdf":
        kind, text = "pdf", _read_pdf(p)
    elif ext in TEXT_EXTS:
        kind, text = ext.lstrip("."), p.read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"unsupported file type '{ext}' (supported: docx, xlsx, pptx, pdf, txt, md, csv)")
    return {"path": str(p), "kind": kind, "text": text.strip(), "chars": len(text.strip())}


def read_texts(paths: list[str | Path]) -> str:
    out = []
    for p in paths:
        try:
            d = read_document(p)
            out.append(f"### {Path(p).name}\n{d['text']}")
        except Exception as e:
            out.append(f"### {Path(p).name}\n(could not read: {e})")
    return "\n\n".join(out)[:MAX_CHARS]


# ---------------- parsing helpers ----------------
def parse_sections(markdown: str) -> tuple[str, list[dict]]:
    """Split simple markdown into (title, [{heading, body, bullets, table}])."""
    lines = (markdown or "").splitlines()
    title, sections, cur = "", [], None
    for raw in lines:
        line = raw.rstrip()
        m = re.match(r"^(#{1,3})\s+(.+?)\s*#*$", line)
        if m:
            level, text = len(m.group(1)), m.group(2).strip()
            if level == 1 and not title and not sections:
                title = text
                continue
            cur = {"heading": text, "body": [], "bullets": [], "table": []}
            sections.append(cur)
            continue
        if cur is None:
            if line.strip():
                cur = {"heading": "", "body": [], "bullets": [], "table": []}
                sections.append(cur)
            else:
                continue
        if not line.strip():
            continue
        if re.match(r"^\s*[-*•]\s+", line):
            cur["bullets"].append(re.sub(r"^\s*[-*•]\s+", "", line).strip())
        elif line.count("|") >= 2 and re.match(r"^\s*\|.*\|\s*$", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            cur["table"].append(cells)
        else:
            cur["body"].append(re.sub(r"\*\*(.+?)\*\*", r"\1", line).strip())
    # clean empties
    sections = [{"heading": s["heading"], "body": "\n".join(s["body"]), "bullets": s["bullets"], "table": s["table"]}
                for s in sections]
    if not title:
        title = next((s["heading"] for s in sections if s["heading"]), "Document")
    return title, sections


def parse_table_text(text: str) -> list[list[str]]:
    """Best-effort conversion of pasted table text (TSV/CSV/markdown/pipe/plain lines) into rows."""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    rows: list[list[str]] = []
    # markdown table
    pipe = [l for l in lines if l.strip().startswith("|") and l.count("|") >= 2]
    if len(pipe) >= 2:
        for l in pipe:
            cells = [c.strip() for c in l.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            rows.append(cells)
        if rows:
            return rows
    sample = lines[:20]
    tabs = sum(1 for l in sample if "\t" in l)
    commas = sum(1 for l in sample if "," in l)
    if tabs and tabs >= len(sample) * 0.5:
        return [[c.strip() for c in l.split("\t")] for l in lines]
    if commas and commas >= len(sample) * 0.5:
        try:
            return [[c.strip() for c in row] for row in csv.reader(io.StringIO("\n".join(lines)))]
        except Exception:
            pass
    if any(re.search(r"\s{2,}", l) for l in sample):
        return [re.split(r"\s{2,}", l.strip()) for l in lines]
    # "Name: value" lines become 2 columns; otherwise one cell per line
    if all(":" in l for l in sample[:8]):
        out = []
        for l in lines:
            k, _, v = l.partition(":")
            out.append([k.strip(" -•*"), v.strip()])
        return out
    return [[l.strip(" -•*")] for l in lines]


def _extract_json(text: str):
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    try:
        return json.loads(t)
    except Exception:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            try:
                return json.loads(t[a:b + 1])
            except Exception:
                pass
        a, b = t.find("["), t.rfind("]")
        if a >= 0 and b > a:
            try:
                return json.loads(t[a:b + 1])
            except Exception:
                pass
    return None


# ---------------- creating ----------------
def create_docx(path: str | Path, title: str, sections: list[dict]) -> Path:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    if title:
        doc.add_heading(title, level=0)
    for s in sections:
        if s.get("heading"):
            doc.add_heading(str(s["heading"]), level=1)
        for para in str(s.get("body", "")).split("\n"):
            if para.strip():
                doc.add_paragraph(para.strip())
        for b in s.get("bullets") or []:
            doc.add_paragraph(str(b), style="List Bullet")
        table = s.get("table") or []
        if table:
            ncol = max(len(r) for r in table)
            t = doc.add_table(rows=len(table), cols=ncol)
            t.style = "Table Grid"
            for i, row in enumerate(table):
                for j in range(ncol):
                    t.cell(i, j).text = str(row[j]) if j < len(row) else ""
    for st in doc.styles:
        try:
            if st.name == "Normal":
                st.font.size = Pt(11)
        except Exception:
            pass
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(p))
    return p


def create_xlsx(path: str | Path, sheets: list[dict] | dict) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    if isinstance(sheets, dict):
        sheets = [{"name": k, "rows": v} for k, v in sheets.items()]
    wb = Workbook()
    wb.remove(wb.active)
    for i, sh in enumerate(sheets or [{"name": "Sheet1", "rows": []}]):
        name = re.sub(r"[\[\]:*?/\\]", " ", str(sh.get("name") or f"Sheet{i + 1}"))[:31] or f"Sheet{i + 1}"
        ws = wb.create_sheet(title=name)
        rows = sh.get("rows") or []
        for r, row in enumerate(rows, 1):
            if not isinstance(row, (list, tuple)):
                row = [row]
            for c, val in enumerate(row, 1):
                if val is None or val == "":
                    continue
                if isinstance(val, str) and re.fullmatch(r"-?\d+(\.\d+)?", val.strip()):
                    try:
                        val = float(val) if "." in val else int(val)
                    except ValueError:
                        pass
                cell = ws.cell(row=r, column=c, value=val)
                if r == 1:
                    cell.font = Font(bold=True)
                    cell.fill = PatternFill("solid", fgColor="E8EDF7")
        for c in range(1, len(rows[0]) + 1 if rows and isinstance(rows[0], (list, tuple)) else 2):
            ws.column_dimensions[ws.cell(row=1, column=c).column_letter].width = 22
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(p))
    return p


def create_pptx(path: str | Path, title: str, slides: list[dict]) -> Path:
    from pptx import Presentation
    from pptx.util import Inches, Pt
    prs = Presentation()
    # title slide
    s0 = prs.slides.add_slide(prs.slide_layouts[0])
    s0.shapes.title.text = title or "Presentation"
    if len(s0.placeholders) > 1:
        s0.placeholders[1].text = time.strftime("%d %B %Y")
    for sl in slides or []:
        layout = prs.slide_layouts[1] if (sl.get("bullets") or sl.get("body")) else prs.slide_layouts[5]
        s = prs.slides.add_slide(layout)
        s.shapes.title.text = str(sl.get("title") or "Slide")[:120]
        bullets = sl.get("bullets") or ([x for x in str(sl.get("body", "")).split("\n") if x.strip()] if sl.get("body") else [])
        if len(s.placeholders) > 1 and bullets:
            tf = s.placeholders[1].text_frame
            tf.clear()
            for i, b in enumerate(bullets[:8]):
                para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                para.text = str(b)[:240]
                para.level = 0
                for run in para.runs:
                    run.font.size = Pt(20)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(p))
    return p


def _pdf_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for name in ("nirmala.ttf", "segoeui.ttf", "arial.ttf"):
        f = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name
        if f.exists():
            try:
                if "DeepUnicode" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("DeepUnicode", str(f)))
                return "DeepUnicode"
            except Exception:
                continue
    return "Helvetica"


def create_pdf(path: str | Path, title: str, paragraphs: list[str] | str) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.lib import colors
    font = _pdf_font()
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("DeepH1", parent=styles["Heading1"], fontName=font, fontSize=20, leading=25)
    h2 = ParagraphStyle("DeepH2", parent=styles["Heading2"], fontName=font, fontSize=13.5, leading=18, spaceBefore=8)
    body = ParagraphStyle("DeepBody", parent=styles["BodyText"], fontName=font, fontSize=10.5, leading=15, spaceAfter=5)
    story = []
    if title:
        story.append(Paragraph(sx.escape(str(title)), h1))
        story.append(Spacer(1, 5 * mm))

    def esc(s):
        return sx.escape(str(s)).replace("\n", "<br/>")

    items = paragraphs if isinstance(paragraphs, list) else [paragraphs]
    for item in items:
        if isinstance(item, dict):
            if item.get("heading"):
                story.append(Paragraph(esc(item["heading"]), h2))
            if item.get("body"):
                for para in str(item["body"]).split("\n"):
                    if para.strip():
                        story.append(Paragraph(esc(para.strip()), body))
            for b in item.get("bullets") or []:
                story.append(Paragraph("• " + esc(b), body))
            tbl = item.get("table") or []
            if tbl:
                ncol = max(len(r) for r in tbl)
                data = [[str(r[j]) if j < len(r) else "" for j in range(ncol)] for r in tbl]
                t = Table(data, repeatRows=1)
                t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), font), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                                       ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#99a7bd")),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8edf7")),
                                       ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                                       ("RIGHTPADDING", (0, 0), (-1, -1), 4)]))
                story += [t, Spacer(1, 4 * mm)]
        else:
            for para in str(item).split("\n"):
                if para.strip():
                    story.append(Paragraph(esc(para.strip()), body))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(p), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=title or "Deep document")
    doc.build(story or [Paragraph("(empty)", body)])
    return p


# ---------------- AI drafting (with local fallback) ----------------
def _ai(agent, messages, max_tokens=1400) -> str:
    if agent is None or getattr(agent, "backends", None) is None:
        return ""
    try:
        from . import llm_util
        if llm_util.blocked():
            return ""
        return llm_util.chat(agent, messages, max_tokens=max_tokens, temperature=0.4).strip()
    except Exception as e:
        print(f"[office] AI draft failed: {str(e)[:120]}")
        return ""


def _fallback_sections(instruction: str, source_text: str) -> tuple[str, list[dict]]:
    title = re.sub(r"^(?:make|create|write|generate|draft|build|turn)\s+(?:me\s+)?(?:a|an|the)?\s*", "",
                   instruction or "Document", flags=re.I).strip(" .:")[:90] or "Document"
    title = title[:1].upper() + title[1:]
    if source_text:
        t, secs = parse_sections(source_text)
        if secs:
            return title, secs
        paras = [p.strip() for p in re.split(r"\n\s*\n|\n", source_text) if len(p.strip()) > 2][:30]
        return title, [{"heading": "Content", "body": "\n\n".join(paras[:24]), "bullets": [], "table": []}]
    return title, [{"heading": "Overview", "body": instruction or title, "bullets": [], "table": []}]


def draft_document(kind: str, instruction: str, sources: list[str | Path] | None = None, agent=None,
                   out_dir: str | Path | None = None) -> str:
    k = _norm_kind(kind)
    if not k:
        return f"I can create documents in: docx (Word), xlsx (Excel), pptx (PowerPoint), pdf. Not '{kind}'."
    if not features.on("documents"):
        return "Documents & Office is off. Turn it on in Settings → Features."
    source_text = read_texts(sources or [])[:MAX_CHARS]
    src_note = f"\n\nSource material:\n{source_text}" if source_text else ""
    title, sections, sheets, slides = "", None, None, None
    if k in ("docx", "pdf"):
        txt = _ai(agent, [
            {"role": "system", "content": "You write clear, well-structured documents. Reply in markdown: one # title, "
             "then ## sections with short paragraphs, bullets and markdown tables where useful. No commentary before or "
             "after, no code fences."},
            {"role": "user", "content": f"Task: {instruction}\nWrite the complete document content only.{src_note}"}],
            max_tokens=1800)
        if txt:
            title, sections = parse_sections(txt)
        if not sections:
            title, sections = _fallback_sections(instruction, source_text)
        path = _out_path(title, k, out_dir)
        if k == "docx":
            create_docx(path, title, sections)
        else:
            create_pdf(path, title, sections)
    elif k == "xlsx":
        txt = _ai(agent, [
            {"role": "system", "content": "You turn notes/tables into spreadsheet data. Reply ONLY with JSON: "
             '{"title":"...","sheets":[{"name":"Sheet1","rows":[["Header1","Header2"],["value","value"]]}]}. '
             "Numbers should be JSON numbers. No markdown."},
            {"role": "user", "content": f"Task: {instruction}{src_note}"}], max_tokens=1600)
        data = _extract_json(txt) if txt else None
        if isinstance(data, dict) and data.get("sheets"):
            sheets = data["sheets"]
            title = str(data.get("title") or instruction[:60] or "Spreadsheet")
        else:
            title = _safe_title(re.sub(r"^(?:make|create|turn|export)\s+", "", instruction, flags=re.I))[:60]
            table_src = re.sub(r"(?m)^#{1,6}\s.*$\n?", "", source_text or "").strip()
            rows = parse_table_text(table_src or instruction)
            sheets = [{"name": "Sheet1", "rows": rows}]
        path = _out_path(title, k, out_dir)
        create_xlsx(path, sheets)
        nrows = sum(len(s.get("rows") or []) for s in sheets)
        return f"Created Excel workbook {path.name}: {len(sheets)} sheet(s), {nrows} row(s). Saved at {path}"
    else:  # pptx
        want = re.search(r"\b(\d{1,2})\s*(?:slides?|pages?)\b", instruction or "", re.I)
        count = max(1, min(30, int(want.group(1)))) if want else 8
        txt = _ai(agent, [
            {"role": "system", "content": "You create presentation outlines. Reply ONLY with JSON: "
             '{"title":"...","slides":[{"title":"...","bullets":["short point","short point"]}]}. No markdown.'},
            {"role": "user", "content": f"Task: {instruction}\nUse about {count} content slides.{src_note}"}],
            max_tokens=1600)
        data = _extract_json(txt) if txt else None
        if isinstance(data, dict) and data.get("slides"):
            title = str(data.get("title") or instruction[:60] or "Presentation")
            slides = [{"title": s.get("title", ""), "bullets": s.get("bullets") or []} for s in data["slides"]
                      if isinstance(s, dict)]
        if not slides:
            ftitle, secs = _fallback_sections(instruction, source_text)
            if source_text and len(secs) <= 1:
                # split long content into short slides
                body = secs[0]["body"] if secs else source_text
                sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", body) if len(s.strip()) > 3]
                chunk = max(1, len(sents) // max(1, count))
                secs = [{"heading": f"Part {i // chunk + 1}", "body": "\n".join(sents[i:i + chunk])}
                        for i in range(0, len(sents), chunk)]
            title = ftitle
            slides = [{"title": s.get("heading") or f"Slide {i + 1}",
                       "bullets": s.get("bullets") or [x.strip() for x in s.get("body", "").split("\n") if x.strip()][:6]}
                      for i, s in enumerate(secs) if (s.get("bullets") or s.get("body"))][:30] or \
                     [{"title": "Overview", "bullets": [instruction[:160]]}]
        path = _out_path(title, k, out_dir)
        create_pptx(path, title, slides)
        return f"Created PowerPoint {path.name}: {len(slides)} content slide(s) plus title. Saved at {path}"
    nsec = len(sections)
    preview = (sections[0].get("body", "") if sections else "")[:150].replace("\n", " ")
    return f"Created {k.upper()} {path.name}: {nsec} section(s). Saved at {path}" + (f"\nPreview: {preview}…" if preview else "")


def _sources_from_text(text: str) -> list[str]:
    return [p for p in re.findall(r"[A-Za-z]:\\[^\n\"']+?\.(?:pdf|docx|xlsx|pptx|txt|md|csv)", text or "", re.I) if Path(p).is_file()]


def convert_document(path: str | Path, target: str, out_dir: str | Path | None = None) -> str:
    if not features.on("documents"):
        return "Documents & Office is off. Turn it on in Settings → Features."
    k = _norm_kind(target)
    if not k:
        return f"I can convert to: docx, xlsx, pptx, pdf. Not '{target}'."
    try:
        d = read_document(path)
    except Exception as e:
        return f"I couldn't read {path}: {str(e)[:150]}"
    title = Path(path).stem
    base_dir = Path(out_dir) if out_dir else Path(path).parent
    path_out = _out_path(title, k, base_dir)
    if k == "docx":
        _, secs = parse_sections(d["text"])
        if not secs:
            secs = [{"heading": "Content", "body": d["text"][:30000], "bullets": [], "table": []}]
        create_docx(path_out, title, secs)
    elif k == "pdf":
        _, secs = parse_sections(d["text"])
        create_pdf(path_out, title, secs or [d["text"][:30000]])
    elif k == "xlsx":
        create_xlsx(path_out, [{"name": "Sheet1", "rows": parse_table_text(d["text"])}])
    else:
        lines = [x.strip(" #*-•") for x in d["text"].splitlines() if x.strip()]
        slides = []
        for i in range(0, min(len(lines), 60), 5):
            slides.append({"title": lines[i][:70], "bullets": [x[:180] for x in lines[i + 1:i + 5]]})
        create_pptx(path_out, title, slides or [{"title": title, "bullets": [d["text"][:180]]}])
    return f"Converted {Path(path).name} ({d['kind']}) → {k.upper()}: {path_out}"


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    if not features.on("documents"):
        return "Documents & Office is off. Turn it on in Settings → Features."
    try:
        if action == "read":
            d = read_document(arg or "")
            return f"{Path(arg).name} ({d['kind']}, {d['chars']} chars):\n{d['text'][:1800]}"
        if action == "make":
            kind, instruction = arg or "", extra or ""
            srcs = _sources_from_text(instruction)
            return draft_document(kind, instruction, srcs, agent)
        if action == "make_page":
            kind = arg or "docx"
            b = getattr(agent, "browser", None) if agent is not None else None
            try:
                page = b.read_page() if b is not None and hasattr(b, "read_page") else ""
            except Exception:
                page = ""
            if not page.strip():
                return "There is no readable page text. Open the page first or paste the text."
            return _draft_from_text(kind, page, agent)
        if action == "convert":
            return convert_document(arg or "", extra or "")
    except Exception as e:
        return f"Documents failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that document command."


def _draft_from_text(kind: str, page_text: str, agent=None) -> str:
    """Build a document from already-fetched page text (no temporary files)."""
    k = _norm_kind(kind)
    if not k:
        return f"Unknown document type '{kind}'."
    text = page_text[:12000]
    if k in ("docx", "pdf"):
        txt = _ai(agent, [{"role": "system", "content": "Turn this page content into clean markdown notes: one # title, "
                                                          "## sections, short bullets. No commentary."},
                          {"role": "user", "content": text[:9000]}], max_tokens=1400)
        title, secs = parse_sections(txt) if txt else _fallback_sections("Page summary", text)
        path = _out_path(title, k)
        if k == "docx":
            create_docx(path, title, secs)
        else:
            create_pdf(path, title, secs)
        return f"Created {k.upper()} {path.name} ({len(secs)} section(s)) from the page. Saved at {path}"
    if k == "xlsx":
        rows = parse_table_text(text)
        path = _out_path("page-table", "xlsx")
        create_xlsx(path, [{"name": "Page data", "rows": rows}])
        return f"Created Excel workbook {path.name} from the page ({len(rows)} row(s)). Saved at {path}"
    txt = _ai(agent, [{"role": "system", "content": 'Reply ONLY JSON: {"title":"...","slides":[{"title":"...",'
                                                       '"bullets":["..."]}]}'},
                      {"role": "user", "content": f"Make up to 10 slides from this page:\n{text[:8000]}"}], max_tokens=1400)
    data = _extract_json(txt) if txt else None
    if isinstance(data, dict) and data.get("slides"):
        title, slides = str(data.get("title") or "Slides"), data["slides"]
    else:
        lines = [x.strip() for x in text.splitlines() if x.strip()]
        bullets = [re.sub(r"^#+\s*", "", x) for x in lines[:40]]
        title = bullets[0][:80] if bullets else "Slides"
        slides = [{"title": f"Slide {i // 5 + 1}", "bullets": bullets[i:i + 5]} for i in range(1, len(bullets), 5)]
    path = _out_path(title, "pptx")
    create_pptx(path, title, slides[:20])
    return f"Created PowerPoint {path.name} ({len(slides)} slide(s)) from the page. Saved at {path}"
