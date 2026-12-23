"""Command grammar for Deep 0.12.0 features (coding companion, project brain, vision, office, profile, career,
trust center, phone, sync, live dashboard, meeting 2.0, recording, triggers, workspaces, updates, licensing,
feature switches, doctor and benchmark). quick.parse calls parse() before workflow/vault/plugins parsing and
quick.run dispatches new plan kinds to run().
"""
from __future__ import annotations

import re

from . import features


def _fm(pattern: str, string: str):
    return re.fullmatch(pattern, string, re.I)


def _find_feature(text: str) -> str | None:
    """Find a feature id mentioned in text (id tokens or common aliases)."""
    t = " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() + " "
    aliases = {
        "vision": "screen_vision", "phone": "phone_companion", "sync": "encrypted_sync",
        "triggers": "event_triggers", "trigger": "event_triggers", "recording": "desktop_recording",
        "recordings": "desktop_recording", "desktop recording": "desktop_recording",
        "live dashboard": "live_dashboard", "dashboard": "live_dashboard",
        "meeting": "meeting2", "meeting 2": "meeting2", "meeting companion": "meeting2",
        "project brain": "project_brain", "brain": "project_brain", "coding": "coding_companion",
        "coding companion": "coding_companion", "auto write": "auto_write", "autowrite": "auto_write",
        "auto continue": "auto_continue", "autocontinue": "auto_continue", "auto update": "auto_update",
        "autoupdate": "auto_update", "licensing": "licensing", "license": "licensing", "licence": "licensing",
        "hindi": "i18n", "i18n": "i18n", "sandbox": "plugin_sandbox", "plugin sandbox": "plugin_sandbox",
        "breaker": "circuit_breaker", "circuit breaker": "circuit_breaker", "smart router": "smart_router",
        "trust": "trust_center", "trust center": "trust_center", "autofill": "profile_autofill",
        "auto fill": "profile_autofill", "job tracker": "job_tracker", "jobs": "job_tracker",
        "documents": "documents", "office": "documents", "workspace": "workspaces",
        "remote approvals": "remote_approvals", "push notifications": "push_notifications",
        "notifications": "push_notifications", "onboarding": "onboarding", "doctor": "doctor",
        "benchmark": "benchmark", "system audio": "system_audio", "speaker audio": "system_audio",
        "diarization": "diarization", "speaker labels": "diarization", "mock interview": "mock_interview",
        "screen watch": "screen_watch", "screen watching": "screen_watch", "live preview": "live_preview",
    }
    for alias in sorted(aliases, key=len, reverse=True):
        if f" {alias} " in t:
            fid = aliases[alias]
            if fid in features.BY_ID:
                return fid
    best = None
    for feat in features.FEATURES:
        toks = [w for w in feat.id.split("_") if len(w) >= 2]
        if toks and all(re.search(rf"\b{re.escape(w)}\b", t) for w in toks):
            if best is None or len(feat.id) > len(features.BY_ID[best].id):
                best = feat.id
    return best


# ---------------- individual parsers ----------------
def _parse_coding(t: str):
    tl = t.lower()
    if _fm(r"coding(?: companion)? live preview|(?:show )?coding(?: companion)? preview", t):
        return ("coding", ("preview", None))
    if _fm(r"coding(?: companion)? (?:status|progress)|how is (?:the )?coding(?: companion)?(?: going)?", t):
        return ("coding", ("status", None))
    m = _fm(r"(?:make|create|draft|write|generate|plan)\s+(?:me\s+)?(?:a\s+|the\s+)?(?:coding\s+)?roadmap"
            r"(?:\s+(?:for|to|about)\s+(.+))?", t)
    if m:
        return ("coding", ("roadmap", (m[1] or "").strip()))
    if _fm(r"(?:start|begin|run|turn on)\s+(?:the\s+)?coding\s*(?:companion|watchdog|watch|mode|agent)?(?:\s+(.*))?", t):
        m = re.search(r"(?:start|begin|run|turn on)\s+(?:the\s+)?coding\s*(?:companion|watchdog|watch|mode|agent)?\s*(.*)$",
                      t, re.I)
        rest = (m[1].strip() if m else "")
        root, goal = "", ""
        if rest:
            gm = re.search(r"\s+(?:for|goal[:\s]+|to build|to implement|to make|to add)\s+(.+)$", " " + rest, re.I)
            if gm and not re.match(r"^(?:[a-z]:\\|[\\/.]|~)", gm.group(1).strip()):
                goal = gm.group(1).strip()
                rest = (" " + rest)[:gm.start()].strip()
            rest = re.sub(r"^(?:in|on|at|inside|project)\s+", "", rest, flags=re.I).strip().strip("\"'")
            if rest and (re.match(r"^(?:[a-z]:\\|[\\/]|~|\.{1,2}[\\/])", rest) or "\\" in rest or "/" in rest):
                root = rest
            elif rest and not goal:
                root = rest
        return ("coding", ("start", root, goal))
    if _fm(r"send (?:the )?(?:next|current) (?:phase |step )?prompt|send next phase|continue coding|send prompt|type next phase", t):
        return ("coding", ("send", None))
    if _fm(r"(?:coding )?phase (?:is )?(?:done|complete|finished)|coding phase done|stop waiting for (?:the )?phase|i finished (?:the )?phase", t):
        return ("coding", ("done", None))
    if _fm(r"pause (?:the )?(?:coding|companion|watchdog)(?: companion)?|pause coding", t):
        return ("coding", ("pause", None))
    if _fm(r"resume (?:the )?(?:coding|companion|watchdog)(?: companion)?|resume coding", t):
        return ("coding", ("resume", None))
    if _fm(r"stop (?:the )?coding(?: companion| watchdog| watch)?|stop coding|stop (?:the )?watchdog", t):
        return ("coding", ("stop", None))
    _ = tl
    return None


def _parse_brainproj(t: str):
    m = _fm(r"(?:re)?index (?:my |the )?(?:project|codebase|repo|repository)(?: (?:at |in )?(.+))?", t)
    if not m:
        m = _fm(r"(?:update|refresh|build|scan|rebuild) (?:my |the )?(?:project brain|project index|codebase|code index)"
                r"(?: (?:at |in )?(.+))?", t)
    if m:
        return ("brainproj", ("index", (m[1] or "").strip().strip("\"'") or None))
    m = _fm(r"(?:update|write|refresh|make|generate|rebuild) (?:my |the )?project[ _]?state(?:\.md)?(?: file)?"
            r"(?: (?:for|in|at) (.+))?", t)
    if m:
        return ("brainproj", ("state", (m[1] or "").strip().strip("\"'") or None))
    m = _fm(r"(?:show|open|read|what is in) (?:my |the )?project[ _]?state(?:\.md)?(?: file)?(?: (?:for|in|at) (.+))?", t)
    if m:
        return ("brainproj", ("show_state", (m[1] or "").strip().strip("\"'") or None))
    m = _fm(r"(?:project )?search (?:my |the )?(?:project|codebase|repo|repository) for (.+)", t)
    if not m:
        m = _fm(r"(?:find|locate|where is|where are) (.+?) (?:defined )?in (?:my |the )?(?:project|codebase|code|repo|repository)", t)
    if not m:
        m = _fm(r"(?:project|codebase) (?:search|find) (?:for )?(.+)", t)
    if m:
        return ("brainproj", ("search", m[1].strip()))
    m = _fm(r"(?:what(?:'s| is| has)? changed|what changes are there|show (?:me )?(?:the )?changes) "
            r"in (?:my |the )?(?:project|repo|repository|codebase)(?: since (.+))?", t)
    if not m:
        m = _fm(r"(?:my |the )?(?:project|repo|codebase) changes(?: since (.+))?", t)
    if m:
        return ("brainproj", ("changed", (m[1] or "").strip() or None))
    m = _fm(r"(?:review|check|look at) (?:my |the |last )?(?:diff|changes|code changes|uncommitted changes|commit)"
            r"(?: in (?:my |the )?(?:project|repo))?", t)
    if not m:
        m = _fm(r"(?:review|check) (?:my )?(?:project|code) (?:diff|changes)", t)
    if m:
        return ("brainproj", ("review", None))
    m = _fm(r"(?:which|what) files (?:will|does|do) (?:this |my |the )?(?:change|diff|feature)? ?(?:affect|be affected)(?: if (.+))?"
            r"|(?:affected|impacted) files(?: (?:for|by))? (.+)"
            r"|what files (?:does|will) (.+?) affect", t)
    if m:
        return ("brainproj", ("affected", next((g for g in m.groups() if g), t).strip()))
    return None


def _parse_vision(t: str):
    m = _fm(r"look at (?:my |the )?screen(?: and (.+))?", t)
    if m:
        return ("vision", ("look", (m[1] or "").strip() or None))
    m = _fm(r"what(?:'s| is) (?:wrong )?(?:on|showing on) (?:my |the )?screen(?: and (.+))?", t)
    if m:
        q = (m[1] or "").strip()
        return ("vision", ("look", q or ("what is wrong or notable on this screen" if "wrong" in t.lower() else None)))
    if _fm(r"what(?:'s| is) on (?:my |the )?screen", t):
        return ("vision", ("look", None))
    m = _fm(r"(?:read|ocr|scan) (?:this |the )?(?:image|screenshot|picture|photo|pdf|scanned pdf)"
            r"(?: file)?(?: (?:at )?(.+))?", t)
    if m and (t.lower().startswith(("ocr ", "read image", "read screenshot", "read pdf")) or
              re.search(r"(?i)(image|screenshot|picture|photo|pdf)", t)):
        path = (m[1] or "").strip().strip("\"'")
        if path or t.lower().startswith("ocr "):
            return ("vision", ("read", path or None))
    m = _fm(r"(?:ocr|read image|read screenshot|read pdf) (.+)", t)
    if m:
        return ("vision", ("read", m[1].strip().strip("\"'")))
    m = _fm(r"click (.+?) on (?:the )?screen", t)
    if m:
        return ("vision", ("click", m[1].strip().strip("\"'")))
    m = _fm(r"find (.+?) on (?:the )?screen", t)
    if m:
        return ("vision", ("find", m[1].strip().strip("\"'")))
    m = _fm(r"index (?:this |the )?screenshot(?: (.+))?", t)
    if m:
        return ("vision", ("index", (m[1] or "").strip().strip("\"'") or None))
    return None


_KIND_WORDS = (
    r"(?:word document|word file|docx|word|excel workbook|excel spreadsheet|excel sheet|excel file|excel|xlsx|"
    r"spreadsheet|sheet|powerpoint presentation|powerpoint|presentation|pptx|ppt|slide deck|slides|slide|pdf|"
    r"report|document|doc)")


def _kind_of(word: str) -> str:
    w = (word or "").lower()
    if "excel" in w or w in ("xlsx", "spreadsheet", "sheet"):
        return "xlsx"
    if any(x in w for x in ("powerpoint", "ppt", "presentation", "slide")):
        return "pptx"
    if w == "pdf":
        return "pdf"
    return "docx"


def _page_like(src: str, full: str) -> bool:
    return bool(re.search(r"\b(?:this|the|these|my) (?:page|pages|article|tab|site|lecture|table|job|jd|resume)\b",
                          src + " " + full, re.I)) or bool(re.search(r"\bthis (?:page|job|form|table)\b", full, re.I))


def _parse_docs(t: str):
    m = _fm(r"convert (?:the )?(?:file )?[\"']?([^\"']+?\.(?:docx|xlsx|pptx|pdf|txt|md|csv|tsv))[\"']? (?:to|into) "
            r"(" + _KIND_WORDS + r")", t)
    if m:
        return ("docs", ("convert", m[1].strip(), _kind_of(m[2])))
    m = _fm(r"(?:make|create|generate|write|draft|build)\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?(" + _KIND_WORDS + r")"
            r"(?:\s+(?:from|out of|using|about|on|for)\s+(.+))?", t)
    if m:
        kind = _kind_of(m[1])
        src = (m[2] or "").strip()
        if _page_like(src, t):
            return ("docs", ("make_page", kind, t))
        return ("docs", ("make", kind, t))
    m = _fm(r"(?:turn|convert|transform|change)\s+(.+?)\s+into\s+(?:a\s+|an\s+)?(.+)", t)
    if m:
        rest = m[2]
        km = re.search(_KIND_WORDS, rest, re.I)
        if km:
            kind = _kind_of(km.group(0))
            src = m[1].strip()
            if _page_like(src + " " + rest, t):
                return ("docs", ("make_page", kind, t))
            return ("docs", ("make", kind, t))
    m = _fm(r"(?:read|open|summarize|summarise|extract(?: text from)?)\s+(?:this |the )?(?:document|file|pdf|docx|excel|xlsx|pptx|word)"
            r"(?: (?:at |from )?[\"']?(.+?)\.(docx|xlsx|pptx|pdf|txt|md|csv|tsv)[\"']?)?", t)
    if m and m[1]:
        return ("docs", ("read", f"{m[1]}.{m[2]}"))
    m = _fm(r"(?:read|summarize|summarise|extract text from) [\"']?([^\"']+?\.(?:docx|xlsx|pptx|pdf|txt|md|csv|tsv))[\"']?", t)
    if m:
        return ("docs", ("read", m[1]))
    return None


def _parse_profile(t: str):
    from . import profile as _pf
    if _fm(r"(?:show |open |what(?:'s| is)(?: in)? )?(?:my )?profile|profile details|my details|show (?:me )?my profile", t):
        return ("profile", ("show", None, None))
    if _fm(r"(?:clear|delete|remove|forget) (?:my |the )?(?:whole )?profile", t):
        return ("profile", ("clear", None, None))
    m = _fm(r"(?:update|set|edit) my profile[:\-]?\s*(.+)", t)
    if m:
        return ("profile", ("set_text", m[1], None))
    m = _fm(r"(?:set|update|change|save)\s+my\s+(?:profile\s+)?([a-z][a-z ]{1,28}?)\s+(?:to|as|=|:)\s*(.+)", t)
    if m and _pf.normalize_field(m[1]):
        return ("profile", ("set", m[1], m[2].strip()))
    m = _fm(r"(?:my|mera|meri)\s+([a-z][a-z ]{1,28}?)\s+(?:is|are|hai|hain)\s+(.+)", t)
    if m and _pf.normalize_field(m[1]):
        return ("profile", ("set", m[1], m[2].strip()))
    if _fm(r"(?:fill|autofill|auto-fill|complete)\s+(?:(?:this|the|my|a|an)\s+)?(?:google\s+)?"
           r"(?:application\s+|registration\s+|job\s+|admission\s+)?(?:form|fields?|page|application)"
           r"(?:\s+(?:with|from|using)\s+my\s+(?:profile|details|info(?:rmation)?))?|"
           r"(?:fill|autofill)\s+(?:my\s+)?(?:details|info(?:rmation)?|profile)\s+(?:in|into|on)\s+"
           r"(?:this|the)\s+(?:google\s+)?(?:form|page|application)|"
           r"autofill\s+(?:this\s+)?(?:google\s+)?(?:page|form)|fill\s+this\s+(?:google\s+)?form", t):
        return ("profile", ("fill", None, None))
    return None


def _parse_career(t: str):
    m = _fm(r"(?:i\s+)?(?:applied|apply)\s+to\s+(.+?)\s+(?:at|with|in)\s+(.+)", t)
    if m:
        return ("career", ("add", m[2].strip(), m[1].strip()))
    m = _fm(r"(?:track|add|save|log)\s+(?:my\s+)?application\s+at\s+(.+?)\s+(?:as|for)\s+(.+)", t)
    if m:
        return ("career", ("add", m[1].strip(), m[2].strip()))
    m = _fm(r"(?:track|add|save|log)\s+(?:job|application|applying)\s+(.+?)\s+at\s+(.+)", t)
    if m:
        return ("career", ("add", m[2].strip(), m[1].strip()))
    m = _fm(r"(?:update|change|move|set)\s+(?:my\s+)?(?:application|job)\s*#?(\d+)\s+(?:to|as|status)\s+"
            r"(applied|interview|offer|rejected|withdrawn|saved)", t)
    if m:
        return ("career", ("update", m[1], m[2].lower()))
    if _fm(r"(?:show |list |what are )?(?:my )?(?:job )?applications|job tracker(?: status)?|list jobs|jobs i applied to|"
           r"show job tracker", t):
        return ("career", ("list", None, None))
    m = _fm(r"(?:tailor|adapt|customi[sz]e|optimize)\s+(?:my\s+)?resume(?:\s+(?:for|to|against)\s+(.+))?", t)
    if m:
        arg = (m[1] or "").strip()
        if not arg or re.search(r"\b(?:this|the) (?:page|job|role|position|jd|ad)|this job|this role|job description\b", arg, re.I):
            return ("career", ("tailor_page", None, None))
        return ("career", ("tailor", arg, None))
    m = _fm(r"(?:write|draft|make|generate|compose)\s+(?:me\s+)?(?:a\s+)?cover\s*letter(?:\s+(?:for|to)\s+(.+))?", t)
    if m:
        arg = (m[1] or "").strip()
        if not arg or re.search(r"\b(?:this|the) (?:page|job|role|position|jd|ad)|this job|this role|job description\b", arg, re.I):
            return ("career", ("cover_page", None, None))
        return ("career", ("cover", arg, None))
    return None


def _parse_trust(t: str):
    if _fm(r"pause (?:deep|everything|all automation|my assistant)", t):
        return ("trust", ("pause", None, None))
    if _fm(r"resume (?:deep|everything|all automation|my assistant)|unpause (?:deep|me)", t):
        return ("trust", ("resume", None, None))
    if _fm(r"(?:trust(?: center)?(?: status)?|show trust(?: center)?|trust center status)", t):
        return ("trust", ("status", None, None))
    if _fm(r"(?:show |list )?(?:my )?trust(?: center)? rules|trust rules", t):
        return ("trust", ("rules", None, None))
    m = _fm(r"never\s+(submit|autofill|fill(?:\s+forms?)?|operate)\s+(?:on|in|for|at)\s+(.+)", t)
    if m:
        verb = m[1].lower().split()[0]
        where = m[2].strip().strip("\"'")
        kind = "app" if re.match(r"(?i)^(?:the\s+)?(?:app|application)\s+", where) else "site"
        where = re.sub(r"(?i)^(?:the\s+)?(?:app|application)\s+", "", where) if kind == "app" else where
        act = {"submit": "never_submit", "autofill": "never_autofill", "fill": "never_autofill",
               "operate": "block_all"}[verb]
        return ("trust", ("add", f"{kind}|{where}", act))
    m = _fm(r"block\s+(site|website|app|application)\s+(.+)", t)
    if m:
        kind = "app" if m[1].lower() in ("app", "application") else "site"
        return ("trust", ("add", f"{kind}|{m[2].strip().strip(chr(34) + chr(39))}", "block_all"))
    m = _fm(r"(?:remove|delete)\s+trust (?:center )?rule\s+(.+)", t)
    if m:
        return ("trust", ("remove", m[1].strip().strip("\"'"), None))
    m = _fm(r"(?:show |view )?(?:trust |action )?audit(?: log| trail)?(?: last (\d+))?", t)
    if m:
        return ("trust", ("audit", (m[1] or "20"), None))
    if _fm(r"(?:replay|export)(?: the)? audit(?: log)?(?: to html)?", t):
        return ("trust", ("replay", None, None))
    return None


def _parse_phone_sync(t: str):
    # ---- 0.34.0 Phone Live Watch: PC keeps watching the phone screen when asked ----
    if _fm(r"(?:pc\s+ko\s+)?(?:phone\s+(?:ki|ka|ke)?\s*)?screen(?:\s+ko)?\s+(?:zara\s+)?(?:live\s+|stream\s+)?"
           r"(?:dekh(?:ta|te|ti)?\s+rah[eo]?|dekho|dekhe|watch\s+karo|monitor\s+karo|"
           r"(?:live|stream)\s+(?:karo|kar\s+do|chalu\s+karo)|(?:share|stream)\s+karo|"
           r"dikhao|dikha\s+do|bhejo|bhej\s+do|chalu\s+karo|on\s+karo|"
           r"pc\s+(?:par|ko)\s+(?:bhejo|dikhao|stream\s+karo))"
           r"(?:\s+jab\s+(?:mai|main|me)\s+bolu[n]?)?", t):
        if not _fm(r"(?:phone\s+(?:ki|ka|ke)?\s*)?screen.*\b(?:band|stop|off)\b", t):
            return ("phone", ("watch", None, None))
    if _fm(r"(?:phone\s+(?:ki|ka|ke)?\s*)?screen(?:\s+(?:ko\s+)?(?:dekhna|dikhana|stream(?:ing)?|watch(?:ing)?|"
           r"live|share(?:\s+karna)?|bhejna))?\s+(?:band|stop|off)(?:\s+(?:karo|kar\s+do|kar))?", t):
        return ("phone", ("watch_off", None, None))
    if _fm(r"(?:phone\s+(?:ki|ka|ke)?\s*)?screen\s+(?:watch|stream|live|sharing)?\s*(?:ka\s+)?status|"
           r"(?:phone\s+(?:ki|ka|ke)?\s*)?screen\s+(?:chal\s+rah[ia]|on|live)\s+hai\s+kya|"
           r"(?:kya\s+)?phone\s+(?:ki\s+)?screen\s+(?:dekh|watch)\s+rah[ae]\s+ho", t):
        return ("phone", ("watch_status", None, None))
    if _fm(r"(?:show |open |send )?(?:me )?(?:my |the )?phone(?: companion)? (?:link|url)|phone companion link|"
           r"phone companion|phone link", t):
        return ("phone", ("link", None, None))
    if _fm(r"phone(?: companion)?(?: server)? status|status of (?:my )?phone companion", t):
        return ("phone", ("status", None, None))
    if _fm(r"(?:stop|turn off) phone(?: companion)?(?: server)?", t):
        return ("phone", ("off", None, None))
    if _fm(r"(?:encrypted )?sync(?: status| info)?", t):
        return ("sync", ("status", None, None))
    m = _fm(r"(?:export|push)\s+(?:my\s+)?(?:encrypted\s+)?sync(?: bundle)?(?:\s+to\s+(.+?))?(?:\s+with passphrase\s+(.+))?", t)
    if not m:
        m = _fm(r"sync export(?:\s+to\s+(.+?))?(?:\s+with passphrase\s+(.+))?", t)
    if m:
        return ("sync", ("push", (m[1] or "").strip().strip("\"'") or None, (m[2] or "").strip() or None))
    m = _fm(r"(?:import|pull|restore)\s+(?:my\s+)?(?:encrypted\s+)?sync(?: bundle)?(?:\s+from\s+(.+?))?(?:\s+with passphrase\s+(.+))?", t)
    if not m:
        m = _fm(r"sync import(?:\s+from\s+(.+?))?(?:\s+with passphrase\s+(.+))?", t)
    if m:
        return ("sync", ("pull", (m[1] or "").strip().strip("\"'") or None, (m[2] or "").strip() or None))
    return None


def _parse_liveboard(t: str):
    if _fm(r"(?:open|show|view) (?:the |my )?live dashboard|live dashboard", t):
        return ("liveboard", ("open", None, None))
    if _fm(r"live dashboard status|dashboard(?: server)? status", t):
        return ("liveboard", ("status", None, None))
    if _fm(r"(?:export |make |generate |show |open |create )?(?:my )?(?:session )?report|"
           r"export session report|generate session report|session report", t):
        return ("liveboard", ("report", None, None))
    return None


def _parse_meeting2(t: str):
    m = _fm(r"start mock interview(?:\s+for\s+(.+))?", t)
    if m:
        return ("meeting2", ("mock_start", (m[1] or "software engineer").strip(), None))
    m = _fm(r"(?:my |interview )?answer\s*[:\-]\s*(.+)", t)
    if m:
        return ("meeting2", ("mock_answer", m[1], None))
    if _fm(r"(?:mock interview|interview)(?: practice)? status|next interview question|mock interview", t):
        return ("meeting2", ("mock_status", None, None))
    if _fm(r"(?:stop|end|finish) mock interview|finish interview practice", t):
        return ("meeting2", ("mock_finish", None, None))
    m = _fm(r"(?:start|begin|turn on)\s+(interview|sales|hinglish)\s+(?:mode|companion)", t)
    if m:
        return ("meeting", f"start:{m[1].lower()}")
    return None


def _parse_recorder(t: str):
    m = _fm(r"(?:record|start (?:recording|recording my))\s+(?:my |our )?(?:actions|clicks(?: and typing)?|desktop actions|desktop)"
            r"(?:\s+(?:as|called|named)\s+(.+))?", t)
    if m:
        return ("recorder", ("start", (m[1] or "recording").strip().strip("\"'"), None))
    if _fm(r"(?:stop|finish|end)\s+(?:my |the )?(?:action |desktop )?recording|stop my recording|stop action recording", t):
        return ("recorder", ("stop", None, None))
    if _fm(r"(?:list|show) (?:my )?(?:recordings|recorded actions|desktop recordings)", t):
        return ("recorder", ("list", None, None))
    m = _fm(r"(?:replay|run|play)\s+(?:the\s+)?recording\s+(?:named\s+|called\s+)?(.+)", t)
    if m:
        return ("recorder", ("replay", m[1].strip().strip("\"'"), None))
    m = _fm(r"(?:show|inspect)\s+recording\s+(.+)", t)
    if m:
        return ("recorder", ("show", m[1].strip().strip("\"'"), None))
    m = _fm(r"(?:delete|remove)\s+recording\s+(.+)", t)
    if m:
        return ("recorder", ("delete", m[1].strip().strip("\"'"), None))
    return None


def _parse_triggers(t: str):
    if _fm(r"(?:list|show)(?: my| the)? (?:event )?triggers|event triggers|my triggers", t):
        return ("triggers", ("list", None, None))
    m = _fm(r"(?:remove|delete)\s+(?:event )?trigger\s+(.+)", t)
    if m:
        return ("triggers", ("remove", m[1].strip().strip("\"'"), None))
    m = _fm(r"when (?:a |an |the )?(?:new )?(?:file|download)(?: with (?:extension |type )?([.\w]+))? downloads? do (.+)", t)
    if m:
        cond = m[1] or ""
        cond = "." + cond.lstrip(".").lower() if cond else ""
        return ("triggers", ("add", f"downloads|{cond}", m[2].strip()))
    m = _fm(r"when (?:a |an )?(?:new )?(\w+) (?:file )?downloads do (.+)", t)
    if m:
        return ("triggers", ("add", f"downloads|.{m[1].lower()}", m[2].strip()))
    m = _fm(r"when (?:the )?battery (?:drops?|falls?|goes|is) (?:below|under) (\d{1,3})\s*%? do (.+)", t)
    if m:
        return ("triggers", ("add", f"battery_below|{m[1]}", m[2].strip()))
    m = _fm(r"when (?:the )?battery (?:is )?(?:full|charged|fully charged) do (.+)", t)
    if m:
        return ("triggers", ("add", "battery_full|", m[1].strip()))
    m = _fm(r"when (?:the )?(?:wi-?fi|internet|network) (?:disconnects?|drops?) do (.+)", t)
    if m:
        return ("triggers", ("add", "wifi_disconnected|", m[1].strip()))
    m = _fm(r"when (?:the )?(?:wi-?fi|internet|network) (?:reconnects?|connects?|comes back) do (.+)", t)
    if m:
        return ("triggers", ("add", "wifi_connected|", m[1].strip()))
    m = _fm(r"when (?:the )?clipboard changes(?: and contains (.+?))? do (.+)", t)
    if m:
        return ("triggers", ("add", f"clipboard_change|{(m[1] or '').strip()}", m[2].strip()))
    m = _fm(r"when (?:the )?app (.+?) (?:opens?|launches?|starts?) do (.+)", t)
    if not m:
        m = _fm(r"when (.+?) (?:opens?|launches?|starts?) do (.+)", t)
    if m:
        return ("triggers", ("add", f"app_launch|{m[1].strip()}", m[2].strip()))
    return None


def _parse_workspaces(t: str):
    if _fm(r"(?:list|show) (?:my |the )?workspaces|my workspaces|workspaces", t):
        return ("workspaces", ("list", None, None))
    m = _fm(r"save (?:my |the )?(?:workspace|session)(?:\s+(?:as|called|named))?(?:\s+(.*))?", t)
    if m:
        return ("workspaces", ("save", (m[1] or "").strip().strip("\"'"), None))
    m = _fm(r"(?:restore|reopen|open|load)\s+(?:my |the )?workspace\s+(.+)", t)
    if m:
        return ("workspaces", ("restore", m[1].strip().strip("\"'"), None))
    if _fm(r"(?:reopen|restore|open)\s+(?:my\s+)?(?:yesterday'?s?|last|previous)\s*(?:tabs?|session|workspace)?(?:\s+and apps?)?|"
           r"reopen (?:my )?last session|restore (?:my )?last session|reopen yesterday'?s? tabs?(?: and apps?)?", t):
        return ("workspaces", ("reopen_last", None, None))
    m = _fm(r"(?:show|inspect)\s+workspace\s+(.+)", t)
    if m:
        return ("workspaces", ("show", m[1].strip().strip("\"'"), None))
    m = _fm(r"(?:delete|remove)\s+workspace\s+(.+)", t)
    if m:
        return ("workspaces", ("delete", m[1].strip().strip("\"'"), None))
    return None


def parse_dictation(raw: str):
    """Literal dictation: 'write this: <text>' / 'type this in Notepad: <text>' / 'type "<text>"'.

    Kept separate from parse() because quick.parse's text cleaner strips trailing punctuation — for dictation the
    exact words (including the final '.' / '!' / '?') must reach the app unchanged."""
    s = (raw or "").strip()
    if not s:
        return None
    s = re.sub(r"^(?:(?:hey|ok|okay)\s+)?(?:deep\s+ki\s+(?:vani|vaani)|deepu|deepoo|deep|vani|vaani)[,\s]+", "", s,
               flags=re.I)
    s = re.sub(r"^(?:can you |could you |would you |will you )?(?:please )?", "", s, flags=re.I).strip()
    low = s.lower()
    if not re.match(r"^(?:write|type|paste|enter)\b", low):
        m = _fm(r"(?:likho|likh do|type karo)\s*[:：]\s*(.+)", s)
        return ("dictate", (m[1].strip(), None)) if m and m[1].strip() else None
    # 1. target app + colon:  write this in Notepad: Hello world.
    m = _fm(r"(?:write|type|paste|enter)\s+(?:this\b\s*|the following\s+)?(?:text\s+)?(?:exactly\s*)?"
            r"(?:in|into|to)\s+(.{1,40}?)\s*[:：]\s*(.+)", s)
    if m:
        return ("dictate", (m[2].strip(), m[1].strip().strip("\"'")))
    # 2. plain colon:  write this: Hello world.
    m = _fm(r"(?:write|type|paste|enter)\s+(?:this\b\s*|the following\s+|down\s+)?(?:text\s+)?(?:exactly\s*)?"
            r"[:：]\s*(.+)", s)
    if m:
        return ("dictate", (m[1].strip(), None))
    # 3. quoted text [in app]:  write "Hello world" in Notepad
    m = _fm(r"(?:write|type|paste|enter)\s+[\"“'](.+?)[\"”'](?:\s+(?:in|into|to)\s+(.{1,40}))?", s)
    if m and m[1].strip():
        return ("dictate", (m[1].strip(), (m[2] or "").strip().strip("\"'") or None))
    return None


# ---------------- screen art: drawings + handwriting on the transparent overlay ----------------
_ART_PLACEHOLDER = {"", "this", "it", "that", "me", "us", "something", "anything", "some text", "a message", "text",
                    "the text", "words", "my text", "this text", "the following", "something nice", "this exactly",
                    "it exactly"}
_ART_COLOR_WORDS = (r"(?:red|orange|yellow|green|blue|cyan|teal|purple|violet|pink|white|black|gold|golden|magenta|"
                    r"indigo|laal|hara|neela|baingani|gulabi|safed|kala)")


def _strip_wake(raw: str) -> str:
    s = (raw or "").strip()
    s = re.sub(r"^(?:(?:hey|hi|ok|okay|arre|achha|achanak|so|now)\s+)?(?:deep\s+ki\s+(?:vani|vaani)|deepu|deepoo|deep|"
               r"vani|vaani)[,\s]+", "", s, flags=re.I)
    s = re.sub(r"^(?:can you |could you |would you |will you |please )+", "", s, flags=re.I).strip()
    return s


def _art_pos(s: str) -> str:
    try:
        from . import screenart
        return screenart.detect_position(s)
    except Exception:
        return "random"


def _art_color(s: str):
    try:
        from . import screenart
        return screenart.detect_color(s)
    except Exception:
        return None


def _clean_written_text(t: str) -> str:
    t = (t or "").strip()
    t = re.sub(r"^[\s:：,\-–—]+", "", t).strip()
    t = re.sub(r"[,;:\-–—]+$", "", t).strip() if t.endswith((",", ";", ":", "-")) else t
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"“”'‘’":
        t = t[1:-1].strip()
    return t


def _art_options(cmd: str) -> dict:
    """Optional style flags for screen notes: text size ('big', 'huge', 'small'…) and bubble background."""
    low = (cmd or "").lower()
    opts: dict = {}
    m = re.search(r"\b(?:make|write|put|set)\s+(?:it|that|this|the\s+(?:text|words?|note))\s+(?:way\s+|much\s+|a\s+bit\s+|a\s+little\s+)?"
                  r"(bigger|larger|huge|giant|smaller|tinier|tiny|small)\b", low)
    if m:
        opts["size"] = {"bigger": "large", "larger": "large", "huge": "huge", "giant": "giant", "smaller": "small",
                        "tinier": "tiny", "tiny": "tiny", "small": "small"}[m.group(1)]
    if "size" not in opts:
        m = re.search(r"\b(?:in\s+|with\s+|using\s+)?(tiny|small|big|large|huge|giant)\s+(?:text|letters|lettering|font|"
                      r"writing|size)\b", low)
        if m:
            opts["size"] = {"big": "large", "large": "large", "tiny": "tiny", "small": "small", "huge": "huge",
                            "giant": "giant"}[m.group(1)]
    m = re.search(r"\b(?:in|inside|on|with|using)\s+(?:a\s+|an\s+)?(?:(dark|black|blue|red|green|navy|white|grey|gray|"
                  r"orange|purple|pink|yellow)\s+)?(?:bubble|background|box|label)\b", low)
    if m and re.search(r"\b(?:write|text|note|words?|bubble|background|label)\b", low):
        opts["background"] = m.group(1) or True
    return opts


_NOTE_STYLE_TAIL = re.compile(
    r"\s+(?:(?:in|with)\s+(?:tiny|small|big|large|huge|giant)\s+(?:text|letters?|lettering|font|writing|size)|"
    r"(?:in|inside|on|with)\s+(?:a\s+|an\s+)?(?:(?:dark|black|blue|red|green|navy|white|grey|gray|orange|purple|pink|"
    r"yellow)\s+)?(?:bubble|background|box|label))\s*$", re.I)


def _art_plan_text(raw_text: str, raw_cmd: str = "", full: str | None = None,
                   strip_color_tail: bool = False):
    text = _clean_written_text(raw_text)
    if strip_color_tail:
        text = re.sub(rf"(?i)\s+(?:in|with)\s+{_ART_COLOR_WORDS}(?:\s+colou?r)?\s*$", "", text).strip()
    for _ in range(3):  # style words after the text ("Hello in big text", "Note in a dark bubble") are not written
        new = _NOTE_STYLE_TAIL.sub("", text).strip()
        if new == text:
            break
        text = new
    if not text or text.lower() in _ART_PLACEHOLDER:
        return None
    if len(text) > 240:
        text = text[:240]
    cmd = raw_cmd or ""
    src = full if full is not None else cmd
    opts = _art_options(src)
    data = ("write", text, _art_pos(cmd), _art_color(src))
    if opts:
        data = data + (opts,)
    return ("draw", data)


def _parse_restyle(low: str):
    colors = (r"(red|orange|yellow|green|blue|cyan|teal|purple|violet|pink|white|black|gold|golden|magenta|indigo|"
              r"laal|hara|neela|baingani|gulabi|safed|kala)")
    things = r"(?:it|that|this|the\s+(?:text|writing|note|words?|drawing|arrow|circle|thing)|my\s+(?:text|note|writing))"
    m = re.fullmatch(rf"(?:write|make|turn|change|colou?r|paint|draw)\s+{things}\s+(?:in|to|into)?\s*{colors}(?:\s+colou?r)?", low)
    if not m:
        m = re.fullmatch(rf"(?:change|make|set|turn)\s+(?:the\s+|its\s+)?(?:colou?r|text|writing)\s+(?:to|in)?\s*{colors}", low)
    if m:
        return ("restyle", m.group(1), None, None)
    m = re.fullmatch(rf"(?:add|give|put|make)\s+(?:it\s+|that\s+|the\s+(?:text|note|writing)\s+)?(?:a\s+|in\s+a\s+|with\s+a\s+)?"
                     rf"(?:(dark|black|blue|red|green|navy|white|grey|gray)\s+)?(?:bubble|background|box)(?:\s+behind\s+it)?", low)
    if m:
        return ("restyle", None, m.group(1) or True, None)
    m = re.fullmatch(rf"(?:make|write|turn|put)\s+{things}\s+(?:way\s+|much\s+|a\s+bit\s+|a\s+little\s+)?"
                     r"(bigger|larger|huge|giant|smaller|tinier|tiny|small)(?:\s+please)?", low)
    if m:
        return ("restyle", None, None, {"bigger": 1.45, "larger": 1.45, "huge": 2.0, "giant": 2.35, "smaller": 0.72,
                                        "tinier": 0.62, "tiny": 0.66, "small": 0.8}[m.group(1)])
    return None


def _parse_art_raw(raw: str):
    """'write Pancho is a real boss on the screen' / 'screen par likho: ...' / 'clear the screen' (raw, exact text)."""
    s = _strip_wake(raw)
    if not s:
        return None
    low = s.strip(" .!").lower()
    # clear the overlay
    if re.fullmatch(r"(?:please\s+)?(?:clear|erase|remove|wipe|delete)\s+(?:the\s+|my\s+|all\s+|everything\s+)?"
                    r"(?:screen(?:\s+(?:drawing|drawings|art|artwork|writing|text|doodles?))?|drawings?|art(?:work)?|"
                    r"doodles?|writing|text)(?:\s+(?:on|from)\s+(?:the\s+|my\s+)?screen)?|"
                    r"clear\s+(?:the\s+)?screen|screen\s+(?:clear|saaf\s+kar\s*do|saaf\s+karo)|"
                    r"clear\s+everything\s+on\s+(?:the\s+)?screen|clear\s+(?:my\s+)?drawing", low):
        return ("draw", ("clear", None, None, None))
    # remove just the newest note/drawing/annotation (Skydive "get rid of that")
    if re.fullmatch(r"(?:please\s+)?(?:remove|clear|erase|delete|get\s+rid\s+of|wipe|hatao|mita\s+do)\s+"
                    r"(?:that|it|this|(?:the\s+|my\s+)?(?:last|latest)\s+(?:one|note|text|writing|drawing|annotation|arrow|"
                    r"circle|pointer|highlight|thing)|(?:that|this)\s+(?:note|text|writing|drawing|annotation|arrow|circle|"
                    r"pointer|highlight)|(?:the\s+|my\s+)?(?:note|annotation|arrow|circle|pointer|highlight|drawing)\s+"
                    r"(?:from|on)\s+(?:the\s+|my\s+)?screen)(?:\s+(?:on|from)\s+(?:the\s+|my\s+)?screen)?", low):
        return ("draw", ("clear_last", None, None, None))
    rs = _parse_restyle(low)
    if rs:
        return ("draw", rs)
    # Hinglish: "screen par likho: Pancho is a real boss"
    m = _fm(r"(?:screen|screen\s+par|screen\s+pe|screen\s+mein|screen\s+me)\s*(?:par\s+|pe\s+|mein\s+|me\s+)?"
            r"(?:likho|likh\s+do|likhdo|write\s+karo|write\s+kar\s+do|type\s+karo)\s*[:：-]?\s*(.+)", s)
    if m:
        return _art_plan_text(m[1], s)
    verbs = r"(?:write|put|display|show|type|scrawl|scribble|print|draw)"
    bubble = (r"(?:(?:in|inside|with|on)\s+(?:a\s+|an\s+)?(?:(?:dark|black|blue|red|green|navy|white|grey|gray|orange|"
              r"purple|pink|yellow)\s+)?(?:bubble|background|box|label)\s*)?")
    # "write in red on the screen: TEXT" (colour named before the screen part)
    m = _fm(rf"{verbs}\s+(?:in|with)\s+{_ART_COLOR_WORDS}(?:\s+colou?r)?\s+(?:this\s+|it\s+|the\s+text\s+|some\s+text\s+|"
            rf"text\s+|the\s+words?\s+|words?\s+|the\s+following\s+|something\s+)?(?:on|across|over)\s+(?:the\s+|my\s+)?"
            rf"(?:whole\s+)?screen\s*{bubble}[:：,-]\s*(.+)", s)
    if m:
        return _art_plan_text(m[1], s)
    # "write on the screen: TEXT" / "write this on my screen: TEXT" / "write on the screen in a dark bubble: TEXT"
    m = _fm(rf"{verbs}\s+(?:this\s+|it\s+|the\s+text\s+|some\s+text\s+|text\s+|the\s+words?\s+|words?\s+|the\s+following\s+|"
            rf"something\s+)?(?:on|across|over)\s+(?:the\s+|my\s+)?(?:whole\s+)?screen\s*{bubble}[:：,-]\s*(.+)", s)
    if m:
        return _art_plan_text(m[1], s)
    m = _fm(rf"{verbs}\s+(?:this\s+|it\s+|the\s+text\s+|some\s+text\s+|text\s+|the\s+words?\s+|words?\s+|the\s+following\s+|"
            r"something\s+)?(?:on|across|over)\s+(?:the\s+|my\s+)?(?:whole\s+)?screen\s+(.+)", s)
    if m and m[1].strip().strip(".!").lower() not in ("please", "randomly", "anywhere", "now", "for me"):
        return _art_plan_text(m[1], s)
    # quoted text + screen + optional position:  write "TEXT" on the screen at the top right
    m = _fm(rf"{verbs}\s+(?:the\s+words?\s+|the\s+text\s+)?[\"“'](.+?)[\"”']\s+(?:on|across|over)\s+(?:the\s+|my\s+)?"
            r"(?:whole\s+)?screen(?:\s+(.+))?", s)
    if m:
        return _art_plan_text(m[1], m[2] or "", s)
    # TEXT on the screen (TEXT before the command; "show me X on the screen" stays a vision/screenshot request)
    m = _fm(r"(?:write|type|scrawl|scribble|print|put)\s+(.+?)\s+(?:on|across|over)\s+(?:the\s+|my\s+)?(?:whole\s+)?screen"
            r"(?:\s+(.+))?", s)
    if m:
        cand = m[1].strip()
        if cand.lower() not in _ART_PLACEHOLDER and not re.fullmatch(
                r"(?:this|it|that|the following|some text|something)(?:\s+(?:exactly|now|please|randomly))?", cand, re.I):
            return _art_plan_text(cand, m[2] or "", s, strip_color_tail=True)
    # TEXT, write it on the screen
    m = _fm(r"(.+?)[,.;:!-]*\s+(?:please\s+)?(?:write|likho|likh\s+do)\s+(?:it\s+|this\s+|that\s+)?(?:on|across|over)\s+"
            r"(?:the\s+|my\s+)?(?:whole\s+)?screen(?:\s+(.+))?", s)
    if m and m[1].strip().lower() not in _ART_PLACEHOLDER:
        return _art_plan_text(m[1], m[2] or s, s)
    # Hinglish: "Pancho is a real boss screen par likho" / "Pancho is a real boss likho screen par"
    m = _fm(r"(.+?)[,.;:!-]*\s+(?:(?:screen|screen\s+par|screen\s+pe|screen\s+mein|screen\s+me)\s+)?"
            r"(?:likho|likh\s+do|likhdo)(?:\s+(?:screen\s+(?:par|pe|mein|me)))?\s*[:：-]?\s*", s)
    if m and m[1].strip().lower() not in _ART_PLACEHOLDER:
        return _art_plan_text(m[1], s)
    return None


_DRAW_VERBS = r"(?:draw|sketch|doodle|paint|make|create|generate|do|banao|bana\s+do|bana)"
_ART_NOUNS = r"\b(?:drawing|sketch|doodle|picture|painting|art|artwork|illustration)\b"


def _parse_screen_art(t: str):
    """'make a drawing on my screen randomly', 'draw a cat on my screen', 'sketch a house'."""
    s = _strip_wake(t)
    if not s:
        return None
    low = s.lower().strip(" .!")
    if re.match(r"^(?:write|type|paste|enter|clear|erase|remove|wipe|delete)\b", low):
        return None
    m = re.match(rf"^(?:please\s+)?{_DRAW_VERBS}\s+(.*)$", s, re.I)
    if not m:
        return None
    rest = m[1].strip()
    draw_verb = bool(re.match(r"^(?:draw|sketch|doodle|paint)\b", low))
    art_noun = re.search(r"\b(?:drawing|sketch|doodle|picture|painting|art|artwork|illustration)\b", low)
    on_screen = re.search(r"\b(?:on|across|over)\s+(?:the\s+|my\s+)?(?:whole\s+)?screen\b", low)
    try:
        from . import screenart
    except Exception:
        return None
    if not (on_screen or art_noun or draw_verb):
        # "make/create/do ..." only when the whole request is just a picture name ("make a cat", "make something");
        # "create flash cards", "make a note", "make a call" belong to other commands
        if not screenart.exact_subject(rest):
            return None
    pos = _art_pos(low)
    color = _art_color(low)
    subject = rest
    subject = re.sub(r"(?i)^(?:me\s+|for\s+me\s+)?(?:a\s+|an\s+|the\s+|some\s+|one\s+)?", "", subject).strip()
    subject = re.sub(r"(?i)\b(?:on|across|over)\s+(?:the\s+|my\s+)?(?:whole\s+)?screen\b", " ", subject)
    subject = re.sub(r"(?i)\b(?:at|in|on|to)\s+(?:the\s+)?(?:top|bottom|middle|centre|center|left|right)"
                     r"(?:\s+(?:left|right|center|centre|middle|corner))?(?:\s+of\s+(?:the\s+)?screen)?\b", " ", subject)
    subject = re.sub(rf"(?i)\b(?:(?:in|with|using|of)\s+)?{_ART_COLOR_WORDS}(?:\s+colou?r)?\b", " ", subject)
    subject = re.sub(r"(?i)\b(?:randomly|anywhere|random|right now|now|please|for me|mere saath|mere sath|abhi|banao|"
                     r"bana do|khelo)\b", " ", subject)
    subject = " ".join(subject.split()).strip(" ,.-!")
    if re.fullmatch(r"(?:drawing|sketch|doodle|picture|painting|art|artwork|illustration)", subject, re.I):
        subject = "random"
    if not subject:
        subject = "random"
    try:
        key = screenart.resolve_subject(subject)
    except Exception:
        key = None
    if key is None:
        if on_screen or art_noun:
            return ("draw", ("draw", subject, pos, color))  # run() lists what Deep can draw
        return None
    return ("draw", ("draw", subject, pos, color))


# ---------------- interactive in-app games (Deep plays with the user) ----------------
_PLAY_ALIASES = [
    ("tic", r"(?:tic[\s-]*tac[\s-]*toe|tick[\s-]*tack[\s-]*toe|tic[\s-]*tac|tick[\s-]*tack|tiktaktoe|"
            r"x\s*(?:and|&|o)\s*o|x[\s-]*o|noughts?\s*(?:and|&)\s*crosses|zero[\s-]*kata|zero[\s-]*katta|zerokata|jhandi)"),
    ("connect4", r"(?:connect[\s-]*4|connect[\s-]*four|four\s+in\s+(?:a\s+)?row|4\s+in\s+(?:a\s+)?row)"),
    ("rps", r"(?:rock[\s,/-]*paper[\s,/-]*scissors?|rock[\s,/-]*paper[\s,/-]*sizzors?|stone[\s,/-]*paper[\s,/-]*scissors?|"
            r"kagaz[\s-]*pathar[\s-]*(?:kainchi|qainchi)|kagaj[\s-]*pathar[\s-]*(?:kainchi|qainchi)|"
            r"pathar[\s-]*kagaz[\s-]*(?:kainchi|qainchi))"),
    ("guess", r"(?:guess(?:ing)?\s+(?:the\s+|a\s+)?number|number\s+guess(?:ing)?(?:\s+game)?|guess\s+my\s+number|"
              r"guess\s+a\s+number)"),
    ("hangman", r"(?:hang[\s-]*man)"),
    ("memory", r"(?:(?:memory\s+(?:match(?:ing)?|game)|match\s+the\s+pairs|matching\s+pairs|memory\s+cards|memory)(?:\s+(?:match(?:ing)?|game))?)"),
]
_GAME_ALT = "|".join(f"(?P<g{i}>{pat})" for i, (_, pat) in enumerate(_PLAY_ALIASES))
_PLAY_VERB = r"(?:(?:let'?s|lets|let\s+us|can\s+we|could\s+we|can\s+you|could\s+you|would\s+you|will\s+you|i\s+want\s+to|" \
             r"i\s+wanna|i\s+would\s+like\s+to|want\s+to|shall\s+we|we\s+will|i\s+will|i'll|do\s+you\s+want\s+to)\s+)?" \
             r"(?:(?:play|start|begin|open|khelo|khelte\s+hain|khel\s+do|start\s+karo)\s+)?" \
             r"(?:a\s+game\s+of\s+|the\s+game\s+of\s+|a\s+round\s+of\s+|some\s+|a\s+)?"
_PLAY_TAIL_ITEMS = (
    r"with\s+me", r"with\s+you", r"against\s+you", r"against\s+me", r"together", r"please", r"mere\s+saath",
    r"mere\s+sath", r"khelo", r"abhi", r"right\s+now", r"now", r"for\s+me", r"game", r"easy", r"aasan", r"medium",
    r"normal", r"hard", r"perfect", r"impossible", r"you\s+start", r"you\s+go\s+first", r"you\s+begin", r"deep\s+starts",
    r"deep\s+first", r"i\s+go\s+first", r"you\s+first", r"pehle\s+tum", r"you\s+guess", r"you\s+guess\s+it", r"you\s+think",
    r"you\s+think\s+of\s+(?:a|the)\s+number", r"i\s+think\s+of\s+(?:a\s+)?number", r"best\s+of\s+\w+",
    r"first\s+to\s+\w+", r"from\s+\d+\s+to\s+\d+", r"between\s+\d+\s+and\s+\d+", r"up\s+to\s+\d+", r"upto\s+\d+",
    r"\d+\s+to\s+\d+", r"\d+\s*-\s*\d+", r"one\s+round", r"single\s+round", r"one\s+more", r"a\s+game",
    r"with\s+(?:the\s+)?(?:computer|deep|bot)", r"against\s+(?:the\s+)?(?:computer|deep|bot)",
    r"on\s+(?:the\s+|my\s+)?screen",
)
_PLAY_START_RE = re.compile(
    rf"^(?:(?:hey|ok|okay|achha|acha|come\s+on|chalo)\s+)?(?:please\s+)?{_PLAY_VERB}(?:{_GAME_ALT})"
    rf"(?P<tail>(?:\s+(?:{'|'.join(_PLAY_TAIL_ITEMS)}))*)$", re.I)
_PLAY_OPT_WORDS = {"best of three": "best of 3", "best of five": "best of 5", "best of seven": "best of 7",
                   "first to three": "first to 3", "first to five": "first to 5"}


def _parse_play(t: str):
    """'play tic tac toe', 'zero kata', 'connect four with me', 'rock paper scissors best of 5', ..."""
    s = _strip_wake(t)
    if not s:
        return None
    low = s.strip(" .!").lower()
    if re.fullmatch(r"(?:please\s+)?(?:stop|quit|exit|end|close|finish|band|bandh)\s+(?:the\s+|this\s+|my\s+)?"
                    r"(?:game|playing|khel)(?:\s+please)?|stop\s+playing|game\s+(?:stop|band(?:\s+karo)?)|"
                    r"(?:band|bandh|stop|quit)\s+(?:karo\s+|kar\s+do\s+)?(?:the\s+|this\s+|ye\s+|yeh\s+)?(?:game|khel)|"
                    r"khel\s+band(?:\s+karo)?", low):
        return ("play", ("stop", None, None))
    if re.fullmatch(r"play\s+again|rematch|restart\s+(?:the\s+)?(?:game|round)|new\s+(?:game|round)|"
                    r"one\s+more\s+(?:game|round)|phir\s+se\s+khelo|ek\s+aur\s+baar", low):
        return ("play", ("input", None, low))
    if re.fullmatch(r"(?:show|what(?:'s| is))\s+(?:the\s+)?(?:game\s+)?(?:status|score|board)|"
                    r"whose\s+turn(?:\s+is\s+it)?|how(?:'s| is)\s+the\s+game(?:\s+going)?|game\s+status", low):
        return ("play", ("status", None, None))
    m = _PLAY_START_RE.match(s.strip(" .!"))
    if not m:
        return None
    gid = None
    for i, (canon, _) in enumerate(_PLAY_ALIASES):
        if m.group(f"g{i}"):
            gid = canon
            break
    if gid is None:
        return None
    tail = (m.group("tail") or "").strip().lower()
    for k, v in _PLAY_OPT_WORDS.items():
        tail = tail.replace(k, v)
    # drop social filler that is not a game option
    tail = re.sub(r"\b(?:with\s+me|with\s+you|against\s+you|against\s+me|together|please|mere\s+saath|mere\s+sath|"
                  r"abhi|right\s+now|now|for\s+me|khelo|with\s+(?:the\s+)?(?:computer|deep|bot)|"
                  r"against\s+(?:the\s+)?(?:computer|deep|bot)|on\s+(?:the\s+|my\s+)?screen)\b", " ", tail)
    tail = " ".join(tail.split())
    return ("play", ("start", gid, tail))


def _parse_guide(t: str):
    """'point to the Save button', 'circle Download', 'underline mic', 'show me where Save is on screen'."""
    s = _strip_wake(t).strip(" .!")
    if not s or len(s) > 160:
        return None
    low = s.lower()
    wm = (re.fullmatch(r"(?:walk|guide)\s+me\s+(?:through|threw|across)\s+(.+)", s, re.I)
          or re.fullmatch(r"walkthrough\s*[:\-]?\s*(.+)", s, re.I)
          or re.fullmatch(r"(?:step[\s-]?by[\s-]?step|ek\s+ek\s+kar\s+ke)\s+(?:dikhao|batao|show\s+me|show)\s+(.+)", s, re.I))
    if wm:
        return ("draw", ("walk", wm[1], "arrow", None, None, None))
    if re.fullmatch(r"(?:next\s+step|agla\s+step|agle?\s+step|next\s+guide\s+step|walkthrough\s+next|guide\s+next)", s, re.I):
        return ("draw", ("walk_next", None, None, None, None, None))
    if re.fullmatch(r"(?:stop|end|finish|cancel|band\s+karo)\s+(?:the\s+)?(?:walkthrough|walk[\s-]?through|guide|steps|step\s+guide)", s, re.I):
        return ("draw", ("walk_stop", None, None, None, None, None))
    target, style = None, None
    m = re.fullmatch(r"(?:point|arrow)\s+(?:to|at|towards?)\s+(.+)", s, re.I)
    if m:
        target, style = m[1], "arrow"
    if target is None:
        m = re.fullmatch(r"(?:circle|ring)\s+(.+)", s, re.I)
        if m:
            target, style = m[1], "circle"
    if target is None:
        m = re.fullmatch(r"(?:put|draw|make|add)\s+(?:a\s+)?(?:circle|ring|oval)\s+(?:around|on|over)\s+(.+)", s, re.I)
        if m:
            target, style = m[1], "circle"
    if target is None:
        m = re.fullmatch(r"underline\s+(.+)", s, re.I)
        if m:
            target, style = m[1], "underline"
    if target is None:
        m = re.fullmatch(r"highlight\s+(.+)", s, re.I)
        if m:
            target, style = m[1], "highlight"
    if target is None:
        m = re.fullmatch(r"(?:show|tell)\s+me\s+where\s+(?:is\s+)?(.+?)(?:\s+is)?\s+(?:on|in)\s+(?:the\s+|my\s+)?(?:screen|page|window)", s, re.I)
        if m:
            target, style = m[1], "arrow"
    if target is None:
        m = re.fullmatch(r"where\s+is\s+(.+?)\s+(?:on|in)\s+(?:the\s+|my\s+)?(?:screen|page|window)", s, re.I)
        if m:
            target, style = m[1], "arrow"
    if target is None:
        return None
    target = re.sub(r"(?i)\s+(?:on|in)\s+(?:the\s+|my\s+)?(?:screen|display|monitor|page|window)\s*$", "", target).strip()
    target = re.sub(r"(?i)^(?:the\s+|a\s+|an\s+)", "", target).strip().strip("\"'“”‘’")
    if not target or len(target) > 80 or re.match(r"(?i)^(?:to|how|what|why)\b", target):
        return None
    return ("draw", ("annotate", target, style, None, None, None))


def _parse_session(t: str):
    """'reset your memory', 'stop watching my screen', 'watch my screen again'."""
    s = _strip_wake(t).strip(" .!").lower()
    if not s:
        return None
    if re.fullmatch(r"(?:please\s+)?(?:reset|clear|forget|wipe)\s+(?:your\s+|the\s+|our\s+)?(?:memory|conversation|chat|"
                    r"session|context)(?:\s+please)?|(?:start|begin)\s+(?:a\s+)?(?:fresh|new)\s+(?:session|conversation)|"
                    r"new\s+session|reset\s+yourself|start\s+fresh", s):
        return ("session", ("reset", None, None))
    if re.fullmatch(r"(?:please\s+)?(?:stop|pause|turn\s+off|switch\s+off|disable)\s+(?:watching|seeing|sharing|watching\s+and\s+seeing)?\s*"
                    r"(?:my\s+|the\s+)?screen(?:\s+watching|\s+sharing)?|screen\s+(?:off|paused?|privacy)|privacy\s+mode|"
                    r"stop\s+screen\s+(?:sharing|watching)|(?:stop|pause)\s+screen", s):
        return ("session", ("screen_off", None, None))
    if re.fullmatch(r"(?:please\s+)?(?:start|resume|turn\s+on|switch\s+on|enable)\s+(?:watching|seeing|sharing)?\s*"
                    r"(?:my\s+|the\s+)?screen(?:\s+watching|\s+sharing)?|watch\s+my\s+screen(?:\s+again)?|"
                    r"screen\s+(?:on|watching)|resume\s+screen\s+(?:sharing|watching)", s):
        return ("session", ("screen_on", None, None))
    return None


def _parse_budget(t: str):
    """'show my budget', 'increase daily budget by 2', 'set daily budget to 6', 'hourly budget 1.5'."""
    s = _strip_wake(t).strip(" .!?").lower()
    if not s:
        return None
    if re.fullmatch(r"(?:please\s+)?(?:remove|delete|turn\s+off|switch\s+off|disable|clear|drop|kill)\s+"
                    r"(?:all\s+|the\s+|my\s+)?(?:budgets?|spending\s+limits?|budget\s+limits?|limits?|caps?|budget\s+caps?)"
                    r"(?:\s+(?:limits?|caps?))?(?:\s+(?:completely|entirely|altogether|now|please))?|"
                    r"(?:please\s+)?(?:remove|turn\s+off|disable|clear|drop)\s+all\s+budgets?|"
                    r"(?:no|without|unlimited)\s+(?:budget|budget\s+limits?|spending\s+limits?|limits?)|"
                    r"unlimited\s+budget|remove\s+budget", s):
        return ("budget", ("off", None, None))
    if re.fullmatch(r"(?:please\s+)?(?:remove|delete|turn\s+off|switch\s+off|disable|clear|drop|no)\s+(?:my\s+|the\s+|all\s+)?"
                    r"(?:daily|day)\s+(?:budget|limit|cap)(?:\s+(?:limit|cap))?|(?:no|unlimited)\s+daily\s+(?:budget|limit)", s):
        return ("budget", ("off_day", None, None))
    if re.fullmatch(r"(?:please\s+)?(?:remove|delete|turn\s+off|switch\s+off|disable|clear|drop|no)\s+(?:my\s+|the\s+|all\s+)?"
                    r"hourly\s+(?:budget|limit|cap)(?:\s+(?:limit|cap))?|(?:no|unlimited)\s+hourly\s+(?:budget|limit)", s):
        return ("budget", ("off_hour", None, None))
    if re.fullmatch(r"(?:show|check|tell\s+me|what(?:'s| is))\s+(?:my\s+|today(?:'s)?\s+|the\s+)?(?:budget|usage|"
                    r"spending|spent|balance)(?:\s+(?:status|left|remaining|today))?|"
                    r"(?:my\s+|today(?:'s)?\s+)?(?:budget|usage)(?:\s+(?:status|left|remaining))?|"
                    r"how\s+much\s+(?:budget|money|credit|limit)?\s*(?:is\s+)?(?:left|remaining|do\s+i\s+have)|"
                    r"how\s+much\s+(?:have\s+i|did\s+i|i)\s+spent(?:\s+today)?|"
                    r"(?:voice\s+)?budget\s+(?:left|remaining|status)", s):
        return ("budget", ("status", None, None))
    num = r"\$?(\d+(?:\.\d+)?)(?:\s*(?:dollars?|usd|bucks))?"
    m = (re.fullmatch(rf"(?:please\s+)?(?:increase|raise|add|top\s*up|bump)\s+(?:my\s+|the\s+)?(?:daily|day|today(?:'s)?)\s+"
                      rf"budget(?:\s+by)?\s+{num}", s)
         or re.fullmatch(rf"(?:please\s+)?(?:increase|raise|add|top\s*up|bump)\s+(?:my\s+|the\s+)?budget(?:\s+by)?\s+{num}", s)
         or re.fullmatch(rf"(?:please\s+)?add\s+{num}\s+to\s+(?:my\s+|the\s+)?(?:daily\s+)?budget", s))
    if m:
        return ("budget", ("add_day", float(m.group(1)), None))
    m = (re.fullmatch(rf"(?:please\s+)?(?:set|change|make|put)\s+(?:my\s+|the\s+)?(?:daily|day|today(?:'s)?)\s+"
                      rf"budget(?:\s+to)?\s+{num}", s)
         or re.fullmatch(rf"(?:set|change)\s+(?:my\s+|the\s+)?budget\s+to\s+{num}", s)
         or re.fullmatch(rf"(?:daily|day)\s+budget\s*(?:=|to|:)?\s*{num}", s))
    if m:
        return ("budget", ("set_day", float(m.group(1)), None))
    m = (re.fullmatch(rf"(?:please\s+)?(?:increase|raise|add|top\s*up|bump)\s+(?:my\s+|the\s+)?hourly\s+budget"
                      rf"(?:\s+by)?\s+{num}", s)
         or re.fullmatch(rf"(?:please\s+)?add\s+{num}\s+to\s+(?:my\s+|the\s+)?hourly\s+budget", s))
    if m:
        return ("budget", ("add_hour", float(m.group(1)), None))
    m = (re.fullmatch(rf"(?:please\s+)?(?:set|change|make|put)\s+(?:my\s+|the\s+)?hourly\s+budget(?:\s+to)?\s+{num}", s)
         or re.fullmatch(rf"hourly\s+budget\s*(?:=|to|:)?\s*{num}", s))
    if m:
        return ("budget", ("set_hour", float(m.group(1)), None))
    return None


def _parse_window(t: str):
    s0 = _strip_wake(t).strip(" .!")
    hm = re.fullmatch(r"(.+?)\s+(?:window\s+|app\s+|application\s+)?(?:band\s+karo|band\s+kar\s+do|bnd\s+karo|"
                      r"close\s+karo|close\s+kar\s+do)", s0, re.I)
    if hm:
        act_raw, raw_target = "close", hm.group(1)
    else:
        hm = re.fullmatch(r"(.+?)\s+(?:window\s+|app\s+|application\s+)?(maximize\s+karo|maximise\s+karo|"
                          r"minimize\s+karo|minimise\s+karo)", s0, re.I)
        if hm:
            act_raw, raw_target = hm.group(2).split()[0].lower(), hm.group(1)
        else:
            m = _fm(r"(maximize|maximise|minimize|minimise|close)\s+(?:the\s+)?"
                    r"(?:window\s+(?:of|for|called|named)\s+|(?:app|application|window)\s+(?:called\s+|named\s+)?)?(.+)", t)
            if not m:
                return None
            act_raw, raw_target = m[1], m[2]
    action = {"maximise": "maximize", "minimise": "minimize"}.get(str(act_raw).lower(), str(act_raw).lower())
    raw_target = raw_target.strip().strip("\"'")
    special = ("this", "this window", "this app", "this application", "the window", "the app", "the active window",
               "the current window", "the app in front", "front window", "active window", "current window", "it",
               "window", "app", "")
    if raw_target.lower() in special:
        return ("window", (action, raw_target or "this window"))
    target = re.sub(r"\s+(?:window|app|application)$", "", raw_target, flags=re.I).strip()
    tl = target.lower()
    if action == "close":
        if re.match(r"^(?:tab\b|this tab|current tab|the tab|all tabs|a tab|the browser tab|this browser tab)", tl):
            return None  # handled by the local tab commands
        if re.search(r"\btasks?\b|\bjobs?\b|\bworkflow\b|\bmeeting\b|\breminders?\b", tl):
            return None
    if tl in special:
        return ("window", (action, target or "this window"))
    if len(target) > 70:
        return None
    _apps = r"(word|excel|powerpoint|outlook|chrome|edge|firefox|notepad|explorer|file explorer|calculator|calc|paint|" \
            r"code|vs code|visual studio code|opencode|open code|claude|filmora|settings|terminal|powershell|" \
            r"whatsapp|telegram|discord|slack|spotify|zoom|teams|to do|todo|store|browser|camera)"
    if _canonical_app(target) or re.search(rf"(?i)\b{_apps}\b", target) or re.search(r"(?i)\b(?:app|window|application)\b", target):
        return ("window", (action, target))
    return None


def _canonical_app(name: str):
    try:
        from .desktop import _canonical
        return _canonical(name)
    except Exception:
        return None


def parse_raw(raw: str):
    """Commands that must be recognised before quick._clean_text strips the leading 'Deep' or trailing punctuation."""
    art = _parse_art_raw(raw)
    if art:
        return art
    d = parse_dictation(raw)
    if d:
        return d
    s = (raw or "").strip()
    if _fm(r"(?:(?:hey|ok|okay)\s+)?(?:deep(?:'s)?|my)\s+settings(?:\s+(?:dialog|window|panel))?", s) or \
            _fm(r"settings\s+for\s+deep(?:\s+(?:dialog|window|panel))?", s):
        return ("deepsettings", None)
    if _fm(r"(?:(?:hey|ok|okay)\s+)?deep[,\s]+(?:open|show|launch)\s+(?:your|my)\s+(?:settings|preferences)"
           r"(?:\s+(?:dialog|window|panel))?", s):
        return ("deepsettings", None)
    return None


def _parse_polish(t: str):
    if _fm(r"(?:what(?:'s| is) open(?: right now| now| on my (?:pc|computer|laptop))?|what windows? (?:are|is) open|"
           r"which window(?: is)? (?:open|in front)|what(?:'s| is) (?:the )?(?:current|active) (?:window|app|application)|"
           r"where am i(?: right now)?|current (?:window|screen|context)|what am i (?:looking at|working on)|"
           r"kaun ?sa window khula hai|kaun sa app khula hai|screen par kya khula hai)", t):
        return ("context", None)
    if _fm(r"(?:open|show|launch|bring up|display)\s+(?:(?:the\s+)?deep(?:'s)?\s+settings|your\s+settings|"
           r"my\s+settings|settings\s+for\s+deep)(?: dialog| window| panel)?|deep\s+settings|settings\s+for\s+deep", t):
        return ("deepsettings", None)
    if _fm(r"(?:test|check)\s+(?:my\s+|the\s+)?microphone|microphone\s+(?:test|check)|mic\s+(?:test|check)", t):
        return ("mictest", None)
    if _fm(r"(?:check|look) for (?:an )?updates?|check updates?|update check", t):
        return ("updater", ("check", None, None))
    if _fm(r"download (?:the )?update|get (?:the )?update", t):
        return ("updater", ("download", None, None))
    if _fm(r"update status|updater status", t):
        return ("updater", ("status", None, None))
    if _fm(r"licen[cs]e(?: status)?|my licen[cs]e|licensing status", t):
        return ("license", ("status", None, None))
    m = _fm(r"activate (?:my )?(?:licen[cs]e|key)\s+(.+)", t)
    if m:
        return ("license", ("activate", m[1].strip(), None))
    if _fm(r"deactivate (?:my )?licen[cs]e", t):
        return ("license", ("deactivate", None, None))
    m = _fm(r"issue (?:a )?(?:local )?licen[cs]e(?: for (.+))?", t)
    if m:
        return ("license", ("issue", (m[1] or "").strip(), None))
    if _fm(r"(?:run )?(?:deep )?doctor( live| --live)?|(?:run )?(?:a )?health ?check( live)?|diagnose deep( live)?|deep health( live)?", t):
        return ("health", ("doctor_live" if "live" in t.lower() else "doctor", None))
    if _fm(r"(?:run )?(?:a |the |my |self[- ]?)?benchmark(?: now)?|self benchmark|deep benchmark", t):
        return ("health", ("benchmark", None))
    if _fm(r"benchmark (?:history|results)|show benchmark", t):
        return ("health", ("benchmark_history", None))
    if _fm(r"(?:list|show) (?:all )?(?:my )?features|feature list|features|feature settings", t):
        return ("featurelist", None)
    m = _fm(r"(?:turn on|enable|activate|switch on)\s+(?:the\s+)?(?:feature\s+)?(.+)", t)
    if m:
        fid = _find_feature(m[1])
        if fid:
            return ("features", ("set", fid, True))
    m = _fm(r"(?:turn off|disable|deactivate|switch off)\s+(?:the\s+)?(?:feature\s+)?(.+)", t)
    if m:
        fid = _find_feature(m[1])
        if fid:
            return ("features", ("set", fid, False))
    return None


def parse(t: str):
    t = (t or "").strip()
    if not t:
        return None
    for fn in (_parse_coding, _parse_meeting2, _parse_recorder, _parse_workspaces, _parse_triggers, _parse_brainproj,
               _parse_vision, _parse_window, _parse_screen_art, _parse_guide, _parse_play, _parse_session, _parse_budget,
               _parse_docs, _parse_profile, _parse_career, _parse_trust, _parse_phone_sync, _parse_liveboard,
               _parse_polish):
        try:
            plan = fn(t)
        except Exception as e:
            print(f"[commands] {fn.__name__} parse failed: {e}")
            plan = None
        if plan:
            return plan
    return None


KINDS = ("coding", "brainproj", "vision", "docs", "profile", "career", "trust", "phone", "sync", "liveboard",
         "meeting2", "recorder", "triggers", "workspaces", "updater", "license", "health", "featurelist", "features",
         "dictate", "window", "deepsettings", "mictest", "draw", "play", "session", "budget", "context")


def _mic_test_text(seconds: float = 1.5) -> str:
    """Record one short sample from the selected microphone and report whether sound is actually arriving."""
    try:
        import numpy as np
        import sounddevice as sd
        import os
        want = (os.environ.get("VANI_MIC_DEVICE") or "").strip() or None
        dev = want
        try:
            info = sd.query_devices(dev, "input") if dev else sd.query_devices(kind="input")
        except Exception:
            if dev:
                dev = None
                info = sd.query_devices(kind="input")
            else:
                raise
        name = (info or {}).get("name", dev or "system default")
        sr = 16000
        rec = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype="float32", device=dev)
        sd.wait()
        if rec is None or not getattr(rec, "size", 0):
            return f"FAILED: microphone '{name}' returned no audio."
        peak = float(np.max(np.abs(rec)))
        rms = float(np.sqrt(np.mean(rec ** 2)))
        if peak < 0.002:
            return (f"Microphone '{name}' is recording but silent (peak {peak:.4f}). Say something during the test, "
                    "check Windows microphone privacy/mute, or pick another microphone in Settings → Listening.")
        return f"Microphone works: '{name}' heard sound (peak {peak:.2f}, rms {rms:.4f})."
    except Exception as e:
        return f"FAILED: microphone test: {type(e).__name__}: {str(e)[:140]}"


# ---------------- execution ----------------
def run(plan, agent=None) -> str:
    kind, data = plan
    if kind == "coding":
        from . import coding
        action, arg, extra = (tuple(data) + (None, None))[:3]
        return coding.run(action, arg, extra, agent)
    if kind == "brainproj":
        from . import project_brain
        action, arg = data
        return project_brain.run(action, arg, agent)
    if kind == "vision":
        from . import vision
        action, arg = data
        return vision.run(action, arg, agent)
    if kind == "docs":
        from . import office
        action, arg, extra = (tuple(data) + (None, None))[:3]
        return office.run(action, arg, extra, agent)
    if kind == "profile":
        from . import profile
        action, arg, extra = data
        return profile.run(action, arg, agent, extra)
    if kind == "career":
        from . import career
        action, arg, extra = data
        return career.run(action, arg, extra, agent)
    if kind == "trust":
        from . import trust
        action, arg, extra = data
        if action == "add":
            kind_name, _, where = (arg or "").partition("|")
            r = trust.add_rule(kind_name or "site", where, extra or "never_submit")
            return f"Trust rule saved: {r['action']} on {r['kind']} '{r['match']}'."
        if action == "audit":
            return trust.run("audit", str(arg))
        return trust.run(action, arg)
    if kind == "phone":
        from . import phone
        action, arg, extra = data
        return phone.run(action, arg, extra)
    if kind == "sync":
        from . import sync
        action, arg, extra = data
        return sync.run("push" if action == "push" else "pull", arg, extra)
    if kind == "liveboard":
        from . import live
        action, arg, extra = data
        return live.run(action, arg, extra)
    if kind == "meeting2":
        from . import meeting2
        action, arg, extra = data
        return meeting2.run(action, arg, extra, agent)
    if kind == "recorder":
        from . import recorder
        action, arg, extra = data
        return recorder.run(action, arg, extra, agent)
    if kind == "triggers":
        from . import triggers
        action, arg, extra = data
        return triggers.run(action, arg, extra, agent)
    if kind == "workspaces":
        from . import workspaces
        action, arg, extra = data
        return workspaces.run(action, arg, extra, agent)
    if kind == "updater":
        from . import updater
        action, arg, extra = data
        return updater.run(action, arg, extra)
    if kind == "license":
        from . import license as lic
        action, arg, extra = data
        return lic.run(action, arg, extra)
    if kind == "health":
        from . import health
        action, arg = (tuple(data) + (None, None))[:2]
        return health.run(action, arg)
    if kind == "featurelist":
        return features.summary_text()
    if kind == "context":
        from . import context
        return context.current_context(getattr(agent, "browser", None) if agent is not None else None)
    if kind == "dictate":
        from . import desktop
        text, app = data
        return desktop.type_text_now(text, app=app)
    if kind == "window":
        from . import desktop
        action, target = data
        if action == "close":
            cleaned = re.sub(r"(?i)\s+(?:both|please|too|also)\s*[.!]*$", "", target or "").strip()
            parts = [p.strip() for p in re.split(r"(?i)\s+and\s+|,\s*", cleaned) if p.strip()]
            targets = parts if len(parts) > 1 else [target]
            infos = []
            for t in targets:
                info, why = desktop._resolve_target(t)
                if not info:
                    return f"FAILED: {why}"
                infos.append((t, info))
            confirm = getattr(agent, "confirm", None) if agent is not None else None
            if callable(confirm):
                label = " and ".join(i.title[:40] for _, i in infos)
                if not confirm(f"Close {label}?"):
                    return f"Cancelled. {label} was not closed."
            if len(targets) == 1:
                return desktop.window_command("close", targets[0])
            return " ".join(desktop.window_command("close", t) for t in targets)
        return desktop.window_command(action, target)
    if kind == "deepsettings":
        from . import settings
        ok = settings.signal_open_settings()
        if ok:
            return "Opening Deep settings."
        try:
            import subprocess, sys
            from pathlib import Path
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else sys.executable)
            subprocess.Popen([exe, "-m", "vani", "--settings"], cwd=str(settings.ROOT),
                             creationflags=0x08000000)
            return "Opening Deep settings."
        except Exception as e:
            return f"I couldn't open Deep settings: {str(e)[:120]}"
    if kind == "mictest":
        return _mic_test_text()
    if kind == "draw":
        from . import screenart
        parts = tuple(data)
        action = parts[0] if parts else None
        a = parts[1] if len(parts) > 1 else None
        b = parts[2] if len(parts) > 2 else None
        c = parts[3] if len(parts) > 3 else None
        opts = parts[4] if len(parts) > 4 and isinstance(parts[4], dict) else {}
        if action == "clear":
            if screenart.clear():
                return "Cleared the screen."
            return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
        if action == "clear_last":
            if screenart.clear_last():
                return "Removed the last note from the screen."
            if screenart.sink_configured():
                return "There is nothing on the screen to remove."
            return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
        if action == "restyle":
            if not screenart.sink_configured():
                return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
            if not screenart.has_scenes():
                return "There is nothing on the screen to change yet."
            if screenart.restyle_last(color=a, background=b, scale=c):
                bits = []
                if a:
                    bits.append(f"colour {str(a).lower()}")
                if b:
                    bits.append("background bubble")
                if c:
                    bits.append("bigger" if float(c) > 1 else "smaller")
                return "Updated the screen note" + (f" ({', '.join(bits)})" if bits else "") + "."
            return "FAILED: could not update the screen note."
        if action in ("walk", "walk_next", "walk_stop"):
            from . import guide
            if not screenart.sink_configured():
                return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
            if action == "walk":
                return guide.walkthrough(a, style=str(b or "arrow"))["message"]
            if action == "walk_next":
                return guide.next_step()["message"]
            return guide.stop_walkthrough()["message"]
        if action == "annotate":
            from . import guide
            target = str(a or "").strip()
            style = guide.normalize_style(b or "arrow")
            label = str(c or "").strip()
            if not screenart.sink_configured():
                return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
            res = guide.annotate(target, style=style, label=label)
            return res["message"]
        if action == "write":
            text = str(a or "").strip()
            if not text:
                return "What should I write on the screen?"
            if len(text) > screenart.MAX_TEXT:
                return f"That text is too long to write on screen (limit {screenart.MAX_TEXT} characters)."
            scene = screenart.plan_text(text, position=b or "random", color=c, size=opts.get("size"),
                                        background=opts.get("background"), stay=opts.get("stay", True))
            if not scene:
                return "FAILED: I could not plan that writing."
            if screenart.request_scene(scene):
                return f'Wrote "{text[:80]}" on the screen.'
            return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
        if action == "draw":
            subject = str(a or "random")
            scene = screenart.plan_drawing(subject, position=b or "random", color=c, stay=opts.get("stay", True))
            if not scene:
                return (f"I can't draw '{subject[:40]}' yet. I can draw: {screenart.subjects_text()} — "
                        f"or say 'draw something random'.")
            if screenart.request_scene(scene):
                return f"Drew {scene.get('title', 'a drawing')} on the screen."
            return "FAILED: the screen overlay is not available (is the Deep tray app running?)."
        return "FAILED: unknown drawing action."
    if kind == "session":
        from . import session
        action, arg = (tuple(data) + (None, None))[:2]
        return session.run(str(action or ""), arg)
    if kind == "budget":
        from . import usage
        action, arg = (tuple(data) + (None, None))[:2]
        return usage.run(str(action or ""), arg)
    if kind == "play":
        from . import gamehub
        action, game, extra = (tuple(data) + (None, None))[:3]
        if action == "start":
            return gamehub.HUB.start(str(game or ""), str(extra or ""))
        if action == "stop":
            return gamehub.HUB.stop()
        if action == "status":
            return gamehub.HUB.status_text()
        if action == "input":
            res = gamehub.HUB.input(str(game or ""))
            return res if res is not None else "No game is running."
        return "FAILED: unknown game action."
    if kind == "features":
        action, fid, value = data
        features.set_feature(fid, bool(value))
        return (f"Feature '{features.BY_ID[fid].label}' is now {'ON' if value else 'OFF'} "
                "(saved to .env; new actions use it immediately).")
    return "I don't know that command."
