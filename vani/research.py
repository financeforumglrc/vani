"""Deep Research — local-first report builder with numbered citations (0.22.0).

`research(topic)` gathers sources from:
1. Deepanshu's local Second Brain (CV, PDFs, notes, indexed sites — offline);
2. optional web results (DuckDuckGo HTML endpoint; best-effort 4 s timeout; disable with ``VANI_RESEARCH_WEB=false``).

It writes an extractive, cited Markdown report + PDF under ``%LOCALAPPDATA%\\Vani\\research`` and ingests the report
into the Second Brain so it stays searchable. No AI key is required — every finding is quoted/paraphrased from the
collected sources with a [n] citation. Web fetching is injectable (``web_search_fn`` / ``local_search_fn``) for tests.
"""
from __future__ import annotations

import html as _html
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit

from .vault import data_dir

OUT_DIR = data_dir() / "research"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DeepAssistant/0.22"


def slug(text: str, limit: int = 44) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (s[:limit].strip("-") or "research")


def _clean(text: str, limit: int = 500) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", str(text or ""), flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t)
    return " ".join(t.split())[:limit]


def search_local(topic: str, limit: int = 5) -> list[dict]:
    """Local Second Brain hits as sources (empty on any error)."""
    try:
        from . import second_brain
        rows = second_brain.search(topic, limit=limit) or []
    except Exception:
        return []
    out = []
    for r in rows[:limit]:
        out.append({"title": str(r.get("title") or "Local document")[:140],
                    "snippet": _clean(r.get("snippet") or r.get("text") or "", 420),
                    "url": str(r.get("path") or r.get("url") or ""), "kind": "local",
                    "source": str(r.get("source") or r.get("kind") or "Second Brain")[:80]})
    return out


def search_web(topic: str, limit: int = 5, timeout: float = 4.0) -> list[dict]:
    """Best-effort DuckDuckGo HTML results; returns [] on network/format errors."""
    try:
        import requests
        from .providers import USER_AGENT
        r = requests.get("https://html.duckduckgo.com/html/", params={"q": topic},
                         headers={"User-Agent": f"{_UA} {USER_AGENT}"}, timeout=float(timeout))
        if getattr(r, "status_code", 0) != 200:
            return []
        text = r.text or ""
    except Exception:
        return []
    out: list[dict] = []
    pat = re.compile(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
    snips = re.findall(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', text, re.S | re.I)
    for i, m in enumerate(pat.finditer(text)):
        href = _html.unescape(m.group(1))
        if "uddg=" in href:
            try:
                href = unquote(parse_qs(urlsplit(href).query).get("uddg", [href])[0])
            except Exception:
                pass
        title = _clean(m.group(2), 140)
        if not title or not href.startswith(("http://", "https://")):
            continue
        snippet = _clean(snips[i] if i < len(snips) else "", 420)
        out.append({"title": title, "url": href, "snippet": snippet, "kind": "web",
                    "source": urlsplit(href).netloc.replace("www.", "")[:80]})
        if len(out) >= max(1, int(limit)):
            break
    return out


def _dedupe(sources: list[dict], limit: int = 8) -> list[dict]:
    out, seen = [], set()
    for s in sources:
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or s.get("path") or "").strip()
        title = _clean(s.get("title") or "Source", 140)
        snip = _clean(s.get("snippet") or s.get("text") or "", 520)
        key = url.lower() or title.lower()
        if not snip and not url:
            continue
        if key in seen:
            continue
        seen.add(key)
        kind = str(s.get("kind") or "").strip().lower()
        if kind not in ("local", "web"):  # normalize: http(s) sources are web, everything else is local
            kind = "web" if url.lower().startswith(("http://", "https://")) else "local"
        out.append({"n": len(out) + 1, "title": title, "url": url, "snippet": snip,
                    "kind": kind, "source": str(s.get("source") or "")[:80]})
        if len(out) >= limit:
            break
    return out


def _first_sentence(text: str) -> str:
    t = " ".join(str(text or "").split())
    if not t:
        return ""
    parts = re.split(r"(?<=[.!?।])\s+", t)
    return (parts[0] if parts else t)[:220]


def build_report(topic: str, sources: list[dict], now: float | None = None) -> str:
    """Extractive Markdown report with numbered citations [n]."""
    ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(now if now is not None else time.time()))
    local = sum(1 for s in sources if s.get("kind") == "local")
    web = len(sources) - local
    lines = [f"# Deep Research: {topic.strip()}", "",
             f"_Generated {ts} · {len(sources)} source(s) ({local} local, {web} web) · local-first extractive report_", "",
             "## Summary"]
    if sources:
        for s in sources[:5]:
            lines.append(f"- {_first_sentence(s['snippet']) or s['title']} [{s['n']}]")
    else:
        lines.append("- No sources were found for this topic.")
    lines += ["", "## Findings"]
    for s in sources:
        lines.append(f"### {s['n']}. {s['title']} [{s['n']}]")
        if s.get("snippet"):
            lines.append(s["snippet"])
        src = s.get("url") or s.get("source") or ""
        if src:
            lines.append(f"Source: {src}")
        lines.append("")
    lines += ["## Sources"]
    for s in sources:
        link = s.get("url") or "(local document)"
        lines.append(f"{s['n']}. {s['title']} — {s['source'] or s['kind']} — {link}")
    if not sources:
        lines.append("(none)")
    lines += ["", "## Caveats",
              "- Extractive report generated locally from the sources above; verify time-sensitive facts before acting.",
              "- Web results are best-effort snippets from DuckDuckGo; local sources come from Deepanshu's Second Brain.", ""]
    return "\n".join(lines)


def _save_pdf(path: Path, topic: str, sources: list[dict]) -> Path | None:
    try:
        from . import office
        blocks: list[dict] = [{"body": f"Generated {time.strftime('%Y-%m-%d %H:%M')} · {len(sources)} source(s) · "
                                       "local-first extractive report"}]
        if sources:
            blocks.append({"heading": "Summary", "bullets": [f"{_first_sentence(s['snippet']) or s['title']} [{s['n']}]"
                                                              for s in sources[:6]]})
        for s in sources:
            blocks.append({"heading": f"{s['n']}. {s['title']} [{s['n']}]",
                           "body": s.get("snippet") or "", "bullets": [f"Source: {s.get('url') or s.get('source') or ''}"]})
        blocks.append({"heading": "Caveats", "bullets": [
            "Extractive report; verify time-sensitive facts before acting.",
            "Local sources: Deepanshu's Second Brain. Web results: best-effort DuckDuckGo snippets."]})
        office.create_pdf(path, f"Deep Research: {topic}", blocks)
        return path if path.is_file() else None
    except Exception as e:
        print(f"[research] pdf: {type(e).__name__}: {str(e)[:120]}")
        return None


def research(topic: str, *, use_web: bool | None = None, web_search_fn=None, local_search_fn=None,
             out_dir=None, now: float | None = None, max_sources: int = 8, ingest: bool = True) -> dict:
    """Gather sources, write cited Markdown + PDF, ingest into Second Brain and return a summary dict."""
    topic = " ".join(str(topic or "").split())[:200]
    if not topic:
        return {"ok": False, "error": "Tell me what topic to research, e.g. 'deep research on UPI fraud'."}
    if use_web is None:
        use_web = str(os.environ.get("VANI_RESEARCH_WEB", "true")).strip().lower() not in ("0", "false", "no", "off")
    srcs: list[dict] = []
    try:
        local_fn = local_search_fn or search_local
        srcs += list(local_fn(topic, limit=4) or [])
    except Exception as e:
        print(f"[research] local search: {type(e).__name__}: {str(e)[:100]}")
    if use_web:
        try:
            web_fn = web_search_fn or search_web
            srcs += list(web_fn(topic, limit=5) or [])
        except Exception as e:
            print(f"[research] web search: {type(e).__name__}: {str(e)[:100]}")
    sources = _dedupe(srcs, limit=max(1, min(12, int(max_sources))))
    if not sources:
        return {"ok": False, "topic": topic, "sources": [],
                "error": f"No local or web sources found for '{topic}'. Add relevant docs to the Second Brain or "
                         "enable web search (VANI_RESEARCH_WEB=true)."}
    md = build_report(topic, sources, now=now)
    d = Path(out_dir) if out_dir else OUT_DIR
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))
    base = f"{slug(topic)}-{stamp}"
    md_path = d / f"{base}.md"
    md_path.write_text(md, encoding="utf-8")
    pdf_path = _save_pdf(d / f"{base}.pdf", topic, sources)
    ingested = False
    if ingest:
        try:
            from . import second_brain
            res = second_brain.ingest_text(f"Research: {topic}", md, kind="research", source="deep-research", key=base)
            ingested = bool(res.get("ok", True))
        except Exception as e:
            print(f"[research] ingest: {type(e).__name__}: {str(e)[:100]}")
    local_n = sum(1 for s in sources if s["kind"] == "local")
    text = (f"Deep Research '{topic[:80]}': {len(sources)} source(s) ({local_n} local, {len(sources) - local_n} web). "
            f"Report: {md_path}" + (f" · PDF: {pdf_path}" if pdf_path else ""))
    return {"ok": True, "topic": topic, "title": f"Deep Research: {topic}", "sources": sources,
            "count": len(sources), "local": local_n, "web": len(sources) - local_n,
            "markdown": md, "text": text, "path": str(md_path), "pdf_path": str(pdf_path) if pdf_path else "",
            "ingested": ingested}


def reset_for_tests() -> None:
    try:
        if OUT_DIR.exists():
            for f in OUT_DIR.iterdir():
                if f.is_file():
                    f.unlink()
    except OSError:
        pass
