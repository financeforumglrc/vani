"""Explicit local commands. No AI, no guessed destination, no page-supplied instructions.

These cover the most common everyday requests (open sites, search, open Windows apps, time/date,
copy-paste between tabs, tab navigation, games) so they cost zero model tokens and finish in under a second.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from urllib.parse import quote_plus, urlsplit

from . import launch, llm_util
from .watchers import WEEKDAYS, parse_time_phrase

SITES = {
    "youtube": "youtube.com", "you tube": "youtube.com", "yt": "youtube.com",
    "google": "google.com",
    "gmail": "mail.google.com", "google drive": "drive.google.com", "drive": "drive.google.com",
    "google docs": "docs.google.com", "docs": "docs.google.com",
    "google sheets": "sheets.google.com", "sheets": "sheets.google.com",
    "github": "github.com", "git hub": "github.com",
    "wikipedia": "wikipedia.org", "linkedin": "linkedin.com",
    "whatsapp": "web.whatsapp.com", "whatsapp web": "web.whatsapp.com",
    "amazon": "amazon.in", "amazon india": "amazon.in", "amazon.in": "amazon.in", "amazon.com": "amazon.com",
    "flipkart": "flipkart.com", "flip kart": "flipkart.com",
    "reddit": "reddit.com", "chatgpt": "chatgpt.com", "chat gpt": "chatgpt.com",
    "open code": "opencode.ai", "opencode": "opencode.ai",
    "maps": "maps.google.com", "google maps": "maps.google.com",
    "instagram": "instagram.com", "insta": "instagram.com",
    "facebook": "facebook.com", "fb": "facebook.com", "twitter": "x.com", "x": "x.com",
    "netflix": "netflix.com", "spotify": "open.spotify.com", "spotify web": "open.spotify.com",
    "stackoverflow": "stackoverflow.com", "stack overflow": "stackoverflow.com",
    "myntra": "myntra.com", "paytm": "paytm.com", "irctc": "irctc.co.in",
    "quora": "quora.com", "medium": "medium.com", "telegram": "web.telegram.org",
    "outlook": "outlook.live.com", "teams": "teams.microsoft.com", "microsoft teams": "teams.microsoft.com",
    "zoom": "zoom.us", "canva": "canva.com", "notion": "notion.so",
    # 0.40.0/0.41.0 Desktop Upgrade: saved local launch aliases (service registry in vani/deskflow.py)
    "arena": "lmarena.ai", "lm arena": "lmarena.ai", "lmarena": "lmarena.ai", "lmarena.ai": "lmarena.ai",
    "elemarina": "lmarena.ai", "llm arena": "lmarena.ai",
    "claude": "claude.ai", "qwen": "chat.qwen.ai", "deepseek": "chat.deepseek.com",
    "stealthwriter": "stealthwriter.ai",
}

# engine name -> (label, search URL prefix)
SEARCH = {
    "google": ("Google", "https://www.google.com/search?q="),
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query="),
    "you tube": ("YouTube", "https://www.youtube.com/results?search_query="),
    "yt": ("YouTube", "https://www.youtube.com/results?search_query="),
    "amazon": ("Amazon", "https://www.amazon.in/s?k="),
    "amazon india": ("Amazon", "https://www.amazon.in/s?k="),
    "amazon.in": ("Amazon", "https://www.amazon.in/s?k="),
    "amazon.com": ("Amazon", "https://www.amazon.com/s?k="),
    "flipkart": ("Flipkart", "https://www.flipkart.com/search?q="),
    "github": ("GitHub", "https://github.com/search?q="),
    "wikipedia": ("Wikipedia", "https://en.wikipedia.org/w/index.php?search="),
    "google maps": ("Google Maps", "https://www.google.com/maps/search/?api=1&query="),
    "maps": ("Google Maps", "https://www.google.com/maps/search/?api=1&query="),
}
_DOMAIN_ENGINE = {
    "google.com": "google", "youtube.com": "youtube", "amazon.in": "amazon", "amazon.com": "amazon.com",
    "flipkart.com": "flipkart", "github.com": "github", "wikipedia.org": "wikipedia", "maps.google.com": "google maps",
}

DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}")
_ENGINE_TAIL = "|".join(re.escape(k).replace(r"\ ", r"\s+") for k in sorted(set(SEARCH) | set(_DOMAIN_ENGINE), key=len, reverse=True))
NUMBER = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
NUMBER.update({"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6,
               "saat": 7, "aath": 8, "nau": 9, "das": 10})
KEYS = {"up": "arrowup", "down": "arrowdown", "left": "arrowleft", "right": "arrowright",
        "space": "space", "jump": "space", "enter": "enter", "return": "enter", **{x: x for x in "wasd"}}
FOCUS = threading.RLock()


def _tabnum(tok: str) -> int | None:
    tok = (tok or "").lower()
    if tok in NUMBER:
        return NUMBER[tok]
    if tok.isdigit():
        n = int(tok)
        return n if 1 <= n <= 99 else None
    return None


def _engine(name: str) -> str | None:
    n = " ".join((name or "").lower().strip(" .").split())
    n = re.sub(r"^https?://", "", n).split("/")[0]
    if n in SEARCH:
        return n
    if n in SITES:
        dom = SITES[n]
        if dom in _DOMAIN_ENGINE:
            return _DOMAIN_ENGINE[dom]
        return None
    if n.startswith("www."):
        return _engine(n[4:])
    if n in _DOMAIN_ENGINE:
        return _DOMAIN_ENGINE[n]
    return None


def _search(engine_key: str, query: str):
    query = query.strip(" .?!,।\"'")
    if not query:
        return None
    if len(query) > 200:
        return ("invalid", "That search is too long. Keep it under 200 characters.")
    label, prefix = SEARCH[engine_key]
    return ("search", (label, prefix + quote_plus(query), query))


def _parse_search(s: str):
    # "open youtube and search for laptops"
    m = re.fullmatch(r"(?:open|go to|launch|visit) (.+?) (?:and|then) (?:search|find|look up|look for|google)(?: for)? (.+)", s)
    if m and _engine(m[1]):
        plan = _search(_engine(m[1]), m[2])
        if plan:
            return plan
    # "search for laptops on Google", "find shoes on flipkart", "look up X in wikipedia"
    m = re.fullmatch(r"(?:search|look up|look for|find)(?: for)? (.+?) (?:on|in|using) (" + _ENGINE_TAIL + r")", s)
    if m and _engine(m[2]):
        plan = _search(_engine(m[2]), m[1])
        if plan:
            return plan
    # "search youtube for laptops", "search on flipkart for shoes"
    m = re.fullmatch(r"(?:search|look up|look for|find) (?:on |in |using )?(" + _ENGINE_TAIL + r") for (.+)", s)
    if m and _engine(m[1]):
        plan = _search(_engine(m[1]), m[2])
        if plan:
            return plan
    # "play lofi songs on youtube", "watch cricket highlights on youtube"
    m = re.fullmatch(r"(?:play|watch) (.+?) (?:on|in) (youtube|you\s+tube|yt)", s)
    if m:
        plan = _search("youtube", m[1])
        if plan:
            return plan
    # 0.21.0 Hinglish: "YouTube kholo aur lofi chalao", "YouTube par lofi songs chalao"
    m = re.fullmatch(r"(?:youtube|you\s*tube|yt)\s+(?:kholo|khol\s+do|open\s+karo)\s+(?:aur|and|then)\s+(.+?)\s+"
                     r"(?:chalao|chala\s+do|play\s+karo|bajao|baja\s+do|search\s+karo)", s)
    if m:
        plan = _search("youtube", m[1])
        if plan:
            return plan
    m = re.fullmatch(r"(?:youtube|you\s*tube|yt)\s+(?:par|pe|me|mein)\s+(.+?)\s+"
                     r"(?:chalao|chala\s+do|play\s+karo|bajao|baja\s+do|search\s+karo)", s)
    if m:
        plan = _search("youtube", m[1])
        if plan:
            return plan
    # "google laptops"
    m = re.fullmatch(r"google (.+)", s)
    if m:
        plan = _search("google", m[1])
        if plan:
            return plan
    # "search for laptops", "look up opencode"
    m = re.fullmatch(r"(?:search|look up|look for)(?: for)? (.+)", s)
    if m:
        plan = _search("google", m[1])
        if plan:
            return plan
    return None


def _local_answer(s: str):
    if re.fullmatch(r"(?:what(?:'s| is)? (?:the )?time(?: is it| now)?|what time is it|tell me (?:the )?time|"
                    r"current time|time now|time kya hai|time kya hua|abhi time kya hai|kitna baja hai|kitne baje hain|"
                    r"abhi kitne baje hain|samay kya hai|abhi kitna time hai|time kya chal raha hai)", s):
        now = datetime.now()
        return ("answer", f"It's {now.strftime('%I:%M %p').lstrip('0')}.")
    if re.fullmatch(r"(?:what(?:'s| is)? (?:today'?s |the )?date(?: today)?|what date is (?:it|today)|today'?s date|"
                    r"tell me (?:today'?s |the )?date|what day is (?:it|today)|aaj ki tareekh|aaj kya din hai|aaj kaun sa din hai|"
                    r"aaj kaun si tareekh hai|aaj date kya hai)", s):
        now = datetime.now()
        return ("answer", f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}.")
    return None


def _parse_transfer(s: str):
    # "copy [selected text|page] from tab 1 [and] [paste] [it] into tab 2", "copy tab 1 to tab 2"
    m = re.fullmatch(r"copy (?:the )?(?:(selected text|selection|text|page|all text|this) )?(?:from )?tab (\w+)"
                     r"(?: (?:and|then))? (?:paste )?(?:it )?(?:in(?:to)?|to) (?:tab )?(\w+)", s)
    if m:
        mode, src_s, dst_s = m.groups()
        src, dst = _tabnum(src_s), _tabnum(dst_s)
        if src is None or dst is None:
            return ("invalid", "Use tab numbers starting at 1, for example: copy page from tab 1 to tab 2.")
        if src == dst:
            return ("invalid", "Choose two different tab numbers, starting at 1.")
        return ("transfer", (mode in ("page", "all text", "text"), src, dst))
    # "copy [this|the selected text] and paste [it] into tab 2" (source = the tab you are looking at)
    m = re.fullmatch(r"copy (?:the )?(?:(selected text|selection|text|page|all text|this) )?(?:and )?"
                     r"(?:paste|put|insert)(?: it)? (?:in(?:to)?|to) (?:tab )?(\w+)", s)
    if m:
        mode, dst_s = m.groups()
        dst = _tabnum(dst_s)
        if dst is None:
            return ("invalid", "Say which tab to paste into, for example: copy this and paste into tab 2.")
        return ("transfer", (mode in ("page", "all text", "text"), None, dst))
    return None


def instant_site(text: str) -> str:
    """Only one complete, named site. No arbitrary links, searches or partial clauses."""
    s = " ".join(text.casefold().strip(" \t\n.,!?।").split())
    s = re.sub(r"^(?:please |can you |could you )", "", s).removesuffix(" please")
    if s == "openyoutube":  # Whisper occasionally joins the words
        return "open youtube"
    m = re.fullmatch(r"(?:open|visit|launch|go to|ओपन) (.+)", s)
    if not m:
        m = re.fullmatch(r"(.+?) (?:kholo|khol do|open karo|खोलो|खोल दो|ओपन करो)", s)
    if not m:
        return ""
    name = {"यूट्यूब": "youtube", "यू ट्यूब": "youtube", "गूगल": "google",
            "जीमेल": "gmail"}.get(m[1], m[1])
    return "open " + name if name in SITES else ""


def _site_urls(s: str):
    m = re.fullmatch(r"(?:open|visit|go to|launch) (.+?)(?: in chrome)?", s)
    if not m:
        m = re.fullmatch(r"(.+?) (?:kholo|खोलो|open karo)", s)
    if not m:
        return None
    names = re.split(r"\s*(?:,|\band\b|\baur\b)\s*", m[1])
    urls = []
    for name in names:
        name = name.strip()
        name = re.sub(r"^(?:open |https?://|www\.|the website |my website |website |mera |meri )", "", name).rstrip("/")
        name = re.sub(r" (?:dot|डॉट) ", ".", name)
        host, sep, path = name.partition("/")
        host = SITES.get(host.strip(), host.strip())
        if not DOMAIN.fullmatch(host) or len(host) > 253:
            return None
        if sep and path:
            if not re.fullmatch(r"[A-Za-z0-9\-._~/?=&%#+]+", path):
                return None
            urls.append(f"https://{host}/{path}")
        else:
            urls.append(f"https://{host}/")
    if 1 <= len(urls) <= 6:
        return list(dict.fromkeys(urls))
    return None


def _clean_text(text: str) -> str:
    t = " ".join((text or "").strip().strip(" \n.,!?।").split())
    t = re.sub(r"^(?:(?:hey|ok|okay)\s+)?(?:deep\s+ki\s+(?:vani|vaani)|deepu|deepoo|deep|vani|vaani)[,\s]+", "", t, flags=re.I)
    t = re.sub(r"^(?:can you |could you |would you |will you )?(?:please )?", "", t, flags=re.I)
    return re.sub(r"\s+please$", "", t, flags=re.I)


# ---------------- smart selection actions ----------------
def _parse_selection(s: str):
    if re.fullmatch(r"(?:fix|correct|proofread) (?:this|it|my text|the text|this text|the selection|selected text|"
                    r"my grammar|the grammar)|grammar check|check (?:the |my )?grammar|spelling check", s):
        return "fix"
    m = re.fullmatch(r"(?:translate|convert) (?:(?:this|it|this text|the text|the selection|selected text) )?(?:in)?to (english|hindi)", s)
    if m:
        return "translate_english" if m[1] == "english" else "translate_hindi"
    if re.fullmatch(r"(?:translate|convert) (?:this|it|this text|the text|the selection|selected text)", s):
        return "translate_english"
    m = re.fullmatch(r"(?:is|ise|isko|isako|this|it) (?:ko )?(english|hindi) (?:mein|me) (?:translate|convert) (?:karo|kar do|kro)", s)
    if m:
        return "translate_english" if m[1] == "english" else "translate_hindi"
    m = re.fullmatch(r"(english|hindi) (?:mein|me) (?:translate|convert) (?:karo|kar do|kro)", s)
    if m:
        return "translate_english" if m[1] == "english" else "translate_hindi"
    if re.fullmatch(r"(?:make (?:this|it|the text|this text) )?(?:more )?polite|rewrite (?:this|it) (?:more )?politely|polite karo", s):
        return "polite"
    if re.fullmatch(r"make (?:this|it|the text|this text) (?:shorter|more concise)|shorten (?:this|it|this text|the text|the selection|selected text)|chhota karo", s):
        return "shorten"
    if re.fullmatch(r"make (?:this|it|the text|this text) (?:more )?professional|rewrite (?:this|it) (?:more )?professionally|professional karo", s):
        return "professional"
    if re.fullmatch(r"make (?:this|it|the text|this text) (?:more )?friendly|rewrite (?:this|it) in a (?:more )?friendly (?:tone|way)|friendly bana do", s):
        return "friendly"
    if re.fullmatch(r"(?:turn|convert|change|make) (?:this|it|the text|this text) (?:in)?to bullet(?:s| points)?|"
                    r"(?:make|write) (?:this )?(?:as )?bullet points?|bullet points banao", s):
        return "bullets"
    if re.fullmatch(r"(?:write|draft|compose) (?:a |an )?(?:short )?reply(?: to (?:this|it))?|reply to (?:this|it)|"
                    r"(?:this|it) ka reply (?:likho|banao)", s):
        return "reply"
    if re.fullmatch(r"summari[sz]e (?:this text|the text|the selection|selected text|this selection)|summary of (?:this text|the selection)", s):
        return "summarize"
    if re.fullmatch(r"explain (?:this text|the text|the selection|selected text|this selection)(?: simply| in simple words)?", s):
        return "explain"
    return None


# ---------------- recorded workflows ----------------
def _parse_workflow(t: str):
    m = re.fullmatch(r"(?:learn|record) (?:this|it)(?: as| for)? (?:a |the |my )?(?:workflow |macro )?(.+)", t, re.I)
    if not m:
        m = re.fullmatch(r"start (?:learning|recording)(?: (?:a |the )?(?:workflow |macro )?)?(?:as |for |called |named )?(.+)", t, re.I)
    if m:
        name = m[1].strip()
        if not name or name.lower() in ("this", "it"):
            return "invalid", "Give the workflow a name, for example: learn this as results check."
        return "workflow", ("start", name, None)
    if re.fullmatch(r"(?:learn|record) (?:this|it)|start (?:learning|recording)|start (?:a )?(?:workflow|macro)", t, re.I):
        return "invalid", "Give the workflow a name, for example: learn this as results check."
    m = re.fullmatch(r"(?:stop|save|finish|end) (?:learning|recording)(?: as (.+))?", t, re.I)
    if m:
        return "workflow", ("stop", m[1], None)
    if re.fullmatch(r"(?:cancel|discard) (?:learning|recording)", t, re.I):
        return "workflow", ("cancel", None, None)
    if re.fullmatch(r"(?:list|show) (?:my |the )?(?:workflows|macros|recorded workflows)", t, re.I):
        return "workflow", ("list", None, None)
    m = re.fullmatch(r"(?:delete|remove|forget) (?:the )?(?:workflow|macro) (.+)", t, re.I)
    if m:
        return "workflow", ("delete", m[1], None)
    m = re.fullmatch(r"(?:run|replay) (?:the )?(?:workflow|macro) (.+)", t, re.I)
    if m:
        return "workflow", ("run", m[1], None)
    m = re.fullmatch(r"(?:run|replay) my (.+?) (?:workflow|macro)", t, re.I)
    if m:
        return "workflow", ("run", m[1], None)
    return None


# ---------------- Watch & Act, reminders, routines ----------------
def _cli_time_ampm(text: str) -> str:
    return (text or "").lower().replace(".", "").strip()


def _parse_watch(t: str):
    m = re.fullmatch(r"watch (?:this|the|my) (?:page|tab) for (?:the )?(?:text )?[\"']?(.+?)[\"']?(?: and (?:tell|notify|alert) me(?: when)?)?", t, re.I)
    if m:
        return "watch", ("text", m[1].strip(), None)
    m = re.fullmatch(r"(?:tell|notify|alert) me when (?:it|(?:this|the) (?:page|tab)) (?:shows?|contains?|says?) [\"']?(.+?)[\"']?", t, re.I)
    if m:
        return "watch", ("text", m[1].strip(), None)
    m = re.fullmatch(r"watch (?:this|the|my) (?:page|tab) and (?:tell|notify|alert) me when (.+)", t, re.I)
    if not m:
        m = re.fullmatch(r"(?:tell|notify|alert) me when (.+?) (?:on|in) (?:this|the) (?:page|tab)", t, re.I)
    if m:
        return "watch", ("page_ai", m[1].strip(), None)
    if re.fullmatch(r"(?:list|show) (?:my |the )?(?:watchers|routines|reminders|watches|alerts|schedules)|what are you watching", t, re.I):
        return "watch", ("list", None, None)
    m = re.fullmatch(r"(?:stop|clear|cancel) (?:all )?(watching|watchers|watches|alerts|routines|reminders)", t, re.I)
    if m:
        word = m[1].lower()
        return "watch", ("clear", "watchers" if word in ("watching", "watchers", "watches", "alerts") else word, None)
    m = re.fullmatch(r"(?:stop|cancel|delete|remove) (watcher|watch|routine|reminder|alert) #?(\d+)", t, re.I)
    if m:
        kinds = {"watcher": "watchers", "watch": "watchers", "alert": "watchers", "routine": "routines", "reminder": "reminders"}
        return "watch", ("remove", m[2], kinds[m[1].lower()])
    m = re.fullmatch(r"every (day|morning|evening|night|monday|tuesday|wednesday|thursday|friday|saturday|sunday) at "
                     r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)? (.+)", t, re.I)
    if m:
        qual = m[1].lower()
        hhmm = parse_time_phrase(m[2], m[3], m[4], qual)
        cmd = m[5].strip()
        if not hhmm or not cmd:
            return "invalid", "Use a time like: every day at 9 am open my college portal."
        days = [WEEKDAYS[qual]] if qual in WEEKDAYS else None
        return "watch", ("routine", hhmm, (cmd, days, cmd[:50]))
    m = re.fullmatch(r"remind me in (\d+)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?) (?:to |about |that )?(.+)", t, re.I)
    if m:
        n, unit, text = int(m[1]), m[2].lower(), m[3].strip()
        mult = 1 if unit.startswith("sec") else 60 if unit.startswith("min") else 3600
        if n <= 0 or n * mult > 86400 * 365:
            return "invalid", "Give a reminder time between 1 second and 1 year."
        return "watch", ("remind_in", n * mult, text)
    m = re.fullmatch(r"remind me at (\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)? (?:to |about |that )?(.+)", t, re.I)
    if m:
        hhmm = parse_time_phrase(m[1], m[2], _cli_time_ampm(m[3]))
        if not hhmm:
            return "invalid", "Use a time like: remind me at 4:30 pm to submit the form."
        return "watch", ("remind_at", hhmm, m[4].strip())
    return None


WATCHER_WRITER_PROMPT = (
    "You write ONE read-only JavaScript expression for a page watcher. It runs in the page every 30 seconds and "
    "must evaluate to true exactly when the user's condition is met. Use ONE expression only: no const/let/var, "
    "no semicolons, no assignments, no statements, no newlines. Pure reads only: document.body.innerText, "
    "document.querySelector/querySelectorAll, textContent, innerText, getAttribute, .match(), .includes(), "
    "Number(), parseFloat(), optional chaining, comparison and logical operators. Arrow functions inside array "
    "methods like .find(x => ...) are allowed. Never click, type, submit, fetch, navigate, read cookies/storage "
    "or change the page. Base selectors on the page content given. Return ONLY JSON: "
    '{"description": "short condition description", "expr": "the JavaScript expression"}.')


# ---------------- Study mode ----------------
def _parse_study(t: str):
    if re.fullmatch(r"open (?:my |the )?(?:latest |last |study )?notes|open latest notes", t, re.I):
        return "study", ("open_latest", None)
    if re.fullmatch(r"(?:(?:make|create|generate|take|write) )?(?:study |lecture |class )?notes(?: (?:from|of|on))?"
                    r"(?: (?:this|the) (?:page|video|lecture|article|tab|topic))?|notes banao|study notes", t, re.I):
        return "study", ("notes", None)
    if re.fullmatch(r"(?:make|create|generate) (?:flash ?cards?|flashcards)(?: (?:from|of|on))?"
                    r"(?: (?:this|the) (?:page|video|lecture|article|tab))?|(?:flashcards?|flash cards?) banao", t, re.I):
        return "study", ("flashcards", None)
    if re.fullmatch(r"quiz me(?: (?:on|from|about))?(?: (?:this|the) (?:page|video|lecture|article|tab|topic))?|"
                    r"(?:make|create|start|generate) (?:a )?quiz(?: (?:from|on|about))?(?: (?:this|the) (?:page|video|lecture|article|tab))?|"
                    r"quiz banao", t, re.I):
        return "study", ("quiz", None)
    m = re.fullmatch(r"(?:find|locate) (?:the )?(?:part|section|moment|timestamp|topic) (?:about|on|where) (.+?)"
                     r"(?: in (?:this|the) (?:video|lecture|page|tab))?", t, re.I)
    if not m:
        m = re.fullmatch(r"where (?:does|do) (?:it|this|the (?:video|lecture|page|teacher|speaker)) (?:talk|mention|discuss)(?:es)? "
                         r"(?:about )?(.+?)(?: in (?:this|the) (?:video|lecture|page))?", t, re.I)
    if not m:
        m = re.fullmatch(r"find (.+?) in (?:this|the) (?:video|lecture|page|tab)", t, re.I)
    if m:
        return "study", ("find", m[1].strip())
    if re.fullmatch(r"explain (?:this|it)(?: simply| in simple words| like i'?m 10| like i am 10)|"
                    r"explain (?:this|the) (?:page|video|lecture|topic)(?: simply| in simple words| like i'?m 10| like i am 10)?", t, re.I):
        return "study", ("explain", None)
    return None


# ---------------- Meeting & Lecture Companion ----------------
def _parse_meeting(t: str):
    if re.fullmatch(r"(?:start|begin|turn on) (?:the )?(?:meeting|lecture)(?: mode| companion| notes| assistant)?|"
                    r"(?:meeting|lecture) mode on|meeting companion", t, re.I):
        return "meeting", "start"
    if re.fullmatch(r"(?:stop|end|finish|turn off|exit) (?:the )?(?:meeting|lecture)(?: mode| companion| notes)?|"
                    r"(?:meeting|lecture) mode off", t, re.I):
        return "meeting", "stop"
    if re.fullmatch(r"(?:open|show) (?:me )?(?:my |the )?(?:latest |last )?meeting notes?", t, re.I):
        return "meeting", "open_latest"
    if re.fullmatch(r"meeting (?:mode )?status|is meeting mode on", t, re.I):
        return "meeting", "status"
    return None


# ---------------- Deep Second Brain ----------------
def _parse_brain(t: str):
    if re.fullmatch(r"(?:re)?(?:index|update|build|refresh|scan) (?:my )?(?:second brain|brain|files|documents|memory index|everything)|"
                    r"(?:index|scan) (?:my )?(?:files|documents|notes)|second brain index", t, re.I):
        return "brain", ("index", None)
    if re.fullmatch(r"(?:what(?:'s| is) in (?:my )?second brain|second brain (?:status|stats)|brain stats)", t, re.I):
        return "brain", ("stats", None)
    # attach sources by voice: GitHub repo / PDF / refresh web sources
    m = re.fullmatch(r"(?:add|attach|index|save|import) (?:the )?(?:github )?(?:repo|repository) "
                     r"(?:called |named )?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?: (?:to|in|into) "
                     r"(?:my |the |your )?(?:second )?brain| to brain)?", t, re.I)
    if m:
        return "brain", ("add_github", m[1])
    if re.fullmatch(r"(?:add|attach|index|save|import) (?:this |the |current )?(?:github )?(?:repo|repository)"
                    r"(?: (?:to|in|into) (?:my |the |your )?(?:second )?brain| to brain)?", t, re.I):
        return "brain", ("add_github", "__current__")
    m = re.fullmatch(r"(?:add|attach|index|save|import) (?:the )?(?:pdf|file) (.+?)(?: (?:to|in|into) "
                     r"(?:my |the |your )?(?:second )?brain| to brain)?", t, re.I)
    if m and m[1].strip().lower().strip('"').endswith(".pdf"):
        return "brain", ("add_pdf", m[1].strip().strip('"'))
    if re.fullmatch(r"(?:attach|add|index) (?:this |the |current )?pdf(?: (?:to|in|into) (?:my |the |your )?"
                    r"(?:second )?brain| to brain)?", t, re.I):
        return "brain", ("add_pdf", "__current__")
    if re.fullmatch(r"(?:refresh|sync|update|re-?index) (?:my )?(?:web |online |github )?(?:brain )?sources|"
                    r"(?:refresh|sync|update) (?:my )?(?:brain|second brain) (?:web )?sources|refresh web sources",
                    t, re.I):
        return "brain", ("refresh", None)
    m = re.fullmatch(r"(?:search|look up) (?:in )?(?:my )?(?:second brain|brain|notes|files|documents) (?:for )?(.+)", t, re.I)
    if not m:
        m = re.fullmatch(r"(?:find|search for) (.+?) in (?:my )?(?:second brain|brain|notes|files|documents)", t, re.I)
    if not m:
        m = re.fullmatch(r"(?:what do|does) (?:my )?(?:second brain|brain|notes|files|documents) say about (.+)", t, re.I)
    if not m:
        m = re.fullmatch(r"where did i (?:read|see|write|save|learn) (?:about )?(.+)", t, re.I)
    if m:
        q = m[1].strip()
        if q.lower() in ("my files", "my documents", "my notes", "my second brain", "everything"):
            return "brain", ("index", None)
        return "brain", ("search", q)
    return None


def _parse_briefing(t: str):
    if re.fullmatch(r"(?:(?:show(?: me)?|give(?: me)?|start(?: my)?|run(?: my)?|what(?:'s| is) (?:my|the) )\s*)?"
                    r"(?:(?:morning|daily|today'?s|aaj (?:ka|ki)|din ki|subah ki)\s+)?(?:briefing|brief)(?: for today)?|"
                    r"(?:brief|update) me(?: for today)?|aaj ka update|aaj ki briefing|good morning deep|"
                    r"subah ki briefing|morning briefing|daily briefing", t, re.I):
        return "briefing", None
    return None


def _parse_advanced(t: str):
    """0.18.0 packs: camera game/reader, meme/storybook, coding pair-programmer, voice games, modes."""
    s = t.strip()
    low = s.lower()
    if re.fullmatch(r"(?:play |start |open )?camera (?:game|rock[ -]?paper[ -]?scissors|rps)|"
                    r"(?:play|start) camera (?:game|rock[ -]?paper[ -]?scissors|rps)|camera se rock paper scissors|"
                    r"rock paper scissors (?:on|with) camera", low):
        return "camera_game", None
    if re.fullmatch(r"(?:open )?camera (?:reader|ocr|ar)|camera se (?:padho|padhaao|text padho|scan karo)|"
                    r"read (?:this|the) page with (?:the )?camera|scan (?:this|the) page with camera|"
                    r"camera se page padho", low):
        return "camera_reader", None
    m = re.fullmatch(r"(?:make|create|generate|bana(?:o|do)) (?:a |an |ek )?(?:funny )?meme"
                     r"(?: (?:about|on|of|with|saying))?[:\-]?\s*(.+)", s, re.I)
    if m:
        return "storygen", ("meme", m.group(1).strip())
    if re.fullmatch(r"(?:make|create|generate|build) (?:a |my )?(?:story|storybook|scrapbook)"
                    r"(?: from (?:my )?(?:photos|pictures))?|(?:photo|local) scrapbook|"
                    r"(?:meri )?photos se (?:story|scrapbook) bana(?:o|do)", low):
        return "storygen", ("scrapbook", None)
    if re.fullmatch(r"(?:run|start|execute) (?:the |my )?(?:project |unit )?tests?|"
                    r"test (?:this|my|the) (?:project|code|app)|run test suite|tests chalao", low):
        return "codepair", ("tests", None)
    if re.fullmatch(r"(?:review|check|show) (?:my |the |this )?(?:git )?diff|git diff(?: review)?|"
                    r"what changed in (?:my|the) (?:code|repo|project)", low):
        return "codepair", ("diff", None)
    if re.fullmatch(r"git status|what(?:'s| is) (?:my|the) git status|repo status", low):
        return "codepair", ("gitstatus", None)
    if re.fullmatch(r"(?:explain|samjhao|what does) (?:this |the |my |is this )?(?:error|exception|traceback|crash)(?: mean)?|"
                    r"explain (?:this |the )?error|why (?:did|does) (?:this|it) (?:fail|crash)", low):
        return "codepair", ("explain", None)
    if re.fullmatch(r"(?:play|start|let'?s play) (?:a )?(?:quiz|trivia)(?: game)?|trivia(?: quiz)?|start quiz|"
                    r"play gk quiz|quiz me|ask me (?:a )?(?:gk|trivia) question", low):
        return "voicegame", ("start", "trivia")
    if re.fullmatch(r"(?:play|start) antakshari|antakshari(?: game)?|antakshari khelo|let'?s play antakshari", low):
        return "voicegame", ("start", "antakshari")
    if re.fullmatch(r"(?:tell me a |ek )?shayari(?: sunao)?|shayari sunao|sher sunao|tell me a shayari|sunao ek shayari", low):
        return "voicegame", ("start", "shayari")
    if re.fullmatch(r"(?:play|start) (?:20 questions|guess the animal|animal game|guessing game)|guess the animal|"
                    r"animal guessing game|20 questions", low):
        return "voicegame", ("start", "guess")
    if re.fullmatch(r"(?:start |turn on |enable )?study mode|study mode on|focus mode", low):
        return "modes", ("manual", "study")
    if re.fullmatch(r"(?:start |turn on |enable )?work mode|work mode on|normal mode|exit mode|stop dnd|turn off dnd", low):
        return "modes", ("manual", "normal")
    if re.fullmatch(r"what mode am i in|current mode|which mode|deep mode status", low):
        return "modes", ("status", None)
    if re.fullmatch(r"(?:my )?screen time(?: today)?|how much screen time|wellness stats|health stats", low):
        return "wellness", ("stats", None)
    if re.fullmatch(r"take a break|eye break|20 20 20|break de do|rest my eyes", low):
        return "wellness", ("break", None)
    if re.fullmatch(r"pause wellness|pause breaks|stop breaks", low):
        return "wellness", ("pause", None)
    if re.fullmatch(r"resume wellness|resume breaks", low):
        return "wellness", ("resume", None)

    # ---- 0.22.0: missions (Deep Dots), Deep Research, Image Studio, sheet analysis ----
    if re.fullmatch(r"(?:show|list|check|what(?:'s| is) (?:up with )?)?\s*(?:my\s+)?missions?|show my missions|"
                    r"check my missions|mission list|mere missions|meri missions|missions dikhao", low):
        return ("missions", ("list", None))
    m = re.fullmatch(r"(?:start|create|add|new|begin)\s+(?:a\s+|an\s+|ek\s+)?mission\s+(?:called\s+|named\s+)?(.+?)\s*[:\-]\s*(.+)", s, re.I)
    if m:
        return ("missions", ("add", (m.group(1).strip(), m.group(2).strip())))
    m = (re.fullmatch(r"(?:start|create|add|new|begin)\s+(?:a\s+|an\s+|ek\s+)?mission\s*[:\-]?\s*(.+)", s, re.I)
         or re.fullmatch(r"mission\s+(?:shuru|banao|bana\s+do|start)\s*(?:karo|kro)?\s*[:\-]?\s*(.+)", s, re.I)
         or re.fullmatch(r"mission\s*[:\-]\s*(.+)", s, re.I))  # “mission: har subah 8 baje job listings check karo”
    if m:
        return ("missions", ("add", ("", m.group(1).strip())))
    m = re.fullmatch(r"(?:run|start|do|chalao|chala\s+do)\s+mission\s+(.+)", s, re.I)
    if m:
        return ("missions", ("run", m.group(1).strip()))
    m = re.fullmatch(r"(pause|resume|delete|remove|cancel|hatao|band\s+karo)\s+mission\s+(.+)", s, re.I)
    if m:
        act = m.group(1).lower()
        act = "delete" if act in ("remove", "cancel", "hatao", "band karo") else act
        return ("missions", (act, m.group(2).strip()))
    m = re.fullmatch(r"(.+?)\s+(?:par|pe|ke\s+baare\s+me|ke\s+bare\s+me|about)\s+(?:deep\s+)?research\s+(?:karo|kro|kar\s+do|do)", s, re.I)
    if m:
        return ("research", m.group(1).strip())
    m = re.match(r"^(?:do\s+)?(?:a\s+)?deep\s+research\s+(?:(?:on|about|for)\s+)?(.+)", s, re.I)
    if m and m.group(1).strip():
        return ("research", m.group(1).strip())
    m = re.fullmatch(r"research\s+(.+?)\s+(?:properly|deeply|in[ -]?depth|with\s+citations)", s, re.I)
    if m:
        return ("research", m.group(1).strip())
    m = re.fullmatch(r"research\s+(?:on|about)\s+(.+)", s, re.I)
    if m:
        return ("research", m.group(1).strip())
    m = re.fullmatch(r"(?:generate|create|make|draw|design)\s+(?:an?\s+|ek\s+)?(?:image|poster|picture|artwork|wallpaper|graphic|pic)\s*(?:of|about|on|for)?\s*[:\-]?\s*(.+)", s, re.I)
    if m:
        return ("imagegen", ("generate", m.group(1).strip()))
    m = (re.fullmatch(r"(.+?)\s+(?:ka|ki)?\s*(?:poster|image)\s+(?:banao|bana\s+do|generate\s+karo)", s, re.I)
         or re.fullmatch(r"(?:poster|image)\s+(?:banao|bana\s+do)\s*[:\-]?\s*(.+)", s, re.I))
    if m:
        return ("imagegen", ("generate", m.group(1).strip()))
    m = re.fullmatch(r"edit\s+(?:this\s+|the\s+|my\s+)?image\s+(.+?)\s+(?:with|to|:)\s+(.+)", s, re.I)
    if m:
        return ("imagegen", ("edit", m.group(1).strip(), m.group(2).strip()))
    m = (re.fullmatch(r"(?:analyze|analyse|analysis\s+of|summarize)\s+(?:this\s+|the\s+|my\s+)?(?:sheet|spreadsheet|excel|data|file|csv|tsv)?\s*[:\-]?\s*\"?(.+?\.(?:csv|tsv|xlsx|xlsm|txt))\"?", s, re.I)
         or re.fullmatch(r"\"?(.+?\.(?:csv|tsv|xlsx|xlsm|txt))\"?\s+(?:analyze|analyse|analysis)\s+(?:karo|kro|kar\s+do|do)", s, re.I))
    if m:
        return ("analysis", m.group(1).strip())
    return None


# ---------------- undoable local files ----------------
def _parse_files(t: str):
    if re.fullmatch(r"undo(?: (?:last|my last))?(?: (?:task|change|file operation|file change|file action|action|move|rename|delete))?", t, re.I):
        return "files", ("undo", None, None)
    if re.fullmatch(r"organize (?:my )?downloads(?: folder)?(?: by (?:type|file type))?", t, re.I):
        return "files", ("organize", None, None)
    m = re.fullmatch(r"(move|copy) (?:the )?file (.+?) to (.+)", t, re.I)
    if m:
        return "files", (m[1].lower(), m[2], m[3])
    m = re.fullmatch(r"rename (?:the )?file (.+?) to (.+)", t, re.I)
    if m:
        return "files", ("rename", m[1], m[2])
    m = re.fullmatch(r"(?:delete|remove) (?:the )?file (.+)", t, re.I)
    if m:
        return "files", ("delete", m[1], None)
    return None


# ---------------- plugins / skill store ----------------
def _parse_plugins(t: str):
    if re.fullmatch(r"(?:list|show) (?:my )?(?:installed )?plugins|what plugins (?:do i have|are installed)", t, re.I):
        return "plugins", ("list", None)
    if re.fullmatch(r"(?:show |open )?(?:the )?plugin store|(?:list|show) (?:the )?plugin store|plugin store", t, re.I):
        return "plugins", ("store", None)
    m = re.fullmatch(r"(?:install|add) plugin (.+)|(?:install|add) (.+?) plugin", t, re.I)
    if m:
        return "plugins", ("install", (m[1] or m[2]).strip())
    m = re.fullmatch(r"(?:uninstall|remove|delete) plugin (.+)", t, re.I)
    if m:
        return "plugins", ("uninstall", m[1].strip())
    if re.fullmatch(r"(?:reload|refresh) plugins", t, re.I):
        return "plugins", ("reload", None)
    return None


# ---------------- dashboard, shortcuts and learning ----------------
def _parse_dashboard(t: str):
    base = r"(?:from now on,? )?(?:learn that )?(?:when|if) i say (.+?)"
    m = re.fullmatch(base + r" (?:please )?(?:do|run|execute) (.+)", t, re.I)
    if not m:
        m = re.fullmatch(base + r"(?:,| then) (?:please )?(?:do |run |execute )?(.+)", t, re.I)
    if m:
        return "dashboard", ("alias", m[1], m[2])
    m = re.fullmatch(r"(?:forget|delete|remove) (?:alias|shortcut) (.+)", t, re.I)
    if m:
        return "dashboard", ("forget_alias", m[1], None)
    if re.fullmatch(r"(?:what have you learned|what did you learn|show (?:me )?what (?:you|my ai|deep) (?:have |has )?learned|"
                    r"show (?:my )?(?:learned shortcuts|learning))", t, re.I):
        return "dashboard", ("learned", None, None)
    if re.fullmatch(r"(?:open|show)(?: me)? (?:my )?dashboard|dashboard", t, re.I):
        return "dashboard", ("open", None, None)
    if re.fullmatch(r"(?:what did you do today|what have you done today|show (?:my )?task history|task history|"
                    r"show tasks done|recent tasks)", t, re.I):
        return "dashboard", ("tasks", None, None)
    return None


# ---------------- 0.52.0 self-improving memory (evolve) ----------------
def _parse_evolve(t: str):
    """Frequent commands, mistake lessons, memory hygiene commands."""
    if re.fullmatch(r"(?:show|list|what are|what's)?\s*(?:my |the )?(?:frequently asked(?: things| questions| commands)?|"
                    r"frequent(?:ly)? (?:asked )?(?:commands|requests|things)|most asked(?: things| commands| questions)?|"
                    r"top commands|what do i ask(?: often| most| the most)?|frequently asked|frequent commands|frequent)",
                    t, re.I):
        return "evolve", ("frequent", None)
    if re.fullmatch(r"(?:what )?(?:mistakes|lessons)(?: (?:have|did|do) (?:you|deep) (?:learned|learnt|learn|made|make))?|"
                    r"(?:show|list) (?:me )?(?:your )?(?:lessons|mistakes)(?: learned)?|"
                    r"what (?:have|did) you (?:learned|learnt) from (?:your |my )?(?:mistakes|errors|failures)|"
                    r"(?:galtiyan|galtiyon) (?:se )?kya seekha|kya seekha (?:galtiyon se|mistakes se)", t, re.I):
        return "evolve", ("lessons", None)
    if re.fullmatch(r"(?:memory|learning|self.?improvement|evolution|evolve) (?:report|status|summary)|"
                    r"what have you learned from my tasks|what have you learned so far|"
                    r"tumne (?:mujhse|mere tasks se) kya seekha|memory learning report", t, re.I):
        return "evolve", ("report", None)
    if re.fullmatch(r"(?:forget|clear|delete|remove|purge|clean) (?:my |the |all )?(?:old |purane |purani )?(?:task|tasks) "
                    r"(?:history|memory|memories|docs|records)|"
                    r"(?:forget|clear|delete|remove|purge) (?:old |all )?(?:task|tasks) ?(?:memory|memories|history)|"
                    r"(?:forget|clear|delete|remove) (?:my |the |all )?old (?:task )?(?:memories|memory|history)|"
                    r"purane (?:tasks?|kaam) (?:bhool|bhula|bhool jao|bhool do|delete|clear|hata do)|"
                    r"purani task memory (?:bhool jao|delete karo|clear karo|hata do)", t, re.I):
        return "evolve", ("forget_tasks", None)
    if re.fullmatch(r"(?:forget|clear|delete|remove|reset) (?:my |the |all )?(?:mistake )?(?:lessons|mistakes)(?: memory)?|"
                    r"(?:lessons|mistakes) (?:clear|reset|bhool jao|delete) (?:karo|kar do)?", t, re.I):
        return "evolve", ("forget_lessons", None)
    if re.fullmatch(r"(?:forget|clear|delete|remove|reset) (?:my |the |all )?(?:frequent|frequently asked)(?: (?:commands|things|requests|questions))?|"
                    r"frequent (?:commands|things)? (?:clear|reset|delete|forget) (?:karo|kar do)?", t, re.I):
        return "evolve", ("forget_frequent", None)
    if re.fullmatch(r"(?:clean|prune|tidy) (?:up )?(?:old )?(?:memory|memories|learnings?|lessons|frequent|evolve)|memory clean(?:up)?|evolve clean", t, re.I):
        return "evolve", ("clean", None)
    if re.fullmatch(r"(?:forget|clear|reset) (?:all )?(?:your )?(?:learned|learning|self.?improvement|lessons and frequent)(?: memory| stuff)?|evolve reset|self.?improvement reset", t, re.I):
        return "evolve", ("forget_all", None)
    return None


# ---------------- personal memory vault ----------------
def _parse_vault(t: str):
    m = re.fullmatch(r"(?:remember|note|save)(?: down)?(?: that)? (.+?) (?:is|are|was|=|:) (.+)", t, re.I)
    if m:
        return "vault", ("remember", m[1].strip(), m[2].strip())
    m = re.fullmatch(r"(?:remember|note|save)(?: down)?(?: that)? (.+)", t, re.I)
    if m and not re.match(r"^(?:learning|recording|notes?|workflow|macro)\b", m[1], re.I):
        return "vault", ("auto", m[1].strip(), None)
    if re.fullmatch(r"yaad rakho(?: ki| that)? (.+)", t, re.I):
        m = re.fullmatch(r"yaad rakho(?: ki| that)? (.+)", t, re.I)
        return "vault", ("auto", m[1].strip(), None)
    if re.fullmatch(r"(?:what do you (?:remember|know) about me|what do you remember|(?:show|list) (?:me )?(?:my )?(?:memories|memory|saved facts|vault))", t, re.I):
        return "vault", ("list", None, None)
    m = re.fullmatch(r"what do you (?:remember|know) about (.+)", t, re.I)
    if m:
        return "vault", ("recall", m[1].strip(), None)
    m = re.fullmatch(r"(?:what(?:'s| is)|whats) my (.+)|tell me my (.+)|do you (?:remember|know) my (.+)", t, re.I)
    if m:
        key = next(g for g in m.groups() if g)
        return "vault", ("get", key.strip(), None)
    m = re.fullmatch(r"(?:mera|meri) (.+?) kya (?:hai|hain|tha|thi)", t, re.I)
    if m:
        return "vault", ("get", m[1].strip(), None)
    if re.fullmatch(r"(?:clear|delete|remove) (?:all )?(?:my )?(?:memories|memory|saved facts|vault)|forget everything", t, re.I):
        return "vault", ("clear", None, None)
    m = re.fullmatch(r"(?:forget|delete|remove) (?:my |the )?(?:memory(?: of| about)? )?(?:about )?(.+)", t, re.I)
    if m and m[1].strip().lower() not in ("it", "this", "that"):
        return "vault", ("forget", m[1].strip(), None)
    return None


def _split_paths(rest: str) -> list[str]:
    parts, cur, q = [], "", None
    for ch in str(rest or ""):
        if ch in "\"'":
            q = None if q == ch else (ch if q is None else q)
            continue
        if q is None and ch in ",;&":
            parts.append(cur); cur = ""; continue
        cur += ch
    parts.append(cur)
    out = []
    for p in parts:
        for sub in re.split(r"\s+(?:and|aur)\s+", p, flags=re.I):
            s = sub.strip().strip("\"'")
            if s:
                out.append(s)
    return out


def _parse_docops(t: str):
    """0.45.0 local extras: PDF merge/split/password, receipt → Excel, meeting action items, mesh VPN status."""
    s = (t or "").strip()
    m = re.fullmatch(r"(?:merge|combine|join)\s+(?:these\s+|the\s+|my\s+)?pdfs?\s*[: ]+(.+)", s, re.I)
    if m:
        return "docops", ("merge", _split_paths(m[1]), None)
    m = re.fullmatch(r"(?:split|separate|todo)\s+pdf\s+(?:\"([^\"]+)\"|'([^']+)'|(.+?))(?:\s+pages?\s+([0-9,\-\s]+))?", s, re.I)
    if m:
        path = (m[1] or m[2] or m[3] or "").strip()
        return "docops", ("split", path, (m[4] or "").strip() or None)
    m = re.fullmatch(r"(?:lock|protect|password[- ]?protect|encrypt)\s+pdf\s+(?:\"([^\"]+)\"|'([^']+)'|(.+?))\s+"
                     r"(?:(?:with|using)\s+(?:password\s+|pin\s+|code\s+)?|(?:password|pin|code)\s+)(.+)", s, re.I)
    if m:
        return "docops", ("protect", (m[1] or m[2] or m[3] or "").strip(), m[4].strip().strip("\"'"))
    m = re.fullmatch(r"(?:add\s+receipt|receipt\s+add|receipt\s+save|save\s+receipt)\s+(.+)", s, re.I)
    if m:
        return "receipts", ("add", m[1].strip().strip("\"'"), None)
    if re.fullmatch(r"(?:(?:list|show|dikhao)\s+(?:my\s+)?receipts|receipts\s+(?:list|dikhao|show))", s, re.I):
        return "receipts", ("list", None, None)
    if re.fullmatch(r"(?:(?:meeting|notes?)\s+(?:ke\s+|ki\s+)?action\s+items?\s*(?:nikaalo|nikalo|extract(?:\s+karo)?|banao|dikhao)?|"
                      r"(?:extract|get|nijao)\s+meeting\s+actions?)", s, re.I):
        return "meeting_actions", None
    if re.fullmatch(r"(?:mesh\s*vpn|vpn\s+status|tailscale(?:\s+status)?|zerotier(?:\s+status)?|mesh\s+vpn\s+status)", s, re.I):
        return "meshvpn", None
    # ---------------- 0.46.0 phases 1-6 quick commands ----------------
    if re.fullmatch(r"(?:piper|local|neural)\s+tts(?:\s+status)?|tts\s+status", s, re.I):
        return "tts_status", None
    if re.fullmatch(r"(?:ptt|push[- ]to[- ]talk)\s+status", s, re.I):
        return "ptt_status", None
    if re.fullmatch(r"(?:apni\s+)?aawaz\s+(?:sikhao|seekho|enroll\s+karo|register\s+karo)|voice\s*onboard(?:ing)?|"
                    r"enroll\s+(?:my\s+)?voice", s, re.I):
        return "voice_enroll", None
    if re.fullmatch(r"(?:(?:meeting|notes?)\s+(?:ke\s+|ki\s+)?action\s+items?\s+(?:se\s+|ko\s+)?reminders?\s*(?:banao|bana\s*do|set\s+karo)?|"
                    r"meeting\s+action\s+reminders?)", s, re.I):
        return "meeting_reminders", None
    if re.fullmatch(r"(?:(?:receipts?|kharcha|kharch)\s+(?:summary|report|total|hisaab)|receipt\s+summary)", s, re.I):
        return "receipts", ("summary", None, None)
    if re.fullmatch(r"(?:(?:research\s+|auto\s+research\s+)?schedule\s+task|task\s+scheduler)\s+status", s, re.I):
        return "taskrunner", ("status", None, None)
    if re.fullmatch(r"(?:(?:(?:research|auto\s+research|schedule)\s+)?task\s+(?:install\s+karo|install)|"
                    r"(?:schedule\s+task|task\s+scheduler)\s+(?:install\s+karo|install)|"
                    r"schedule\s+task\s+on\s+karo|task\s+scheduler\s+on\s+karo)", s, re.I):
        return "taskrunner", ("install", None, None)
    if re.fullmatch(r"(?:(?:research|auto\s+research|schedule)\s+task\s+(?:remove\s+karo|hatao|uninstall)|"
                    r"(?:schedule\s+task|task\s+scheduler)\s+(?:remove\s+karo|hatao|uninstall|off\s+karo))", s, re.I):
        return "taskrunner", ("remove", None, None)
    m = re.fullmatch(r"arena\s+(?:copilot|guide|manual\s+guide)\s*(?:for|on|ke\s+liye)?\s*(.*)", s, re.I)
    if m:
        return "arena_copilot", (m[1].strip() or None)
    m = re.fullmatch(r"(?:compress|chhota(?:\s+karo)?)\s+pdf\s+(?:\"([^\"]+)\"|'([^']+)'|(.+))", s, re.I)
    if m:
        return "docops", ("compress", (m[1] or m[2] or m[3] or "").strip(), None)
    m = re.fullmatch(r"(?:images?|photos?|pics?)\s+(?:to|se|ka|ki)\s+pdf\s*[: ]+(.+)", s, re.I)
    if m:
        return "docops", ("images2pdf", _split_paths(m[1]), None)
    m = re.fullmatch(r"ocr\s+pdf\s+(?:\"([^\"]+)\"|'([^']+)'|(.+))", s, re.I)
    if m:
        return "docops", ("ocrpdf", (m[1] or m[2] or m[3] or "").strip(), None)
    m = re.fullmatch(r"(?:encrypt|lock)\s+file\s+(?:\"([^\"]+)\"|'([^']+)'|(.+))", s, re.I)
    if m:
        return "securefile", ("encrypt", (m[1] or m[2] or m[3] or "").strip(), None)
    if re.fullmatch(r"(?:stats|deep\s+(?:activity\s+)?stats|(?:activity|weekly)\s+(?:stats|summary|report)|hafte\s+ka\s+report)", s, re.I):
        return "activity_stats", None
    m = re.fullmatch(r"(?:decrypt|unlock)\s+file\s+(?:\"([^\"]+)\"|'([^']+)'|(.+))", s, re.I)
    if m:
        return "securefile", ("decrypt", (m[1] or m[2] or m[3] or "").strip(), None)
    if re.fullmatch(r"(?:ai\s+)?brain\s+status", s, re.I):
        return "ai_brain", ("status", None)
    if re.fullmatch(r"(?:offline\s+mode\s+on|offline\s+karo|sirf\s+offline\s+chalao|switch\s+offline)", s, re.I):
        return "ai_brain", ("offline", None)
    if re.fullmatch(r"(?:offline\s+mode\s+off|offline\s+band\s+karo|online\s+mode|auto\s+brain)", s, re.I):
        return "ai_brain", ("auto", None)
    if re.fullmatch(r"(?:free\s+brain(?:\s+only)?|sirf\s+free\s+keys?\s+se\s+chalao|free\s+keys?\s+only)", s, re.I):
        return "ai_brain", ("free", None)
    if re.fullmatch(r"(?:complex\s+tasks?\s+(?:deepseek\s+se|ke\s+liye\s+deepseek)|always\s+deepseek|deepseek\s+mode)(?:\s+(?:karo|chalao|use\s+karo|on\s+karo))?", s, re.I):
        return "ai_brain", ("strong", None)
    if re.fullmatch(r"(?:multi[- ]?agent|multi\s+agent\s+system)?\s*(?:on\s+karo|chalu\s+karo|band\s+karo|off\s+karo)", s, re.I) and "agent" in s:
        return "ai_brain", ("multi_on" if re.search(r"on\s+karo|chalu", s) else "multi_off", None)
    return None


def parse(text):
    raw = (text or "").strip()
    try:  # raw commands whose exact words/punctuation or leading "Deep" matter (dictation, Deep settings)
        from . import commands as _c
        _dict = _c.parse_raw(raw)
    except Exception as e:
        print(f"[commands] raw parse failed: {e}")
        _dict = None
    if _dict:
        return _dict
    t = _clean_text(raw)
    s = t.lower()
    try:  # learned shortcuts ("when I say morning do open youtube and github")
        from . import dashboard as _dash
        _expanded = _dash.expand_alias(t)
    except Exception:
        _expanded = None
    if _expanded:
        _plan = parse(_expanded)
        if _plan:
            return _plan
    kind = launch.request(raw) or launch.request(s)
    if kind:
        return "launch", kind
    if re.fullmatch(r"(?:stop|cancel)(?: all)?(?: tasks| jobs| everything)?", s):
        return "stop", None
    m = re.fullmatch(r"(?:stop|cancel) (?:task|job) (\d+)", s)
    if m:
        return "stop", int(m[1])
    if s in ("list tasks", "list jobs", "what is running", "what's running", "what are you doing"):
        return "status", None

    local = _local_answer(s)
    if local:
        return local

    sel = _parse_selection(s)
    if sel:
        return "selection", sel
    docops_plan = _parse_docops(t)  # 0.46.0: local extras run before the generic command parser ("ocr pdf", "lock file", …)
    if docops_plan:
        return docops_plan
    try:  # 0.12.0 features (coding companion, project brain, vision, office, profile, trust, ...)
        from . import commands as _commands
        _extra_plan = _commands.parse(t)
    except Exception as e:
        print(f"[commands] parse failed: {e}")
        _extra_plan = None
    if _extra_plan:
        return _extra_plan
    wf = _parse_workflow(t)
    if wf:
        return wf
    watch = _parse_watch(t)
    if watch:
        return watch
    study_plan = _parse_study(t)
    if study_plan:
        return study_plan
    meeting_plan = _parse_meeting(t)
    if meeting_plan:
        return meeting_plan
    brain_plan = _parse_brain(t)
    if brain_plan:
        return brain_plan
    brief_plan = _parse_briefing(t)
    if brief_plan:
        return brief_plan
    adv_plan = _parse_advanced(t)
    if adv_plan:
        return adv_plan
    files_plan = _parse_files(t)
    if files_plan:
        return files_plan
    plug_plan = _parse_plugins(t)
    if plug_plan:
        return plug_plan
    dash_plan = _parse_dashboard(t)
    if dash_plan:
        return dash_plan
    evolve_plan = _parse_evolve(t)
    if evolve_plan:
        return evolve_plan
    vault_plan = _parse_vault(t)
    if vault_plan:
        return vault_plan

    transfer = _parse_transfer(s)
    if transfer:
        return transfer

    # ---- local tab controls ----
    if s in ("agla tab kholo", "agle tab par jao", "next tab kholo", "agla tab", "chrome me agla tab kholo",
             "chrome me next tab kholo", "next tab kholo chrome me"):
        return "tab", ("next",)
    if s in ("pichhla tab kholo", "pichhle tab par jao", "previous tab kholo", "pichhla tab"):
        return "tab", ("prev",)
    if s in ("new tab", "open new tab", "open a new tab", "new tab kholo", "नया टैब खोलो"):
        return "tab", ("new",)
    if s in ("reload this page", "reload page", "reload", "refresh this page", "refresh page", "refresh"):
        return "tab", ("reload",)
    if s in ("go back", "go back one page", "go to previous page", "back one page"):
        return "tab", ("back",)
    if s in ("close this tab", "close current tab", "close the tab", "close tab", "यह टैब बंद करो"):
        return "tab", ("close",)
    if s in ("next tab", "switch to next tab", "अगला टैब"):
        return "tab", ("next",)
    if s in ("previous tab", "switch to previous tab", "last tab", "पिछला टैब"):
        return "tab", ("prev",)
    m = re.fullmatch(r"(?:switch to |go to )?tab (\w+)", s)
    if m:
        n = _tabnum(m[1])
        if n:
            return "tab", ("goto", n)
        return "invalid", "Use a tab number starting at 1, for example: switch to tab 2."
    m = re.fullmatch(r"scroll (up|down)(?: a bit| a little| page)?", s)
    if m:
        return "tab", ("scroll", m[1])
    m = re.fullmatch(r"zoom (in|out)(?: a bit| a little)?", s)
    if m:
        return "tab", ("zoom", m[1])

    # ---- games ----
    if re.fullmatch(r"(?:play|start)? ?(?:this|that|the) game(?: for me)?", s) and "game" in s:
        return "game", ()
    m = re.fullmatch(r"(?:play|start) (?:a game of )?(tic ?tac ?toe|tic-tac-toe|x and o|noughts and crosses|snake|"
                     r"2048|paddle|breakout|brick breaker|brick game)(?: for me)?", s)
    if m:
        return "game", ()
    m = re.fullmatch(r"(?:game keys|game moves|play moves|press keys|press game keys) (.+)", s)
    if m:
        moves = re.split(r"[\s,]+", m[1])
        if 0 < len(moves) <= 30 and all(x in KEYS for x in moves):
            return "game", tuple(KEYS[x] for x in moves)
        return "invalid", "Use up to 30 arrow, WASD, space or enter keys, for example: game keys left up right space."

    found = _parse_search(s)
    if found:
        return found

    urls = _site_urls(s)
    if urls:
        return "sites", urls
    try:  # installed plugin commands (checked last so built-ins always win)
        from . import plugins
        hit = plugins.match(t)
        if hit:
            return hit
    except Exception as e:
        print(f"[plugins] match failed: {e}")
    return None


def _eval(browser, tab, expression):
    result = browser._call_raw("cdp", tabId=tab, method="Runtime.evaluate",
                               params={"expression": expression, "returnByValue": True})
    if "exceptionDetails" in result:
        raise RuntimeError("The tab changed or blocked access.")
    return result.get("result", {}).get("value")


def _tabs(browser):
    return browser._call_raw("tabs")


def _web(tab):
    return urlsplit(tab.get("url", "")).scheme in ("http", "https")


def transfer(browser, params, agent):
    whole, a, b = params
    info = _tabs(browser)
    by_num = {t["index"] + 1: t for t in info["tabs"]}
    if a is None:  # source omitted: the tab the user is looking at
        active = next((t for t in info["tabs"] if t["id"] == info.get("active")), None)
        a = active["index"] + 1 if active else None
    if a is None or b is None or a not in by_num or b not in by_num or not _web(by_num[a]) or not _web(by_num[b]):
        return "Choose two open website tabs in this window, starting at 1."
    if a == b:
        return "Choose two different tabs: copy from one tab and paste into another."
    src, dst = by_num[a], by_num[b]
    if any(browser.tab_in_use(t["id"]) for t in (src, dst)):
        return "A tab is busy. Try again when its task finishes."
    read = """(() => {
        const el=document.activeElement;
        if(el?.matches('input,textarea')) {
          if(!el.matches('textarea,input[type=text],input:not([type])') || el.autocomplete?.includes('password')) return '';
          return el.value.slice(el.selectionStart,el.selectionEnd).slice(0,20001);
        }
        return String(getSelection()).slice(0,20001);
    })()"""
    if whole:
        read = "(document.querySelector('main')||document.body).innerText.slice(0,20001)"
    text = _eval(browser, src["id"], read)
    if not text or not text.strip():
        return (f"Select the source text in tab {a} first, or say: copy page from tab {a} to tab {b}.")
    if len(text) > 20000 or re.search(r"(?i)(?:bearer\s+\S+|(?:password|api[_ -]?key|secret)\s*[:=]|sk-[\w-]{16,}|AIza[\w-]{25,}|-----BEGIN .*PRIVATE KEY)", text):
        return "This selection is too long or may include a secret. Choose a smaller, non-sensitive selection."
    hosts = [urlsplit(t["url"]).hostname for t in (src, dst)]
    if not agent.confirm(f"Paste {len(text)} characters from tab {a} ({hosts[0]}) into tab {b} ({hosts[1]})? The site may autosave."):
        return "Cancelled. Nothing was pasted."
    now = {t["id"]: t for t in _tabs(browser)["tabs"]}
    if agent.stop_event.is_set() or any(now.get(t["id"], {}).get("url") != t["url"] for t in (src, dst)):
        return "Stopped. A tab changed or the task was cancelled."
    # Insert once, as text only. Never issue Enter, submit a form or read the OS clipboard.
    script = """(() => {
      if(location.href!==%s) return false;
      const field=document.activeElement;
      if(!field || !field.matches('textarea,input[type=text],input:not([type]),[contenteditable=true]') ||
        field.disabled || field.readOnly || field.closest('[aria-disabled=true]') ||
        /pass|token|secret|card|otp|one-time|cc-|pin\\b/i.test([field.name,field.id,field.autocomplete,field.placeholder].join(' '))) return false;
      const txt=%s;
      if(field.isContentEditable){
        const sel=getSelection();
        if(!sel.rangeCount || !sel.isCollapsed || !field.contains(sel.anchorNode)) return false;
        const before=field.innerText;
        return document.execCommand('insertText',false,txt) && field.innerText!==before && field.innerText.includes(txt);
      }
      if(field.selectionStart==null || field.selectionStart!==field.selectionEnd ||
         (field.tagName==='INPUT' && /[\\r\\n]/.test(txt)) ||
         (field.maxLength>=0 && field.value.length+txt.length>field.maxLength)) return false;
      const at=field.selectionStart, expected=field.value.slice(0,at)+txt+field.value.slice(at);
      field.setRangeText(txt,at,at,'end');
      field.dispatchEvent(new Event('input',{bubbles:true}));
      return field.value===expected;
    })()""" % (json.dumps(dst["url"]), json.dumps(text))
    if _eval(browser, dst["id"], script):
        return f"Pasted {len(text)} characters into tab {b}. I didn't press Send."
    return ("Couldn't verify the paste. Check the target and put the cursor (don't select text) in a plain text box "
            "before retrying.")


def _current_url(agent) -> str:
    """URL of the active Chrome tab (or full browser page) — used by 'add this repo/PDF to my brain'."""
    b = getattr(agent, "browser", None)
    if b is None:
        return ""
    try:
        if hasattr(b, "_call_raw"):
            info = b._call_raw("tabs")
            t = next((x for x in (info.get("tabs") or []) if x.get("id") == info.get("active")), None)
            return str((t or {}).get("url") or "")
        page = getattr(b, "page", None)
        return str(getattr(page, "url", "") or "")
    except Exception:
        return ""


def _tab_action(browser, data):
    action = data[0]
    if action == "new":
        return browser.new_tab()
    if hasattr(browser, "_call_raw"):  # everyday Chrome through the extension
        info = _tabs(browser)
        tabs = sorted(info["tabs"], key=lambda t: t["index"])
        active_id = info.get("active")
        active = next((i for i, t in enumerate(tabs) if t["id"] == active_id), None)
        if active_id is not None and browser.tab_in_use(active_id):
            return "That tab is busy with another task. Try again when it finishes."
        if action == "back":
            return browser.go_back()
        if action == "reload":
            browser._cdp("Page.reload", {"ignoreCache": False})
            time.sleep(0.8)
            return "Reloaded this page."
        if action == "scroll":
            return browser.scroll(data[1])
        if action == "zoom":
            return browser.zoom(data[1]) if hasattr(browser, "zoom") else "Zooming needs Deep Bridge in your everyday Chrome profile."
        if action == "close":
            if active is None:
                return "There is no open tab to close."
            tab = tabs[active]
            browser._call_raw("close", tabIds=[tab["id"]])
            mine = getattr(browser, "_mine", None)
            if isinstance(mine, set):
                mine.discard(tab["id"])
            return f"Closed tab {active + 1}."
        if action in ("next", "prev"):
            if len(tabs) < 2:
                return "There is only one tab open."
            target = tabs[(active + (1 if action == "next" else -1)) % len(tabs)]
        else:  # goto
            n = data[1]
            if n < 1 or n > len(tabs):
                return f"There is no tab {n}."
            target = tabs[n - 1]
        browser._call("activate", tabId=target["id"])
        if hasattr(browser, "_front"):
            browser._front()
        return f"Switched to tab {tabs.index(target) + 1}."
    # separate Chrome window (Playwright)
    if action == "back":
        return browser.go_back()
    if action == "reload":
        browser._active().reload(wait_until="domcontentloaded")
        return "Reloaded this page."
    if action == "scroll":
        return browser.scroll(data[1])
    if action == "zoom":
        return "Zooming needs Deep Bridge in your everyday Chrome profile."
    pages = browser._active().context.pages
    if action == "close":
        browser._active().close()
        return "Closed this tab."
    if action in ("next", "prev"):
        if len(pages) < 2:
            return "There is only one tab open."
        i = next((k for k, p in enumerate(pages) if p is browser.page), len(pages) - 1)
        idx = (i + (1 if action == "next" else -1)) % len(pages)
    else:
        idx = data[1] - 1
        if idx < 0 or idx >= len(pages):
            return f"There is no tab {data[1]}."
    return browser.switch_tab(idx)


def _fmt_when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")


def _run_vault(data, agent) -> str:
    from . import vault
    action = data[0]
    with vault.LOCK:
        return _run_vault_locked(vault, data, agent)


def _run_vault_locked(vault, data, agent) -> str:
    action = data[0]
    try:
        v = vault.default_vault()
    except Exception as e:
        return f"I couldn't open the memory vault: {str(e)[:140]}"
    try:
        if action == "remember":
            key = v.remember(data[1], data[2])
            return f"Remembered {key}: {data[2]}."
        if action == "auto":
            key, value = v.remember_auto(data[1])
            return f"Remembered {key}: {value}."
        if action == "get":
            hit = v.get(data[1])
            if hit:
                return f"Your {hit[0]} is {hit[1]}."
            return f"I don't have '{data[1]}' saved yet. Say: remember my {data[1]} is ..."
        if action == "list":
            rows = v.list_all()
            if not rows:
                return "I don't have any saved memories yet. Say: remember my roll number is ..."
            return "Here is what I remember:\n" + "\n".join(f"- {k}: {val}" for k, val in rows)
        if action == "recall":
            rows = v.search(data[1])
            if not rows:
                return f"I don't remember anything about '{data[1]}'."
            return f"Here is what I remember about '{data[1]}':\n" + "\n".join(f"- {k}: {val}" for k, val, _ in rows)
        if action == "forget":
            removed = v.forget(data[1])
            return f"Forgot '{removed}'." if removed else f"I had nothing saved under '{data[1]}'."
        if action == "clear":
            if not len(v):
                return "There are no saved memories to clear."
            if not agent.confirm(f"Delete all {len(v)} saved memories in the vault?"):
                return "Cancelled. Your memories are kept."
            n = v.clear()
            return f"Cleared {n} saved memories."
    except Exception as e:
        return f"I couldn't update the memory vault: {str(e)[:160]}"
    return "I don't know that memory command."


def _params_from(val: str, wf: dict | None) -> dict:
    slots = []
    if wf:
        from .workflows import _needed_slots
        slots = _needed_slots(wf.get("steps", []))
    parts = [p.strip() for p in re.split(r"\s*(?:,|;|\band\b)\s*", val or "") if p.strip()]
    if slots and parts and all("=" in p for p in parts):
        d = {}
        for p in parts:
            k, v = p.split("=", 1)
            k = k.strip().lower()
            if k in slots:
                d[k] = v.strip()
        if d:
            return d
    if len(slots) == 1:
        return {slots[0]: (val or "").strip()}
    return {"value": (val or "").strip()}


def _resolve_workflow_run(spec: str):
    from . import workflows
    rows = workflows.list_workflows()
    names = [r["name"] for r in rows]
    low = " ".join((spec or "").strip().lower().split())
    for n in names:
        if low == n:
            return n, {}
    for n in sorted(names, key=len, reverse=True):
        for sep in (" with ", " for "):
            if low.startswith(n + sep):
                val = (spec or "").strip()[len(n) + len(sep):].strip()
                return n, _params_from(val, workflows.get(n))
    parts = re.split(r"\s+(?:with|for)\s+", (spec or "").strip(), maxsplit=1, flags=re.I)
    if len(parts) == 2:
        name = " ".join(parts[0].lower().split()).strip()
        return name, _params_from(parts[1].strip(), workflows.get(name))
    return low, {}


def _run_workflow(data, agent) -> str:
    from . import workflows
    action, name, extra = data
    if action == "start":
        try:
            n = workflows.start(name)
            return f"Learning '{n}'. Do the browser steps now (with Deep or the quick tab/site commands), then say: save learning."
        except Exception as e:
            return str(e)
    if action == "stop":
        try:
            entry = workflows.stop(rename=name)
            return (f"Saved workflow '{entry['name']}' with {len(entry['steps'])} step(s). "
                    f"Run it any time with: run workflow {entry['name']}.")
        except Exception as e:
            return str(e)
    if action == "cancel":
        n = workflows.cancel()
        return f"Cancelled learning ({n} step(s) discarded)."
    if action == "list":
        rows = workflows.list_workflows()
        if not rows:
            return "No workflows are saved yet. Say 'learn this as <name>', do the steps in Chrome, then 'save learning'."
        return "Saved workflows:\n" + "\n".join(
            f"- {r['name']} ({r['steps']} steps" + (f", needs: {', '.join(r['slots'])}" if r["slots"] else "") + ")"
            for r in rows)
    if action == "delete":
        return f"Deleted workflow '{name}'." if workflows.delete(name) else f"I don't know a workflow called '{name}'."
    if action == "run":
        wf_name, params = _resolve_workflow_run(name or "")
        wf = workflows.get(wf_name)
        if not wf:
            rows = workflows.list_workflows()
            tail = (" Saved workflows: " + ", ".join(r["name"] for r in rows) + ".") if rows else " No workflows are saved yet."
            return f"I don't know a workflow called '{wf_name}'.{tail}"
        browser = getattr(agent, "browser", None)
        needs_browser = workflows.needs_browser(wf)
        if browser is None and needs_browser:
            return "I need Chrome to run this workflow."
        if browser is not None and needs_browser and hasattr(browser, "_call_raw") and hasattr(browser, "tab_in_use"):
            try:
                info = _tabs(browser)
                active = info.get("active")
                if active is not None and browser.tab_in_use(active):
                    return "The active tab is busy with another task. Try again when it finishes."
            except Exception:
                pass
        with FOCUS:
            if getattr(agent, "stop_event", None) is not None and agent.stop_event.is_set():
                return "Stopped."
            return workflows.replay(browser, wf["name"], params, confirm=getattr(agent, "confirm", None),
                                    stop_event=getattr(agent, "stop_event", None))
    return "I don't know that workflow command."


def _run_watch(data, agent) -> str:
    from . import watchers
    action, a, b = data
    m = watchers.manager()
    note = "" if m.running else " Start the Deep tray app so this runs automatically."
    if action == "list":
        return watchers.summary(m.items())
    if action == "clear":
        kind = a if a in ("watchers", "routines", "reminders") else None
        n = m.clear(kind)
        if not n:
            return "Nothing was set to stop."
        return f"Stopped {n} {a or 'item'}(s)."
    if action == "remove":
        return f"Removed #{a}." if m.remove(int(a)) else f"I couldn't find #{a}."
    if action == "routine":
        command, days, name = b
        try:
            item = m.add_routine(name or command[:50], a, command, days)
        except Exception as e:
            return f"I couldn't add that routine: {e}"
        when = "every day" if not days else "every " + ", ".join(
            next(k for k, v in WEEKDAYS.items() if v == d).title() for d in days)
        return f"Routine #{item['id']} saved: {when} at {item['time']} — {item['command']}.{note}"
    if action in ("remind_in", "remind_at"):
        if action == "remind_in":
            due = time.time() + int(a)
        else:
            due = watchers.next_time_epoch(a)
        try:
            item = m.add_reminder(b, due)
        except Exception as e:
            return f"I couldn't add that reminder: {e}"
        return f"Reminder #{item['id']} set for {_fmt_when(due)}: {b}.{note}"
    if action in ("text", "page_ai"):
        browser = getattr(agent, "browser", None)
        if browser is None or not hasattr(browser, "_call_raw"):
            return "Page watchers need Deep Bridge in your everyday Chrome profile."
        try:
            info = browser._call("tabs") if hasattr(browser, "_call") else _tabs(browser)
            tab = next((x for x in info.get("tabs", []) if x.get("id") == info.get("active")), None)
        except Exception as e:
            return f"I couldn't read the current Chrome tab: {str(e)[:120]}"
        if not tab or not _web(tab):
            return "Open a website tab first, then say: watch this page for <text>."
        if action == "page_ai":
            why = llm_util.blocked()
            if why:
                return f"I didn't create this watcher because {why}."
            try:
                page_text = _eval(browser, tab["id"], "(document.querySelector('main')||document.body).innerText.slice(0,3500)") or ""
            except Exception:
                page_text = ""
            messages = [
                {"role": "system", "content": WATCHER_WRITER_PROMPT},
                {"role": "user", "content": f"Condition: {a}\n\nURL: {tab.get('url', '')}\nTitle: {tab.get('title', '')}\nPage text:\n{page_text}"}]
            try:
                raw = llm_util.chat(agent, messages, max_tokens=700, temperature=0)
                spec = llm_util.json_from(raw)
            except Exception as e:
                return f"I couldn't turn that condition into a page check: {str(e)[:160]}"
            if not isinstance(spec, dict):
                return "I couldn't understand the page check the AI wrote. Try a simpler text watch: watch this page for <text>."
            expr = str(spec.get("expr", "")).strip()
            desc = re.sub(r"\s+", " ", str(spec.get("description", "") or a)).strip()[:110]
            why = watchers.validate_expr(expr)
            if why:
                return f"The generated page check was refused: {why}"
            try:
                item = m.add_page_watcher(desc, expr, tab["id"], tab.get("url", ""), tab.get("title", ""), interval=30)
            except Exception as e:
                return f"I couldn't add that watcher: {e}"
            return f"Watcher #{item['id']} is on: {desc} (checks this tab every 30 s, no AI tokens while waiting).{note}"
        needle = str(a).strip().strip("\"'")
        if len(needle) < 2 or len(needle) > 160:
            return "Tell me a short piece of text to watch for (2-160 characters)."
        expr = "document.body.innerText.toLowerCase().includes(" + json.dumps(needle.lower()) + ")"
        try:
            item = m.add_page_watcher(f'Page shows "{needle}"', expr, tab["id"], tab.get("url", ""),
                                      tab.get("title", ""), interval=30)
        except Exception as e:
            return f"I couldn't add that watcher: {e}"
        return f"Watcher #{item['id']} is on: tell you when this page shows \"{needle}\" (checks every 30 s, no AI tokens).{note}"
    return "I don't know that watch command."


def _plugin_example(plugin_id: str) -> str:
    return {"unit_converter": "convert 5 km to miles", "word_tools": "word count", "dice_roll": "roll a dice"}.get(plugin_id, "")


def _run_plugins(data, agent) -> str:
    from . import plugins
    action, arg = data
    if action == "reload":
        n = plugins.load_all(force=True)
        names = ", ".join(c["name"] for c in plugins.commands())
        return f"Reloaded {len(plugins.installed())} plugin(s) with {n} command(s)" + (f": {names}." if names else ".")
    if action == "store":
        rows = plugins.store_catalog()
        if not rows:
            return "The plugin store is empty."
        lines = ["Plugin store:"]
        for m in rows:
            perms = ", ".join(m["permissions"]) or "none"
            lines.append(f"- {m['name']} ({m['id']}) v{m['version']} — {m['description']} "
                         f"[{'installed' if m['installed'] else 'not installed'}; permissions: {perms}]")
        lines.append("Say: install plugin <name>")
        return "\n".join(lines)
    if action == "list":
        rows = plugins.installed()
        if not rows:
            return "No plugins installed. Say 'plugin store' to see available plugins."
        cmds = plugins.commands()
        lines = [f"Installed plugins ({len(rows)}):"]
        for m in rows:
            n = sum(1 for c in cmds if c["plugin_id"] == m["id"])
            perms = ", ".join(m["permissions"]) or "none"
            lines.append(f"- {m['name']} ({m['id']}) v{m['version']} — {n} command(s); permissions: {perms}")
        return "\n".join(lines)
    if action == "install":
        try:
            manifest, _src = plugins.resolve_install(arg)
        except Exception as e:
            return f"I couldn't find that plugin: {str(e)[:160]}"
        perms = ", ".join(manifest.get("permissions") or []) or "no extra permissions"
        question = (f"Install plugin '{manifest['name']}' v{manifest['version']}? It runs local Python code with "
                    f"permissions: {perms}.")
        if hasattr(agent, "confirm") and not agent.confirm(question):
            return "Cancelled. Plugin not installed."
        try:
            m = plugins.install(arg)
        except Exception as e:
            return f"Installing the plugin failed: {str(e)[:160]}"
        cmds = [c["name"] for c in plugins.commands(m["id"])]
        example = _plugin_example(m["id"])
        return (f"Installed plugin '{m['name']}' v{m['version']} (permissions: {perms}). "
                f"Commands: {', '.join(cmds) or 'none'}." + (f" Try: {example}" if example else ""))
    if action == "uninstall":
        ok, name = plugins.uninstall(arg)
        return f"Uninstalled plugin '{name}'." if ok else f"I couldn't find an installed plugin called '{arg}'."
    return "I don't know that plugin command."


def run(plan, agent):
    kind, data = plan
    if agent is not None and getattr(agent, "stop_event", None) is not None and agent.stop_event.is_set():
        return "Stopped."
    if kind == "invalid":
        return data
    if kind == "answer":
        return data
    if kind == "launch":
        return launch.launch(data)
    if kind == "selection":
        from . import selection
        return selection.run(data, agent)
    if kind == "vault":
        return _run_vault(data, agent)
    if kind == "evolve":
        from . import evolve as _evolve
        res = _evolve.run_action(data[0], data[1] if len(data) > 1 else None)
        return res.get("message") or ("Done." if res.get("ok") else f"Memory action failed: {res.get('error', '')}")
    if kind == "files":
        from . import undo as undo_mod
        action, a, b = data
        try:
            if action == "undo":
                tx = undo_mod.undo_last()
                return (f"Undid '{tx['label']}' from {tx['time']} ({len(tx.get('items', []))} path(s) restored)."
                        if tx else "There is nothing to undo.")
            if action == "organize":
                return undo_mod.organize_downloads()
            if action == "move":
                return undo_mod.move(a, b)
            if action == "copy":
                return undo_mod.copy(a, b)
            if action == "rename":
                return undo_mod.rename(a, b)
            if action == "delete":
                if not agent.confirm(f"Delete file '{a}'? A backup is kept so 'undo' can restore it."):
                    return "Cancelled. Nothing was deleted."
                return undo_mod.delete(a)
        except Exception as e:
            return f"I couldn't finish that file action: {str(e)[:160]}"
    if kind == "plugins":
        return _run_plugins(data, agent)
    if kind == "plugin":
        from . import plugins
        return plugins.run(data, agent)
    if kind == "dashboard":
        from . import dashboard as dash
        action = data[0]
        try:
            if action == "alias":
                phrase = dash.learn_alias(data[1], data[2])
                return f"Learned shortcut: '{phrase}' → {data[2]}. Say '{phrase}' any time."
            if action == "forget_alias":
                return (f"Forgot shortcut '{data[1].strip()}'." if dash.forget_alias(data[1])
                        else f"I had no shortcut called '{data[1].strip()}'.")
            if action == "learned":
                return dash.learned_text()
            if action == "open":
                return dash.open_dashboard()
            if action == "tasks":
                return dash.tasks_text()
        except Exception as e:
            return f"I couldn't update the dashboard: {str(e)[:160]}"
    if kind == "missions":
        from . import features as _feat, missions as _ms
        if not _feat.on("missions"):
            return "Missions off hain (Settings → Features → Missions)."
        act, mdata = data if isinstance(data, tuple) and len(data) == 2 else (data, None)
        try:
            if act == "list":
                return _ms.text()
            if act == "add":
                nm, body = mdata
                m = _ms.create_from_text(nm, body)
                nxt = (f" · next {_ms.when_text(m['next_run'])}" if m.get("next_run") else "")
                return (f"Mission #{m['id']} '{m['name']}' saved" + nxt + ". Run now: 'run mission " + m["name"][:40]
                        + "'; manage in Dashboard → Today → Missions.")
            if act == "run":
                res = _ms.run_now(mdata)
                return res.get("message") or res.get("error") or "Mission could not run."
            if act == "delete":
                res = _ms.remove(mdata)
                return f"Mission '{res['name']}' deleted." if res.get("ok") else (res.get("error") or "Mission not found.")
            if act in ("pause", "resume"):
                res = (_ms.pause if act == "pause" else _ms.resume)(mdata)
                return (f"Mission '{res['name']}' is {res['status']}." if res.get("ok")
                        else (res.get("error") or "Mission not found."))
        except Exception as e:
            return f"Mission failed: {e}"
        return _ms.text()
    if kind == "research":
        from . import features as _feat, research as _rs
        if not _feat.on("creation_studio"):
            return "Creation Studio off hai (Settings → Features → Creation Studio)."
        res = _rs.research(data)
        return res.get("text") or res.get("error") or "Research failed."
    if kind == "imagegen":
        from . import features as _feat, imagegen as _ig
        if not _feat.on("creation_studio"):
            return "Creation Studio off hai (Settings → Features → Creation Studio)."
        res = _ig.edit(data[1], data[2]) if data and data[0] == "edit" else _ig.generate(data[1] if data and len(data) > 1 else "")
        return res.get("text") or res.get("error") or "Image studio failed."
    if kind == "analysis":
        from . import analysis as _an, features as _feat
        if not _feat.on("creation_studio"):
            return "Creation Studio off hai (Settings → Features → Creation Studio)."
        res = _an.analyze(data)
        return res.get("text") or res.get("error") or "Analysis failed."
    try:
        from . import commands as _commands
        if kind in _commands.KINDS:
            return _commands.run(plan, agent)
    except Exception as e:
        return f"That command failed: {type(e).__name__}: {str(e)[:160]}"
    browser = getattr(agent, "browser", None)
    if kind == "docops":
        from . import docops
        return docops.run(data[0], data[1], data[2] if len(data) > 2 else None)
    if kind == "receipts":
        from . import receipts
        return receipts.run(data[0], data[1])
    if kind == "meeting_actions":
        from . import meeting
        res = meeting.write_actions()
        if not res.get("ok"):
            return str(res.get("error") or "Meeting actions nahi mile.")
        return f"{len(res['actions'])} action item(s) → {res['path']}\n" + "\n".join(f"- [ ] {a}" for a in res["actions"][:8])
    if kind == "meshvpn":
        from . import meshvpn
        return meshvpn.summary()
    if kind == "tts_status":
        from . import piper_tts
        return piper_tts.summary()
    if kind == "ptt_status":
        from . import ptt
        import os as _os
        spec = (_os.environ.get("VANI_PTT_HOTKEY") or "").strip()
        return ptt.status_text(active=bool(spec), spec=spec)
    if kind == "voice_enroll":
        from . import voice_onboard
        res = voice_onboard.enroll_guided()
        return str(res.get("message") or res.get("error") or "Voice onboarding fail.")
    if kind == "meeting_reminders":
        from . import meeting
        res = meeting.actions_to_reminders()
        if not res.get("ok"):
            return str(res.get("error") or "Meeting action reminders set nahi hue.")
        lines = [f"{len(res['reminders'])} reminder(s) set — actions: {res['path']}"]
        for r in res["reminders"][:8]:
            lines.append(f"- {time.strftime('%d %b %H:%M', time.localtime(r['due']))} · {r['action'][:110]}")
        return "\n".join(lines)
    if kind == "taskrunner":
        from . import taskrunner
        act = data[0] if data else "status"
        if act == "install":
            res = taskrunner.install()
            return (f"Task Scheduler install ✓ ({res.get('task')}, every {res.get('minutes')} min) — tray app band ho to bhi due schedules chalenge."
                    if res.get("ok") else f"Task Scheduler install fail: {res.get('error')}")
        if act == "remove":
            res = taskrunner.remove()
            return (f"Task Scheduler task '{res.get('task')}' hata diya." if res.get("ok")
                    else f"Task Scheduler remove fail: {res.get('error')}")
        return taskrunner.summary()
    if kind == "arena_copilot":
        from . import arena_copilot
        return arena_copilot.prepare(data or "").get("text", "")
    if kind == "securefile":
        from . import secure_store
        act = data[0] if data else "encrypt"
        path = data[1] if len(data) > 1 else ""
        res = secure_store.encrypt_path(path) if act == "encrypt" else secure_store.decrypt_path(path)
        return str(res.get("message") or res.get("error") or "secure file fail")
    if kind == "ai_brain":
        from . import brain
        act = data[0] if data else "status"
        if act in ("auto", "strong", "free", "offline"):
            cfg = brain.save({"mode": act})
            return f"AI Brain mode → {cfg['mode']}. " + brain.summary(cfg)
        if act == "multi_on":
            cfg = brain.save({"multi_agent": True}); return "Multi-agent team ON. " + brain.summary(cfg)
        if act == "multi_off":
            cfg = brain.save({"multi_agent": False}); return "Multi-agent team OFF (single agent). " + brain.summary(cfg)
        return brain.summary()
    if kind == "activity_stats":
        from . import activity_stats
        return activity_stats.text()
    if kind == "workflow":
        return _run_workflow(data, agent)
    if kind == "watch":
        return _run_watch(data, agent)
    if kind == "study":
        from . import study
        if browser is None:
            return "Open a webpage or YouTube lecture first."
        return study.run(data[0], data[1], agent)
    if kind == "meeting":
        if hasattr(agent, "_meeting_command"):
            return agent._meeting_command(data)
        from . import meeting
        return meeting.open_latest() if data == "open_latest" else (
            "Meeting mode is controlled by the Deep tray app. Say: start meeting mode.")
    if kind == "briefing":
        from . import briefing
        return briefing.morning_briefing()["text"]
    if kind == "codepair":
        from . import codepair
        action = data[0]
        try:
            if action == "tests":
                return codepair.summarize_tests(codepair.run_tests())
            if action == "diff":
                return codepair.review_diff()
            if action == "gitstatus":
                return codepair.git_status()
            if action == "explain":
                return codepair.explain_error()
        except Exception as e:
            return f"Coding helper failed: {type(e).__name__}: {str(e)[:160]}"
    if kind == "voicegame":
        from . import voicegames as _vg
        from . import features as _feat
        if not _feat.on("voice_games"):
            return "Voice games off hain (Settings → Features)."
        action, val = data
        try:
            if action == "start":
                return _vg.start(val)
            if action == "stop":
                return _vg.stop()
            return _vg.handle(val or "")
        except Exception as e:
            return f"Voice game failed: {type(e).__name__}: {str(e)[:160]}"
    if kind == "wellness":
        from . import wellness as _well
        action = data[0]
        try:
            if action == "stats":
                return _well.text()
            if action == "break":
                return _well.take_break()
            if action == "pause":
                _well.pause(True); return "Wellness reminders paused."
            if action == "resume":
                _well.pause(False); return "Wellness reminders resumed."
        except Exception as e:
            return f"Wellness failed: {type(e).__name__}: {str(e)[:140]}"
    if kind == "modes":
        from . import modes as _modes
        action, val = data
        try:
            if action == "status":
                s = _modes.snapshot()
                return f"Mode: {s['mode']} (auto: {s['auto']}) · DND: {'on' if s['dnd'] else 'off'}."
            s = _modes.set_manual(val, 30)
            return f"Mode set: {s['mode']} (30 min)" + (" — notifications muted (DND)." if s["dnd"] else ".")
        except Exception as e:
            return f"Mode change failed: {type(e).__name__}: {str(e)[:160]}"
    if kind == "brain":
        from . import second_brain as sb
        action = data[0]
        val = data[1] if len(data) > 1 else None
        if action == "index":
            try:
                res = sb.index_all()
            except Exception as e:
                return f"I couldn't update the second brain: {str(e)[:160]}"
            extra = f", {res.get('skipped', 0)} skipped" if res.get("skipped") else ""
            return (f"Second brain updated: {res.get('files', 0)} file(s) scanned, {res.get('units', 0)} document(s) "
                    f"changed{extra}, {res.get('history', 0)} Chrome history entries, {res.get('vault', 0)} memories.")
        if action == "stats":
            return sb.stats_text()
        if action == "search":
            return sb.format_results(val, sb.search(val))
        if action == "refresh":
            res = sb.refresh_all_web()
            if not (res.get("refreshed") or res.get("failed")):
                return "No GitHub or website sources to refresh in your second brain."
            msg = f"Refreshed {res.get('refreshed', 0)} web source(s)"
            if res.get("failed"):
                msg += f", {res['failed']} failed"
            errs = [f"{r.get('title')}: {r.get('error')}" for r in res.get("results", []) if not r.get("ok")]
            return msg + (" — " + "; ".join(errs[:2]) if errs else "") + "."
        if action == "add_github":
            spec = val
            if spec == "__current__":
                spec = _current_url(agent)
                if "github.com" not in spec:
                    return ("Open the GitHub repository in Chrome first, or say: add github repo owner/repo "
                            "to my brain.")
            try:
                res = sb.add_github_repo(spec)
            except Exception as e:
                return f"I couldn't add that GitHub repo: {str(e)[:160]}"
            return (f"Added GitHub repo {res['title']} to your second brain: {res.get('docs', 0)} document(s) "
                    f"indexed" + (f", {res.get('files', 0)} source file(s)" if res.get("files") else "") + ".")
        if action == "add_pdf":
            try:
                if val == "__current__":
                    url = _current_url(agent)
                    if not urlsplit(url).path.lower().endswith(".pdf"):
                        return ("Open a PDF link in Chrome first, or say: attach PDF "
                                "C:\\path\\file.pdf to my brain.")
                    _status, raw, _headers = sb._http_get(url, timeout=30)
                    name = urlsplit(url).path.rsplit("/", 1)[-1] or "web.pdf"
                    res = sb.add_pdf_bytes(name, raw)
                else:
                    res = sb.add_pdf_path(val)
            except Exception as e:
                return f"I couldn't attach that PDF: {str(e)[:160]}"
            extra = f", OCR on {res.get('ocr_pages')} page(s)" if res.get("ocr_pages") else ""
            return (f"Attached PDF {res.get('title', val)} to your second brain: {res.get('pages', 0)} page(s) "
                    f"indexed{extra}.")
    if kind == "sites":
        count = 0
        reuse = getattr(browser, "open_site", None)
        opener = reuse if callable(reuse) else browser.new_tab
        for url in data:
            if agent.stop_event.is_set():
                return f"Stopped after opening {count} tabs."
            try:
                result = opener(url)
            except Exception as e:
                return f"Opened {count} tabs. The next address failed: {str(e)[:100]}"
            if str(result).startswith("FAILED"):
                return f"Opened {count} tabs. The next address failed."
            count += 1
        return "Opened " + ", ".join(urlsplit(u).hostname for u in data) + " in Chrome."
    if kind == "search":
        label, url, query = data
        try:
            reuse = getattr(browser, "open_site", None)
            result = reuse(url) if callable(reuse) else browser.new_tab(url)
        except Exception as e:
            return f"Couldn't open the {label} search: {str(e)[:100]}"
        if str(result).startswith("FAILED"):
            return f"Couldn't open the {label} search in Chrome."
        return f"Opened a {label} search for '{query}' in Chrome."
    if kind == "tab":
        with FOCUS:
            if agent.stop_event.is_set():
                return "Stopped."
            try:
                return _tab_action(browser, data)
            except Exception as e:
                return f"Couldn't {data[0]} the tab: {str(e)[:120]}"
    if kind == "transfer":
        # CDP-only and tab-checked: no focus steal, so it never blocks an unrelated Windows-app task.
        if not hasattr(browser, "_call_raw"):
            return "This needs Deep Bridge in your everyday Chrome profile."
        return transfer(browser, data, agent)
    if kind == "game":
        if not hasattr(browser, "_call_raw"):
            return "This needs Deep Bridge in your everyday Chrome profile."
        with FOCUS:
            if agent.stop_event.is_set():
                return "Stopped."
            from .gamepad import play
            return play(browser, data, agent.stop_event)
    return None
