"""Job & internship tracker + resume tailoring and cover letters (uses My Profile and the AI fallback chain).

Applications are stored locally in %LOCALAPPDATA%\\Vani\\jobs.db (SQLite). Tailored resumes and cover
letters are saved under %LOCALAPPDATA%\\Vani\\career\\. Without an AI brain available, a deterministic
keyword-matching draft is produced from My Profile so the feature still works offline.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path

from . import features
from .vault import data_dir

DB = data_dir() / "jobs.db"
CAREER_DIR = data_dir() / "career"
STATUSES = ("saved", "applied", "interview", "offer", "rejected", "withdrawn")


def _connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=15)
    con.execute("CREATE TABLE IF NOT EXISTS applications (id INTEGER PRIMARY KEY AUTOINCREMENT, company TEXT NOT NULL, "
                "role TEXT NOT NULL, url TEXT DEFAULT '', status TEXT DEFAULT 'applied', location TEXT DEFAULT '', "
                "salary TEXT DEFAULT '', notes TEXT DEFAULT '', applied_at TEXT, updated_at TEXT)")
    return con


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def add_application(company: str, role: str, url: str = "", status: str = "applied", location: str = "",
                    salary: str = "", notes: str = "") -> dict:
    company, role = (company or "").strip()[:120], (role or "").strip()[:120]
    if not company or not role:
        raise ValueError("Tell me the company and the role, e.g. 'I applied to Software Intern at Acme Corp'.")
    status = (status or "applied").strip().lower()
    if status not in STATUSES:
        raise ValueError("Status must be one of: " + ", ".join(STATUSES))
    con = _connect()
    try:
        now = _now()
        cur = con.execute("INSERT INTO applications(company,role,url,status,location,salary,notes,applied_at,updated_at) "
                          "VALUES(?,?,?,?,?,?,?,?,?)", (company, role, (url or "")[:400], status, (location or "")[:120],
                                                        (salary or "")[:80], (notes or "")[:600], now, now))
        con.commit()
        return {"id": int(cur.lastrowid), "company": company, "role": role, "status": status, "url": url,
                "location": location, "salary": salary, "notes": notes, "applied_at": now, "updated_at": now}
    finally:
        con.close()


def list_applications(status: str | None = None) -> list[dict]:
    con = _connect()
    try:
        cols = "id,company,role,url,status,location,salary,notes,applied_at,updated_at"
        if status:
            rows = con.execute(f"SELECT {cols} FROM applications WHERE status=? ORDER BY id DESC", (status,)).fetchall()
        else:
            rows = con.execute(f"SELECT {cols} FROM applications ORDER BY id DESC").fetchall()
    finally:
        con.close()
    return [dict(zip(cols.split(","), r)) for r in rows]


def update_application(app_id: int, status: str | None = None, notes: str | None = None,
                       salary: str | None = None) -> dict | None:
    sets, vals = ["updated_at=?"], [_now()]
    if status is not None:
        status = status.strip().lower()
        if status not in STATUSES:
            raise ValueError("Status must be one of: " + ", ".join(STATUSES))
        sets.append("status=?"); vals.append(status)
    if notes is not None:
        sets.append("notes=?"); vals.append(notes[:600])
    if salary is not None:
        sets.append("salary=?"); vals.append(salary[:80])
    con = _connect()
    try:
        cur = con.execute(f"UPDATE applications SET {', '.join(sets)} WHERE id=?", (*vals, int(app_id)))
        con.commit()
        if not cur.rowcount:
            return None
        row = con.execute("SELECT id,company,role,url,status,location,salary,notes,applied_at,updated_at FROM applications "
                          "WHERE id=?", (int(app_id),)).fetchone()
        return dict(zip(("id", "company", "role", "url", "status", "location", "salary", "notes", "applied_at",
                         "updated_at"), row))
    finally:
        con.close()


def delete_application(app_id: int) -> bool:
    """Remove one tracked job application by id."""
    con = _connect()
    try:
        cur = con.execute("DELETE FROM applications WHERE id=?", (int(app_id),))
        con.commit()
        return bool(cur.rowcount)
    finally:
        con.close()


def stats() -> dict:
    rows = list_applications()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"total": len(rows), "by_status": counts,
            "interviews": counts.get("interview", 0) + counts.get("offer", 0), "offers": counts.get("offer", 0)}


def applications_text(status: str | None = None) -> str:
    rows = list_applications(status)
    st = stats()
    if not rows:
        return ("No job applications tracked yet. Say: 'I applied to Web Developer Intern at Acme' or "
                "'track job Senior Python Developer at Beta Ltd'.")
    lines = [f"Job applications ({len(rows)} shown, {st['total']} total; interviews: {st['interviews']}, offers: {st['offers']}):"]
    for r in rows[:25]:
        extra = " · ".join(x for x in (r["location"], r["salary"], r["url"][:50]) if x)
        lines.append(f"- #{r['id']} [{r['status']}] {r['role']} at {r['company']} — {r['applied_at'][:10]}"
                     + (f" ({extra})" if extra else ""))
        if r["notes"]:
            lines.append(f"    note: {r['notes'][:120]}")
    return "\n".join(lines)


def _profile_dict() -> dict[str, str]:
    from . import profile
    return profile.get_profile()


def _keywords(text: str) -> list[str]:
    stop = {"the", "and", "for", "with", "you", "your", "our", "are", "will", "have", "this", "that", "from", "into",
            "job", "role", "team", "work", "work.", "experience", "strong", "skills", "ability", "including", "about",
            "who", "what", "can", "plus", "must", "should", "need", "looking", "ideal", "candidate", "responsibilities",
            "requirements", "preferred", "qualifications", "description"}
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{1,}", text or "")
    out, seen = [], set()
    for w in words:
        k = w.lower().strip(".,;:()")
        if len(k) < 2 or k in stop or k in seen:
            continue
        # keep technical-looking words/terms
        if (any(c.isupper() for c in w[1:]) or any(c in w for c in "+#./-") or k in {
                "python", "java", "javascript", "typescript", "sql", "react", "node", "django", "flask", "fastapi",
                "aws", "azure", "gcp", "docker", "kubernetes", "git", "linux", "pandas", "numpy", "machine", "learning",
                "data", "analysis", "api", "rest", "html", "css", "mongodb", "postgres", "mysql", "c++", "c#", "excel",
                "figma", "testing", "pytest", "agile", "communication", "leadership", "intern", "internship", "design",
                "backend", "frontend", "full", "stack", "developer", "software", "engineer", "devops", "cloud", "ai",
                "llm", "nlp", "computer", "vision", "cyber", "security", "android", "ios", "flutter", "rust", "go"}):
            seen.add(k)
            out.append(w.strip(".,;:()"))
    return out[:24]


def _page_text(agent) -> str:
    if agent is None:
        return ""
    try:
        b = getattr(agent, "browser", None)
        if b is not None and hasattr(b, "read_page"):
            return str(b.read_page() or "")
    except Exception as e:
        print(f"[career] read_page: {e}")
    return ""


def _ai(agent, system: str, user: str, max_tokens: int = 800) -> str:
    if agent is None or getattr(agent, "backends", None) is None:
        return ""
    try:
        from . import llm_util
        if llm_util.blocked():
            return ""
        return llm_util.chat(agent, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                             max_tokens=max_tokens, temperature=0.3).strip()
    except Exception as e:
        print(f"[career] AI failed: {str(e)[:120]}")
        return ""


def _profile_block(p: dict[str, str]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in p.items() if v)


def _save(name: str, text: str) -> Path:
    CAREER_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")[:60] or "draft"
    path = CAREER_DIR / f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    path.write_text(text, encoding="utf-8")
    return path


def _overlap(jd: str, profile: dict[str, str]) -> tuple[list[str], list[str]]:
    have = " ".join(profile.values()).lower()
    kws = _keywords(jd)
    matched = [k for k in kws if re.search(r"(?<![a-z])" + re.escape(k.lower()) + r"(?![a-z])", have)]
    missing = [k for k in kws if k not in matched]
    return matched[:14], missing[:10]


def tailor_resume(jd_text: str, agent=None, company: str = "", role: str = "", save: bool = True) -> str:
    """Tailored resume suggestions: summary, relevant skills and bullets (AI when available, else keyword match)."""
    if not features.on("job_tracker"):
        return "Job tracker is off. Turn it on in Settings → Features."
    jd = (jd_text or "").strip()
    if not jd:
        return "Give me the job description (paste it or say 'for this page')."
    p = _profile_dict()
    if not p:
        return "Save your profile first: say 'my name is …', 'my skills are …', 'my college is …'."
    matched, missing = _overlap(jd, p)
    ai = _ai(agent,
             "You are a career coach writing a tailored resume for the user from their saved profile. Use ONLY facts "
             "in the profile (never invent employers, degrees or dates). Return markdown with sections: Tailored "
             "Summary (2 lines), Top Skills (ordered, only real ones from the profile), 4-6 Resume Bullets (action + "
             "skills + measurable result if given), Keywords to add honestly. Concise, no fluff.",
             f"Profile:\n{_profile_block(p)}\n\nTarget role: {role}\nCompany: {company}\n\nJob description:\n{jd[:6000]}",
             max_tokens=800)
    if ai:
        body = ai
        engine = "AI-tailored"
    else:
        skills = p.get("skills", "")
        lines = [f"# Tailored resume — {role or 'target role'}{(' at ' + company) if company else ''}",
                 "", "## Summary", f"{p.get('name', 'Candidate')} — {p.get('headline') or p.get('degree', '') + ' ' + p.get('branch', '')}".strip()
                 + (f", skilled in {skills}." if skills else "."), "", "## Top Skills",
                 ", ".join(matched or [s.strip() for s in skills.split(",") if s.strip()][:12]) or "(add skills to My Profile)",
                 "", "## Resume bullets to emphasize"]
        for k in (matched[:5] or ["your strongest projects"]):
            lines.append(f"- Built and used {k} in a real project; describe the result and scale honestly.")
        if missing:
            lines += ["", "## Keywords in the job ad not found in your profile (add only if true)", ", ".join(missing)]
        body = "\n".join(lines)
        engine = "keyword-match (local, no AI used)"
    header = f"# Tailored resume — {role or 'target role'}{(' at ' + company) if company else ''}\n\n"
    if not body.lstrip().startswith("#"):
        body = header + body
    path = _save(f"resume-{company or role or 'tailored'}", body)
    return f"{body.strip()}\n\n({engine}; saved to {path})"


def cover_letter(jd_text: str, agent=None, company: str = "", role: str = "", save: bool = True) -> str:
    if not features.on("job_tracker"):
        return "Job tracker is off. Turn it on in Settings → Features."
    jd = (jd_text or "").strip()
    if not jd:
        return "Give me the job description (paste it or say 'for this page')."
    p = _profile_dict()
    if not p:
        return "Save your profile first: say 'my name is …', 'my skills are …', 'my college is …'."
    matched, _ = _overlap(jd, p)
    ai = _ai(agent,
             "You write a concise, honest cover letter (under 220 words) for the user from their saved profile. Never "
             "invent experience. Plain text, warm and specific, mention the company and role, 2-3 real strengths, "
             "end with a short closing. No placeholders like [Company].",
             f"Profile:\n{_profile_block(p)}\n\nCompany: {company or '(the company in the ad)'}\nRole: {role}\n\n"
             f"Job description:\n{jd[:6000]}", max_tokens=500)
    if not ai:
        name = p.get("name", "Candidate")
        skills = p.get("skills", "") or ", ".join(matched)
        edu = ", ".join(x for x in (p.get("degree", ""), p.get("branch", ""), p.get("college", "")) if x)
        ai = (f"Dear Hiring Team{f' at {company}' if company else ''},\n\n"
              f"I am {name}" + (f", a {edu} student" if edu else "") + f", and I am excited to apply for "
              f"{role or 'this role'}. My work focuses on {skills or 'building practical software'}, and I enjoy "
              "turning problems into simple, reliable solutions.\n\n"
              f"I am drawn to {company or 'your team'} because the role asks for exactly the kind of careful, "
              "hands-on work I want to do. I would welcome the chance to contribute and learn.\n\n"
              "Thank you for your time and consideration.\n\nSincerely,\n"
              f"{name}\n" + "\n".join(x for x in (p.get("email", ""), p.get("phone", ""), p.get("linkedin", "")) if x))
    path = _save(f"cover-{company or role or 'letter'}", ai)
    return f"{ai.strip()}\n\n(saved to {path})"


def _name_from_jd(text: str, company: str, role: str) -> tuple[str, str]:
    t = (text or "").strip()
    c, r = (company or "").strip(), (role or "").strip()
    m = re.search(r"(?i)\b(?:role|position|job title|hiring(?: for)?|opening(?: for)?)\s*[:\-]?\s*"
                  r"([A-Za-z][A-Za-z/+. ]{2,50}?)(?:\s+(?:at|with|@)\s+([A-Z][A-Za-z0-9&.\- ]{1,40}))?(?=[.,\n;]|$)", t)
    if m:
        if not r:
            r = m.group(1).strip()
        if not c and m.group(2):
            c = m.group(2).strip().rstrip(".")
    if not c:
        m2 = re.search(r"(?i)\b(?:at|with|join)\s+([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3})", t)
        if m2:
            c = m2.group(1).strip().rstrip(".")
    return c[:80], r[:80]


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    if not features.on("job_tracker"):
        return "Job tracker is off. Turn it on in Settings → Features."
    try:
        if action == "list":
            return applications_text(None)
        if action == "add":
            company, role = (arg or ""), (extra or "")
            if company and not role:
                company, role = (extra or ""), company  # tolerate swapped order handled by caller
            a = add_application(company, role)
            return f"Tracked application #{a['id']}: {a['role']} at {a['company']} ({a['status']})."
        if action == "update":
            a = update_application(int(arg or 0), status=extra or None)
            return f"Updated #{a['id']} {a['role']} at {a['company']} → {a['status']}." if a else "No application with that id."
        if action == "stats":
            s = stats()
            return (f"Job tracker: {s['total']} application(s) — " +
                    ", ".join(f"{k}: {v}" for k, v in s["by_status"].items()) +
                    f". Interviews/offers: {s['interviews']}/{s['offers']}.")
        if action in ("tailor", "tailor_page", "cover", "cover_page"):
            jd = arg or ""
            if action.endswith("_page"):
                jd = _page_text(agent)
                if not jd.strip():
                    return "I couldn't read this page's text. Paste the job description instead."
            c, r = _name_from_jd(jd, "", "")
            return tailor_resume(jd, agent, c, r) if action.startswith("tailor") else cover_letter(jd, agent, c, r)
    except Exception as e:
        return f"Job tracker failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that job command."
