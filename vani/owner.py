"""The owner's profile, personal facts and greeting (configurable; no private data in the repo).

Deep is a personal AI agent: the person who installs and runs Deep is its owner. Out of the box this module
holds a generic template profile (placeholders only), so the public repository contains no private contact
details, CV or employer history. Make it yours in any one of these ways:

* Set ``VANI_OWNER_PROFILE=C:/path/to/owner_profile.json`` in ``.env`` to load a local JSON profile (kept
  outside git). Keys: ``name``, ``first``, ``creator``, ``website``, ``role``, ``tagline``, ``cv_path``,
  ``profile`` (dict of form-autofill fields), ``owner_facts`` (dict of ``owner.*`` facts), ``cv_text``,
  ``website_text``. See ``docs/OWNER_PROFILE.md`` for a ready-to-edit template.
* Or set individual ``VANI_OWNER_*`` environment variables in ``.env`` (name, first name, email, phone,
  address, city, state, pincode, country, college, degree, role, website, tagline, skills, summary,
  experience, education, certifications, achievements, projects, CV path, ...).
* Or edit the profile fields in the dashboard after the first run (stored in the local vault).

The module seeds the profile into the encrypted DPAPI memory vault (only missing keys; never overwriting
later user edits), indexes the CV/website text in the local Second Brain, and provides owner context to
voice/agent prompts, autofill and the dashboard portal. Everything stays local; nothing is sent by itself.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:  # make values from .env available even if this module is imported before vani.config.load_config()
    if not os.environ.get("PYTHON_DOTENV_DISABLED"):
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
except Exception:
    pass


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _data_dir() -> Path:
    base = os.environ.get("VANI_DATA_DIR")
    return Path(base) if base else Path(os.environ.get("LOCALAPPDATA", ".")) / "Vani"


# ---- template defaults (env overrides; a VANI_OWNER_PROFILE JSON can replace everything below) ----
OWNER_NAME = _env("VANI_OWNER_NAME", "Deepanshu Sharma") or "Deepanshu Sharma"
OWNER_FIRST = _env("VANI_OWNER_FIRST", OWNER_NAME.split()[0] if OWNER_NAME.split() else OWNER_NAME) or OWNER_NAME
OWNER_CREATOR = _env("VANI_OWNER_CREATOR", OWNER_NAME) or OWNER_NAME
OWNER_WEBSITE = _env("VANI_OWNER_WEBSITE", "https://example.com") or "https://example.com"
OWNER_ROLE = _env("VANI_OWNER_ROLE", "Personal AI assistant user") or "Personal AI assistant user"
OWNER_TAGLINE = _env("VANI_OWNER_TAGLINE", "Using Deep as my personal AI agent.") or "Using Deep as my personal AI agent."
GREETING = f"Hello {OWNER_FIRST}, how are you? I'm created by you. What kind of help do you need today?"
CV_DEFAULT_PATH = _env("VANI_OWNER_CV", "")

_EMAIL = _env("VANI_OWNER_EMAIL", "owner@example.com") or "owner@example.com"
_PHONE = _env("VANI_OWNER_PHONE", "+91 90000 00000") or "+91 90000 00000"
_ADDRESS = _env("VANI_OWNER_ADDRESS", "Your street address, Your City") or "Your street address, Your City"
_CITY = _env("VANI_OWNER_CITY", "Your City") or "Your City"
_STATE = _env("VANI_OWNER_STATE", "Your State") or "Your State"
_PINCODE = _env("VANI_OWNER_PINCODE", "000000") or "000000"
_COUNTRY = _env("VANI_OWNER_COUNTRY", "India") or "India"
_COLLEGE = _env("VANI_OWNER_COLLEGE", "Your College / University") or "Your College / University"
_DEGREE = _env("VANI_OWNER_DEGREE", "Your Degree") or "Your Degree"
_GENDER = _env("VANI_OWNER_GENDER", "Other") or "Other"

# Concise values used for form autofill (stored as profile.<field> in the encrypted vault). Replace these
# placeholders with your own details (env / VANI_OWNER_PROFILE JSON / edit in the dashboard) so autofill can
# fill real forms on your PC.
PROFILE_SEED: dict[str, str] = {
    "name": OWNER_NAME,
    "first_name": OWNER_FIRST,
    "last_name": " ".join(OWNER_NAME.split()[1:]),
    "email": _EMAIL,
    "phone": _PHONE,
    "address": _ADDRESS,
    "city": _CITY,
    "state": _STATE,
    "pincode": _PINCODE,
    "country": _COUNTRY,
    "gender": _GENDER,
    "age": _env("VANI_OWNER_AGE", ""),
    "nationality": _env("VANI_OWNER_NATIONALITY", ""),
    "college": _COLLEGE,
    "degree": _DEGREE,
    "branch": _env("VANI_OWNER_BRANCH", ""),
    "grad_year": _env("VANI_OWNER_GRAD_YEAR", ""),
    "skills": _env("VANI_OWNER_SKILLS", "Add your skills here (comma separated)"),
    "portfolio": OWNER_WEBSITE,
    "headline": OWNER_ROLE,
    "summary": _env("VANI_OWNER_SUMMARY", "Add a short professional summary about yourself."),
    "current_company": _env("VANI_OWNER_COMPANY", ""),
    "experience": _env("VANI_OWNER_EXPERIENCE", "Add your work experience here (company, role, dates)."),
    "education": _env("VANI_OWNER_EDUCATION", "Add your education here (degree, institution, year)."),
    "certifications": _env("VANI_OWNER_CERTIFICATIONS", "Add your certifications here."),
    "achievements": _env("VANI_OWNER_ACHIEVEMENTS", "Add your awards and achievements here."),
    "projects": _env("VANI_OWNER_PROJECTS", "Add your projects here (name and short description)."),
    "positions": _env("VANI_OWNER_POSITIONS", "Add positions of responsibility here."),
    "extracurricular": _env("VANI_OWNER_EXTRACURRICULAR", ""),
    "languages": _env("VANI_OWNER_LANGUAGES", ""),
    "tenth_score": "",
    "twelfth_score": "",
    "graduation_score": "",
    "mba_score": "",
    "mcom_score": "",
    "bcom_score": "",
    "pg_cert_score": "",
    "work_experience_months": "",
    "resume_path": CV_DEFAULT_PATH,
}

# Richer facts in the encrypted vault (owner.* keys) for questions and the portal.
OWNER_FACTS: dict[str, str] = {
    "owner.name": OWNER_NAME,
    "owner.creator": f"{OWNER_NAME} is Deep's creator, owner and user. Deep belongs to {OWNER_NAME}.",
    "owner.role": f"{OWNER_NAME} — {OWNER_ROLE}.",
    "owner.contact": (f"Email: {_EMAIL} | Phone: {_PHONE} | Address: {_ADDRESS}, {_CITY}, {_STATE} {_PINCODE}, "
                      f"{_COUNTRY}. (Template placeholders — edit your profile/owner facts or set "
                      f"VANI_OWNER_PROFILE / VANI_OWNER_* env vars to use your real details.)"),
    "owner.website": f"Personal website / portfolio: {OWNER_WEBSITE} — {OWNER_TAGLINE}",
    "owner.website_sections": ("Website sections: Profile, Experience, Projects, Skills, Contact — replace "
                               "these with your own website details."),
    "owner.skills": PROFILE_SEED["skills"],
    "owner.education": PROFILE_SEED["education"],
    "owner.experience": PROFILE_SEED["experience"],
    "owner.projects": PROFILE_SEED["projects"],
    "owner.certifications": PROFILE_SEED["certifications"],
    "owner.awards": PROFILE_SEED["achievements"],
    "owner.cv_path": CV_DEFAULT_PATH or "(not configured — set VANI_OWNER_CV or VANI_OWNER_PROFILE)",
    "owner.notes": (f"Deep is {OWNER_NAME}'s personal assistant. Always address the owner as {OWNER_FIRST}. The "
                    "profile/owner facts are placeholders until the owner fills in real details; never invent "
                    "qualifications, employers, dates or contact details beyond these facts."),
}


def _compose_cv_text() -> str:
    p = PROFILE_SEED
    return f"""{OWNER_NAME} — {OWNER_ROLE}
Email: {p["email"]} | Phone: {p["phone"]}
Address: {p["address"]}, {p["city"]}, {p["state"]} {p["pincode"]}, {p["country"]}

SUMMARY
{p["summary"]}

EDUCATION
{p["education"]}

WORK EXPERIENCE
{p["experience"]}

PROJECTS
{p["projects"]}

CERTIFICATIONS
{p["certifications"]}

AWARDS & ACHIEVEMENTS
{p["achievements"]}

SKILLS
{p["skills"]}"""


def _compose_website_text() -> str:
    p = PROFILE_SEED
    return f"""{OWNER_NAME} — Portfolio ({OWNER_WEBSITE})
Headline: {OWNER_ROLE}
Tagline: {OWNER_TAGLINE}
Summary: {p["summary"]}
Experience: {p["experience"]}
Projects: {p["projects"]}
Skills: {p["skills"]}"""


CV_TEXT = _compose_cv_text()
WEBSITE_TEXT = _compose_website_text()


def _apply_local_profile() -> None:
    """Load an optional local owner profile JSON (VANI_OWNER_PROFILE) to replace the template values."""
    global OWNER_NAME, OWNER_FIRST, OWNER_CREATOR, OWNER_WEBSITE, OWNER_ROLE, OWNER_TAGLINE, GREETING
    global CV_DEFAULT_PATH, CV_TEXT, WEBSITE_TEXT, PROFILE_SEED, OWNER_FACTS
    raw = _env("VANI_OWNER_PROFILE")
    if not raw:
        return
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = ROOT / p
    if not p.is_file():
        print(f"[owner] VANI_OWNER_PROFILE not found: {p}")
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON root must be an object")
    except Exception as e:
        print(f"[owner] VANI_OWNER_PROFILE could not be read: {e}")
        return
    for key, attr in (("name", "OWNER_NAME"), ("first", "OWNER_FIRST"), ("creator", "OWNER_CREATOR"),
                      ("website", "OWNER_WEBSITE"), ("role", "OWNER_ROLE"), ("tagline", "OWNER_TAGLINE"),
                      ("cv_path", "CV_DEFAULT_PATH")):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            globals()[attr] = val.strip()
    if not data.get("first"):
        OWNER_FIRST = OWNER_NAME.split()[0] if OWNER_NAME.split() else OWNER_NAME
    if not data.get("creator"):
        OWNER_CREATOR = OWNER_NAME
    GREETING = (f"Hello {OWNER_FIRST}, how are you? I'm created by you. What kind of help do you need today?")
    prof = data.get("profile")
    if isinstance(prof, dict):
        for k, v in prof.items():
            if isinstance(v, (str, int, float)) and str(v).strip():
                PROFILE_SEED[str(k)] = str(v)
    # Keep identity-linked profile fields in sync with the top-level identity.
    for field, value in (("name", OWNER_NAME), ("first_name", OWNER_FIRST),
                         ("last_name", " ".join(OWNER_NAME.split()[1:])), ("portfolio", OWNER_WEBSITE),
                         ("headline", OWNER_ROLE), ("resume_path", CV_DEFAULT_PATH)):
        if value:
            PROFILE_SEED[field] = value
    # Rebuild the concise owner facts from the merged profile, then apply explicit JSON overrides.
    p = PROFILE_SEED
    OWNER_FACTS.update({
        "owner.name": OWNER_NAME,
        "owner.creator": f"{OWNER_NAME} is Deep's creator, owner and user. Deep belongs to {OWNER_NAME}.",
        "owner.role": f"{OWNER_NAME} — {OWNER_ROLE}.",
        "owner.contact": (f"Email: {p.get('email', '')} | Phone: {p.get('phone', '')} | Address: "
                          f"{p.get('address', '')}, {p.get('city', '')}, {p.get('state', '')} {p.get('pincode', '')}, "
                          f"{p.get('country', '')}."),
        "owner.website": f"Personal website / portfolio: {OWNER_WEBSITE} — {OWNER_TAGLINE}",
        "owner.skills": p.get("skills", ""),
        "owner.education": p.get("education", ""),
        "owner.experience": p.get("experience", ""),
        "owner.projects": p.get("projects", ""),
        "owner.certifications": p.get("certifications", ""),
        "owner.awards": p.get("achievements", ""),
        "owner.cv_path": CV_DEFAULT_PATH or "(not configured — set VANI_OWNER_CV or VANI_OWNER_PROFILE)",
        "owner.notes": (f"Deep is {OWNER_NAME}'s personal assistant. Always address the owner as {OWNER_FIRST}. "
                        "Never invent qualifications, employers, dates or contact details beyond these facts."),
    })
    facts = data.get("owner_facts")
    if isinstance(facts, dict):
        for k, v in facts.items():
            if isinstance(v, str) and v.strip():
                OWNER_FACTS[str(k)] = v
    OWNER_FACTS["owner.name"] = OWNER_NAME
    if data.get("cv_text"):
        CV_TEXT = str(data["cv_text"])
    else:
        CV_TEXT = _compose_cv_text()
    if data.get("website_text"):
        WEBSITE_TEXT = str(data["website_text"])
    else:
        WEBSITE_TEXT = _compose_website_text()


_apply_local_profile()


def _remember_long(v, key: str, value: str, limit: int = 950) -> None:
    """Store a potentially long fact as vault entries of at most ~limit characters each."""
    text = (value or "").strip()
    if not text:
        return
    parts: list[str] = []
    while len(text) > limit:
        cut = max(text.rfind("\n", 0, limit), text.rfind(". ", 0, limit), text.rfind("; ", 0, limit))
        if cut < limit // 3:
            cut = limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        parts.append(text)
    for i, part in enumerate(parts):
        v.remember(key if i == 0 else f"{key} (part {i + 1})", part[:1000])


def seed_memory(v=None) -> dict:
    """Write missing profile.* and owner.* facts into the encrypted vault. Never overwrites user edits."""
    from . import vault
    v = v or vault.default_vault()
    existing = {k for k, _ in v.list_all(limit=2000)}
    added = 0
    for field, value in PROFILE_SEED.items():
        key = f"profile.{field}"
        if value and key not in existing:
            try:
                v.remember(key, value[:1000])
                added += 1
            except Exception as e:
                print(f"[owner] profile seed {field}: {e}")
    for key, value in OWNER_FACTS.items():
        if key not in existing and value:
            _remember_long(v, key, value)
            added += 1
    return {"added": added, "profile_fields": len(PROFILE_SEED), "owner_facts": len(OWNER_FACTS)}


def bootstrap(index: bool = True) -> dict:
    """Seed owner memory + index CV and website text into the local Second Brain (idempotent)."""
    out: dict = {"profile": {}, "second_brain": {}}
    try:
        out["profile"] = seed_memory()
    except Exception as e:
        print(f"[owner] seed memory failed: {e}")
        out["profile"] = {"error": str(e)[:160]}
    if not index:
        return out
    try:
        from . import second_brain as _sb
        _sb.ingest_text(f"{OWNER_NAME} — CV", CV_TEXT, kind="pdf", source="owner-cv", key="owner-cv")
        _sb.ingest_text(f"{OWNER_NAME} — Website", WEBSITE_TEXT, kind="web", source="owner-website",
                        key="owner-website")
        _sb.register_source("pdf", CV_DEFAULT_PATH if CV_DEFAULT_PATH and os.path.isfile(CV_DEFAULT_PATH)
                            else "owner-cv", f"{OWNER_NAME} CV", tag="owner:cv", status="ok",
                            detail="CV text in owner memory" + (" + local PDF" if CV_DEFAULT_PATH and
                                                                  os.path.isfile(CV_DEFAULT_PATH) else ""))
        _sb.register_source("url", OWNER_WEBSITE, f"{OWNER_NAME} — Website", tag="owner:website", status="ok",
                            detail="Profile and portfolio facts")
        _sb.index_vault()
        sb_txt = _sb.stats_text()
        out["second_brain"] = {"ok": True, "stats": sb_txt}
    except Exception as e:
        print(f"[owner] second brain seed failed: {e}")
        out["second_brain"] = {"ok": False, "error": str(e)[:160]}
    return out


def owner_block() -> str:
    """Short identity block appended to every Agent / Live system prompt."""
    return (
        f"OWNER: You are Deep, the personal AI agent created by and belonging to {OWNER_NAME}. Address the owner "
        f"as {OWNER_FIRST}. You know the owner's profile, website and preferences from the encrypted memory. The "
        f"owner's website: {OWNER_WEBSITE}. When the owner asks to fill any form (Google Form, job application, "
        "registration), use the profile/autofill tool or tell the system to autofill this page from the saved "
        "profile; never invent personal details that are not in the profile/CV."
    )


def greeting() -> str:
    return GREETING


def _matching_facts(query: str) -> list[str]:
    q = (query or "").lower()
    topics = [
        (("form", "autofill", "fill", "profile", "application", "apply", "details", "about me", "myself",
          "my background", "my biodata", "introduce yourself", "introduce me", "bio"), "all"),
        (("contact", "email", "phone", "mobile", "address", "where does", "live", "age", "gender"), "contact"),
        (("education", "study", "studied", "college", "university", "school", "degree", "cgpa", "marks", "academic",
          "qualification"), "education"),
        (("work", "experience", "job", "company", "career", "salary", "intern"), "experience"),
        (("skill", "skills", "excel", "power bi", "tally", "forecast", "modelling", "modeling", "gst", "roc", "ifc",
          "audit", "tax"), "skills"),
        (("project", "research", "paper", "thesis"), "projects"),
        (("certification", "certificate", "course"), "certifications"),
        (("award", "achievement", "honour", "honor"), "awards"),
        (("website", "portfolio", "site"), "website"),
        (("cv", "resume"), "cv"),
    ]
    keys: list[str] = []
    for words, facts in topics:
        if any(w in q for w in words):
            keys.extend(facts.split(",") if facts != "all" else ["", "contact", "education", "experience",
                                                                  "skills", "projects", "certifications",
                                                                  "awards", "website", "cv"])
    if not keys:
        keys = [""]
    ordered: list[str] = []
    for k in keys:
        if k not in ordered:
            ordered.append(k)
    out: list[str] = []
    for k in ordered:
        if not k:
            out.append(f"Owner: {OWNER_NAME} — {OWNER_ROLE}. Website: {OWNER_WEBSITE}. {OWNER_TAGLINE}")
        elif k == "cv":
            if CV_DEFAULT_PATH:
                out.append(f"CV file: {CV_DEFAULT_PATH} (full CV text is indexed in the Second Brain as "
                           f"'{OWNER_NAME} — CV').")
            else:
                out.append(f"CV: no local CV file configured (set VANI_OWNER_CV or VANI_OWNER_PROFILE); template "
                           f"CV text is indexed in the Second Brain as '{OWNER_NAME} — CV'.")
        else:
            out.append(f"{k.title()}: {OWNER_FACTS.get('owner.' + k, '')}")
    return out


def context_for(query: str, max_chars: int = 3200) -> str:
    """Compact owner memory block for an Agent command (identity + matching CV/website facts)."""
    lines = _matching_facts(query)
    out, total = [], 0
    for line in lines:
        if total + len(line) > max_chars:
            break
        out.append(line)
        total += len(line) + 1
    return "\n".join(out)


def portal_owner() -> dict:
    """Full owner profile for the authenticated local portal."""
    try:
        from . import profile
        prof = profile.get_profile()
    except Exception:
        prof = {}
    profile_view = {k: prof.get(k, "") for k in PROFILE_SEED}
    return {
        "name": OWNER_NAME, "first_name": OWNER_FIRST, "role": OWNER_ROLE, "website": OWNER_WEBSITE,
        "tagline": OWNER_TAGLINE, "greeting": GREETING, "cv_path": CV_DEFAULT_PATH,
        "profile": profile_view,
        "facts": {k: v for k, v in OWNER_FACTS.items()},
        "template_profile": not bool(_env("VANI_OWNER_PROFILE")),
    }
