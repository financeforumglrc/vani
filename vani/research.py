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
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit

from .vault import data_dir

OUT_DIR = data_dir() / "research"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DeepAssistant/0.43"
_AI_SESSION = "deep-research-" + uuid.uuid4().hex[:16]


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
    """DuckDuckGo HTML first, then public Wikipedia + Google News RSS fallback; never raises (0.43.0)."""
    text = ""
    try:
        import requests
        from .providers import USER_AGENT
        r = requests.get("https://html.duckduckgo.com/html/", params={"q": topic},
                         headers={"User-Agent": f"{_UA} {USER_AGENT}"}, timeout=float(timeout))
        if getattr(r, "status_code", 0) == 200:
            text = r.text or ""
    except Exception:
        text = ""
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
    if out:
        return out
    # 0.43.0: DuckDuckGo HTML sometimes serves a bot challenge / empty page; fall back to public Wikipedia + News.
    lim = max(1, int(limit))
    wiki = search_wikipedia(topic, limit=min(2, lim), timeout=float(timeout))
    if len(wiki) >= lim:
        return wiki[:lim]
    news = search_news(topic, limit=lim - len(wiki), timeout=float(timeout))
    return (wiki + news)[:lim]


def search_wikipedia(topic: str, limit: int = 3, timeout: float = 5.0) -> list[dict]:
    """Wikipedia search + intro extracts (public MediaWiki API, no key). Returns [] on any error."""
    try:
        import requests
        hdr = {"User-Agent": _UA}
        r = requests.get("https://en.wikipedia.org/w/api.php", params={
            "action": "query", "list": "search", "srsearch": topic, "srlimit": max(1, min(5, int(limit))),
            "format": "json"}, headers=hdr, timeout=float(timeout))
        if getattr(r, "status_code", 0) != 200:
            return []
        hits = ((r.json() or {}).get("query") or {}).get("search") or []
        titles = [str(h.get("title") or "") for h in hits if h.get("title")][:max(1, int(limit))]
        if not titles:
            return []
        r2 = requests.get("https://en.wikipedia.org/w/api.php", params={
            "action": "query", "prop": "extracts|info", "inprop": "url", "exintro": 1, "explaintext": 1,
            "exsentences": 3, "titles": "|".join(titles), "format": "json", "redirects": 1}, headers=hdr,
            timeout=float(timeout))
        if getattr(r2, "status_code", 0) != 200:
            return []
        pages = ((r2.json() or {}).get("query") or {}).get("pages") or {}
        by_title = {str(p.get("title") or "").lower(): p for p in pages.values() if isinstance(p, dict)}
        out: list[dict] = []
        for t in titles:
            p = by_title.get(t.lower()) or {}
            url = str(p.get("fullurl") or ("https://en.wikipedia.org/wiki/" + quote_plus(t.replace(" ", "_"))))
            extract = _clean(p.get("extract") or "", 520)
            if not extract:
                continue
            out.append({"title": str(p.get("title") or t)[:140], "url": url, "snippet": extract, "kind": "web",
                        "source": "en.wikipedia.org"})
            if len(out) >= max(1, int(limit)):
                break
        return out
    except Exception:
        return []


def search_news(topic: str, limit: int = 4, timeout: float = 5.0) -> list[dict]:
    """Fresh headlines from the public Google News RSS feed (no key). Returns [] on any error."""
    try:
        import requests
        r = requests.get("https://news.google.com/rss/search",
                         params={"q": topic, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"},
                         headers={"User-Agent": _UA}, timeout=float(timeout))
        if getattr(r, "status_code", 0) != 200:
            return []
        text = r.text or ""
    except Exception:
        return []
    out: list[dict] = []
    for item in re.findall(r"<item>(.*?)</item>", text, re.S | re.I):
        tm = re.search(r"<title>(.*?)</title>", item, re.S | re.I)
        lm = re.search(r"<link>(.*?)</link>", item, re.S | re.I)
        pm = re.search(r"<pubDate>(.*?)</pubDate>", item, re.S | re.I)
        sm = re.search(r"<source[^>]*>(.*?)</source>", item, re.S | re.I)
        title = _clean(tm.group(1) if tm else "", 160)
        link = _html.unescape((lm.group(1) if lm else "").strip())
        if not title or not link.startswith(("http://", "https://")):
            continue
        date = _clean(pm.group(1) if pm else "", 32)
        source = _clean(sm.group(1) if sm else "", 60) or "Google News"
        snippet = f"{title} — {source}" + (f" ({date[:16]})" if date else "")
        out.append({"title": title, "url": link, "snippet": snippet[:520], "kind": "web",
                    "source": source[:80], "published": date})
        if len(out) >= max(1, int(limit)):
            break
    return out


def gather_web(topic: str, limit: int = 7, timeout: float = 5.0) -> list[dict]:
    """Multi-source free web research: Wikipedia depth + fresh Google News headlines + general DuckDuckGo."""
    limit = max(1, min(10, int(limit)))
    cands: list[dict] = []
    for fn, n in ((search_wikipedia, 2), (search_news, 3), (search_web, 2)):
        if len(cands) >= limit:
            break
        try:
            cands += list(fn(topic, limit=n, timeout=timeout) or [])
        except TypeError:
            try:
                cands += list(fn(topic, limit=n) or [])
            except Exception:
                pass
        except Exception:
            pass
    out: list[dict] = []
    seen: set[str] = set()
    for s in cands:
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "").strip()
        title = _clean(s.get("title") or "", 140)
        snip = _clean(s.get("snippet") or "", 520)
        key = (url or title).lower()
        if (not url and not snip) or key in seen:
            continue
        seen.add(key)
        out.append({"title": title or url[:80], "url": url, "snippet": snip, "kind": "web",
                    "source": str(s.get("source") or urlsplit(url).netloc.replace("www.", ""))[:80]})
        if len(out) >= limit:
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


_SYNTH_SYSTEM = (
    "You are Deep's senior research analyst. Write accurate, well-structured, citation-grounded reports using ONLY the "
    "numbered sources supplied. Rules: cite factual claims inline like [1] or [2][4]; never cite a number outside the "
    "supplied range; never invent sources, URLs, figures, quotes or dates; if evidence is thin, conflicting or dated, "
    "say so plainly; no code fences; return clean GitHub-flavored Markdown with '##' sections and '###' sub-sections. "
    "Write in English unless the topic itself is in Hindi/Hinglish, in which case use simple Hinglish.")

_SYNTH_HEADINGS = "## Executive Summary", "## Key Findings", "## Evidence Snapshot", "## Practical Implications", "## Limitations & Caveats"


def _zero_cost_go_route(env=None) -> dict | None:
    """Return an OpenCode Go route only when the $0 policy validator allows it (exact Go endpoint + Go model + key)."""
    get = (env.get if hasattr(env, "get") and not callable(env) else (env or os.environ.get))
    key = str(get("OPENCODE_API_KEY") or "").strip()
    if not key:
        return None
    base = str(get("OPENCODE_BASE_URL") or "https://opencode.ai/inference/go/openai/v1").rstrip("/")
    model = str(get("OPENCODE_MODEL") or "deepseek-v4.1-flash").strip()
    try:
        from .deskflow import validate_route
        route = validate_route("opencode", base, model, "go", env if env is not None else os.environ)
    except Exception:
        return None
    return {**route, "api_key": key}


def _complete_route(route: dict, messages: list[dict], *, timeout: float = 55.0) -> str:
    try:
        import requests
        from .providers import USER_AGENT
        r = requests.post(str(route["endpoint"]).rstrip("/") + "/chat/completions", headers={
            "Authorization": f"Bearer {route['api_key']}", "Content-Type": "application/json",
            "x-opencode-session": _AI_SESSION, "User-Agent": USER_AGENT}, json={
            "model": route["model"], "messages": messages, "temperature": 0.3, "max_tokens": 2600}, timeout=float(timeout))
        if getattr(r, "status_code", 0) != 200:
            print(f"[research] ai status {getattr(r, 'status_code', '?')}")
            return ""
        data = r.json() or {}
        msg = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
        content = msg.get("content") or ""
        if isinstance(content, list):
            content = "\n".join(str(p.get("text") or "") if isinstance(p, dict) else str(p) for p in content)
        return str(content or "")
    except Exception as e:
        print(f"[research] ai error: {type(e).__name__}: {str(e)[:120]}")
        return ""


def _clean_ai_report(raw: str, topic: str, sources: list[dict], model: str) -> str:
    t = str(raw or "").strip()
    t = re.sub(r"^```(?:markdown|md)?\s*\n?", "", t, flags=re.I)
    t = re.sub(r"\n?```\s*$", "", t).strip()
    if len(t) < 400:
        return ""
    if not t.lstrip().startswith("#"):
        t = f"# Deep Research: {topic}\n\n" + t
    # Replace any model-written bibliography with the exact canonical source list (never trust invented references).
    for pat in (r"\n#{1,3}\s+References\s*\n", r"\n#{1,3}\s+Sources\s*\n", r"\n#{1,3}\s+Bibliography\s*\n"):
        t = re.split(pat, t, maxsplit=1, flags=re.I)[0].rstrip()
    cites = {int(x) for x in re.findall(r"\[(\d{1,2})\]", t)}
    if not cites or any(c < 1 or c > len(sources) for c in cites):
        return ""
    if len(cites) < min(2, len(sources)):
        return ""
    if len(re.findall(r"(?m)^##\s+\S", t)) < 3:
        return ""
    lines = [t, "", "## References"]
    for s in sources:
        link = s.get("url") or s.get("source") or "(local document)"
        lines.append(f"{s['n']}. {s['title']} — {link}")
    lines += ["", f"_Synthesized from the {len(sources)} listed source(s) with {model} via OpenCode Go "
                  "($0 incremental route); verify time-sensitive claims before acting._", ""]
    return "\n".join(lines)


def synthesize_report(topic: str, sources: list[dict], *, style: str = "APA 7", complete_fn=None, env=None,
                      timeout: float = 55.0) -> str:
    """0.43.0: optional AI-synthesized, citation-checked report via the allowed $0 OpenCode Go route.

    Returns Markdown, or "" when the route is not allowed/configured, the call fails, or the output fails checks
    (missing/out-of-range citations, too short, no structured sections) — callers then keep the extractive report.
    """
    topic = " ".join(str(topic or "").split())[:200]
    if not topic or not sources:
        return ""
    route = _zero_cost_go_route(env)
    if not route:
        return ""
    numbered: list[str] = []
    budget = 4200
    used = 0
    for s in sources:
        block = (f"[{s['n']}] {s['title']}\nURL/source: {s.get('url') or s.get('source') or '(local document)'}\n"
                 f"Excerpt: {str(s.get('snippet') or '')[:520]}\n")
        if used + len(block) > budget and numbered:
            break
        numbered.append(block)
        used += len(block)
        if len(numbered) >= 10:
            break
    prompt = (f"Topic: {topic}\nCitation style: {style}\n\nWrite the report now with these sections:\n"
              + "\n".join(f"- {h}" for h in _SYNTH_HEADINGS) + "\n- ## References\n"
              "Executive Summary: 3-5 bullets with citations. Key Findings: 3-5 sub-sections, each a short paragraph grounded "
              "in the sources with inline [n]. Evidence Snapshot: a compact markdown table (Insight | Source | Citation). "
              "Practical Implications: 3 bullets. Limitations & Caveats: note freshness, gaps, conflicting evidence. "
              "Use at least two distinct source numbers; only use numbers from 1 to "
              f"{len(sources)}.\n\nNumbered sources:\n" + "\n".join(numbered))
    messages = [{"role": "system", "content": _SYNTH_SYSTEM}, {"role": "user", "content": prompt}]
    try:
        raw = complete_fn(route, messages) if complete_fn is not None else _complete_route(route, messages, timeout=timeout)
    except Exception as e:
        print(f"[research] synthesis error: {type(e).__name__}: {str(e)[:120]}")
        return ""
    return _clean_ai_report(str(raw or ""), topic, sources, str(route.get("model") or "DeepSeek"))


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
            ingested = bool(res.get("ok", True)) if isinstance(res, dict) else bool(res)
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
