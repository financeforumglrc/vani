"""My Profile + safe form autofill for Deep.

Your profile (name, email, phone, address, college, degree, skills, links...) lives encrypted in the local
DPAPI vault under profile.* keys. Autofill matches visible form fields to profile fields and fills them in
the active Chrome tab. Payment, bank, password, OTP and ID fields are NEVER filled (hard rule, even if a
profile value resembles one); Trust Center never_autofill / block_all rules are respected too.
"""
from __future__ import annotations

import json
import re
import time

from . import features

FIELDS: dict[str, str] = {
    "name": "Full name", "first_name": "First name", "last_name": "Last name",
    "email": "Email", "phone": "Phone / mobile", "address": "Address", "address2": "Address line 2",
    "city": "City", "state": "State", "pincode": "PIN / ZIP code", "country": "Country",
    "gender": "Gender", "age": "Age", "nationality": "Nationality",
    "college": "College / university", "degree": "Degree", "branch": "Branch / major",
    "grad_year": "Graduation year", "roll_number": "Roll / student ID", "skills": "Skills",
    "linkedin": "LinkedIn URL", "github": "GitHub URL", "portfolio": "Portfolio / website",
    "dob": "Date of birth", "headline": "Headline / current role", "summary": "Short summary",
    "current_company": "Current company", "experience": "Work experience", "education": "Education",
    "certifications": "Certifications", "achievements": "Awards / achievements", "projects": "Projects",
    "positions": "Positions of responsibility", "extracurricular": "Extracurricular activities",
    "languages": "Languages", "tenth_score": "Class X score", "twelfth_score": "Class XII score",
    "graduation_score": "Graduation score", "mba_score": "MBA score", "mcom_score": "M.Com score",
    "bcom_score": "B.Com score", "pg_cert_score": "PG certificate score",
    "work_experience_months": "Total work experience (months)", "resume_path": "Resume / CV file path",
}

_ALIASES: dict[str, str] = {
    "full name": "name", "fullname": "name", "your name": "name", "first name": "first_name", "fname": "first_name",
    "given name": "first_name", "last name": "last_name", "lname": "last_name", "surname": "last_name",
    "family name": "last_name", "mail": "email", "e-mail": "email", "e mail": "email", "email address": "email",
    "mobile": "phone",
    "phone number": "phone", "mobile number": "phone", "contact": "phone", "contact number": "phone",
    "phone no": "phone", "whatsapp number": "phone", "street": "address", "address line 1": "address", "addr": "address",
    "city": "city", "town": "city", "state": "state", "province": "state", "pin code": "pincode", "pin": "pincode",
    "zip": "pincode", "zip code": "pincode", "postal code": "pincode", "postcode": "pincode", "country": "country",
    "gender": "gender", "sex": "gender", "age": "age", "how old are you": "age", "nationality": "nationality",
    "citizenship": "nationality", "college": "college", "university": "college", "college name": "college",
    "school": "college", "institute": "college", "institution": "college", "degree": "degree", "course": "degree",
    "program": "degree", "programme": "degree", "branch": "branch", "major": "branch", "department": "branch",
    "stream": "branch", "specialization": "branch", "specialisation": "branch", "graduation year": "grad_year",
    "grad year": "grad_year", "year of graduation": "grad_year", "passout year": "grad_year",
    "passing year": "grad_year", "year of passing": "grad_year",
    "roll number": "roll_number", "roll no": "roll_number", "student id": "roll_number", "enrollment no": "roll_number",
    "skills": "skills", "skill set": "skills", "key skills": "skills", "linkedin": "linkedin",
    "linkedin url": "linkedin", "linkedin profile": "linkedin", "github": "github", "github url": "github",
    "github profile": "github", "portfolio": "portfolio", "website": "portfolio", "website url": "portfolio",
    "personal website": "portfolio", "portfolio url": "portfolio", "date of birth": "dob", "dob": "dob",
    "birthday": "dob", "headline": "headline", "title": "headline", "current role": "headline",
    "job title": "headline", "designation": "headline", "summary": "summary", "bio": "summary", "about": "summary",
    "about me": "summary", "tell me about yourself": "summary", "introduce yourself": "summary",
    "current company": "current_company", "company": "current_company", "organisation": "current_company",
    "organization": "current_company", "employer": "current_company", "current employer": "current_company",
    "work experience": "experience", "work history": "experience", "employment history": "experience",
    "experience": "experience", "education": "education", "educational qualification": "education",
    "educational qualifications": "education", "qualifications": "education", "academic background": "education",
    "academics": "education", "certifications": "certifications", "certification": "certifications",
    "certificates": "certifications", "courses and certifications": "certifications", "achievements": "achievements",
    "achievement": "achievements", "awards": "achievements", "award": "achievements", "honours": "achievements",
    "honors": "achievements", "accomplishments": "achievements", "projects": "projects", "project": "projects",
    "projects and research": "projects", "positions of responsibility": "positions", "position of responsibility": "positions",
    "leadership": "positions", "extracurricular": "extracurricular", "extracurricular activities": "extracurricular",
    "extra curricular": "extracurricular", "extra-curricular activities": "extracurricular", "languages": "languages",
    "languages known": "languages", "tenth score": "tenth_score", "class 10 score": "tenth_score",
    "class x score": "tenth_score", "10th score": "tenth_score", "10th marks": "tenth_score", "x marks": "tenth_score",
    "twelfth score": "twelfth_score", "class 12 score": "twelfth_score", "class xii score": "twelfth_score",
    "12th score": "twelfth_score", "12th marks": "twelfth_score", "xii marks": "twelfth_score",
    "graduation score": "graduation_score", "graduation percentage": "graduation_score", "mba score": "mba_score",
    "mba cgpa": "mba_score", "mcom score": "mcom_score", "m.com score": "mcom_score", "m.com cgpa": "mcom_score",
    "bcom score": "bcom_score", "b.com score": "bcom_score", "b.com cgpa": "bcom_score",
    "pg certificate score": "pg_cert_score", "pg cert score": "pg_cert_score", "total experience": "work_experience_months",
    "months of experience": "work_experience_months", "work experience months": "work_experience_months",
    "resume path": "resume_path", "resume": "resume_path", "cv": "resume_path", "cv path": "resume_path",
}

# Never filled, whatever the user saved and whatever the page calls the field.
SENSITIVE = re.compile(
    r"(?i)(password|passwd|\bpwd\b|\bpass\b|otp|one[-_ ]?time|verification code|cvv|cvc|card[-_ ]?(no|num|number)?"
    r"|credit[-_ ]?card|debit|cardholder|expiry|exp[-_ ]?date|valid[-_ ]?thru|iban|account[-_ ]?(no|num|number)"
    r"|ifsc|upi|vpa|pin\b|ssn|social[-_ ]?security|aadhaar|aadhar|pan\b|passport|routing|sort[-_ ]?code|"
    r"bank|security[-_ ]?(answer|question)|mother'?s? maiden|tax[-_ ]?id|gstin|wallet|crypto|seed[-_ ]?phrase|"
    r"recovery[-_ ]?phrase)")
_PAYMENT_HINTS = re.compile(r"(?i)(cc-number|cc-csc|cc-exp|card|pay|bank|upi)")

_JS_SCAN = r"""(() => {
  const out = [];
  const seen = new Set();
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const labelFor = el => {
    let label = '';
    if (el.id) { try { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) label = clean(l.innerText); } catch (e) {} }
    if (!label && el.closest) { const p = el.closest('label'); if (p) label = clean(p.innerText); }
    if (!label) { const lb = el.getAttribute('aria-labelledby'); if (lb) label = clean(lb.split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' ')); }
    if (!label) label = clean(el.getAttribute('aria-label') || '');
    if (!label || /^your answer$/i.test(label)) {
      const item = el.closest('div[role="listitem"]');
      if (item) { const h = item.querySelector('[role="heading"], .M7eMe, .freebirdFormviewerComponentsQuestionBaseTitle'); if (h) label = clean(h.innerText) || label; }
    }
    return label.slice(0, 160);
  };
  const els = Array.from(document.querySelectorAll('input, textarea, select'));
  for (let idx = 0; idx < els.length; idx++) {
    const el = els[idx];
    if (seen.has(el)) continue; seen.add(el);
    const st = window.getComputedStyle(el);
    if (el.disabled || el.readOnly || st.display === 'none' || st.visibility === 'hidden') continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const type = (el.getAttribute('type') || (el.tagName === 'TEXTAREA' ? 'textarea' : el.tagName === 'SELECT' ? 'select' : 'text')).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'file'].includes(type)) continue;
    const label = labelFor(el);
    let group = ''; const item = el.closest('div[role="listitem"]');
    if (item) group = clean((item.querySelector('[role="heading"], .M7eMe') || {}).innerText || '');
    let options = []; if (el.tagName === 'SELECT') options = Array.from(el.options || []).map(o => clean(o.textContent)).filter(Boolean).slice(0, 60);
    const id = 'deepfill' + idx;
    el.setAttribute('data-deep-fill', id);
    out.push({ref: id, kind: 'input', tag: el.tagName.toLowerCase(), type: type || 'text', name: el.getAttribute('name') || '',
              id: el.id || '', placeholder: el.getAttribute('placeholder') || '', autocomplete: el.getAttribute('autocomplete') || '',
              label: label, group: group.slice(0, 160), aria: el.getAttribute('aria-label') || '',
              current: (el.value || '').slice(0, 40), options: options});
  }
  // Google Forms-style custom controls (radio / checkbox groups and dropdown listboxes are divs, not inputs).
  let qi = 0;
  for (const item of Array.from(document.querySelectorAll('div[role="listitem"]'))) {
    if (!item.getClientRects().length) continue;
    const ist = window.getComputedStyle(item);
    if (ist.display === 'none' || ist.visibility === 'hidden') continue;
    const h = item.querySelector('[role="heading"], .M7eMe, .freebirdFormviewerComponentsQuestionBaseTitle');
    const q = clean(h ? h.innerText : '');
    if (!q) continue;
    const rg = item.querySelector('[role="radiogroup"], [role="group"]');
    const lb = item.querySelector('[role="listbox"]');
    if (rg) {
      const opts = Array.from(rg.querySelectorAll('[role="radio"], [role="checkbox"]')).map(o => clean(o.getAttribute('aria-label') || o.innerText || o.getAttribute('data-value') || '')).filter(Boolean).slice(0, 80);
      if (opts.length) {
        const ref = 'deepq' + qi++; item.setAttribute('data-deep-q', ref);
        out.push({ref, kind: 'choice', type: 'choice', label: q.slice(0, 160), group: q.slice(0, 160),
                  aria: q.slice(0, 160), options: opts, current: '', name: '', id: '', placeholder: '', autocomplete: ''});
      }
    } else if (lb) {
      const ref = 'deepq' + qi++; item.setAttribute('data-deep-q', ref);
      out.push({ref, kind: 'dropdown', type: 'dropdown', label: q.slice(0, 160), group: q.slice(0, 160),
                aria: q.slice(0, 160), options: [], current: clean(lb.getAttribute('aria-label') || lb.innerText || ''),
                name: '', id: '', placeholder: '', autocomplete: ''});
    }
  }
  return out;
})()"""

_JS_FILL = r"""(vals) => {
  let n = 0;
  for (const [ref, value] of Object.entries(vals)) {
    const el = document.querySelector('[data-deep-fill="' + ref + '"]');
    if (!el || el.disabled || el.readOnly) continue;
    try { el.focus({preventScroll: true}); } catch (e) {}
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    let val = value;
    if (el.tagName === 'SELECT') {
      const norm = s => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim();
      const want = norm(value);
      let opt = Array.from(el.options || []).find(o => norm(o.value) === want || norm(o.textContent) === want);
      if (!opt) opt = Array.from(el.options || []).find(o => { const t = norm(o.textContent); return t && (t.includes(want) || want.includes(t)); });
      if (opt) val = opt.value;
    }
    if (desc && desc.set) desc.set.call(el, val); else el.value = val;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    el.dispatchEvent(new Event('blur', {bubbles: true}));
    n++;
  }
  return n;
}"""

_JS_CHOICE_FILL = r"""async (wants) => {
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const norm = s => clean(s).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const score = (opt, val) => {
    const a = norm(opt), b = norm(val);
    if (!a || !b) return -1;
    if (a === b) return 100;
    if (a.includes(b) || b.includes(a)) return 70 + Math.min(a.length, b.length) / 10;
    const bt = new Set(b.split(' ').filter(Boolean));
    const hit = [...new Set(a.split(' ').filter(Boolean))].filter(w => bt.has(w)).length;
    return hit * 10;
  };
  let n = 0; const done = [];
  for (const [ref, value] of Object.entries(wants)) {
    const item = document.querySelector('[data-deep-q="' + ref + '"]');
    if (!item) continue;
    const lb = item.querySelector('[role="listbox"]');
    if (lb) {
      try { lb.click(); await new Promise(r => setTimeout(r, 300)); } catch (e) {}
      const opts = Array.from(document.querySelectorAll('[role="option"]')).filter(o => o.getClientRects().length);
      let best = null, bs = 0;
      for (const o of opts) { const s = score(o.getAttribute('aria-label') || o.innerText || o.getAttribute('data-value') || '', value); if (s > bs) { bs = s; best = o; } }
      if (best && bs >= 20) {
        try { best.click(); } catch (e) {}
        n++; done.push(clean(best.innerText || best.getAttribute('aria-label') || value).slice(0, 60));
        await new Promise(r => setTimeout(r, 150));
      } else { try { document.body.click(); } catch (e) {} }
      continue;
    }
    const opts = Array.from(item.querySelectorAll('[role="radio"], [role="checkbox"]'));
    let best = null, bs = 0;
    for (const o of opts) { const s = score(o.getAttribute('aria-label') || o.innerText || o.getAttribute('data-value') || '', value); if (s > bs) { bs = s; best = o; } }
    if (best && bs >= 20) {
      const already = best.getAttribute('aria-checked') === 'true';
      if (!already) { try { best.click(); } catch (e) {} n++; }
      done.push(clean(best.getAttribute('aria-label') || best.innerText || value).slice(0, 60));
    }
  }
  return {n: n, done: done};
}"""


MAX_FORM_PAGES = 12

# Current form page signature + whether a safe "Next" button exists (never matches Submit/Send/Clear/Back).
_JS_PAGE_STATE = r"""(() => {
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el); return s.display !== 'none' && s.visibility !== 'hidden'; };
  const root = document.querySelector('form') || document.querySelector('div[role="main"]') || document.body;
  const heads = Array.from(root.querySelectorAll('div[role="listitem"] [role="heading"], div[role="listitem"] .M7eMe')).filter(vis).map(h => clean(h.innerText)).filter(Boolean).slice(0, 40);
  const isNext = t => /^(next|next page|continue|proceed|aage|agla|अगला|आगे)(\s|$)/i.test(t);
  const isBad = t => /(submit|send|clear|reset|back|previous|pichla|पीछे)/i.test(t);
  let next = '';
  for (const b of Array.from(root.querySelectorAll('div[role="button"], button, input[type="button"]')).filter(vis)) {
    const t = clean(b.getAttribute('aria-label') || b.innerText || b.value || '');
    if (t && isNext(t) && !isBad(t)) { next = t.slice(0, 60); break; }
  }
  const title = clean((document.querySelector('[role="heading"]') || {}).innerText || document.title || '').slice(0, 120);
  const sig = location.href + '|' + document.title + '|' + title + '|' + heads.slice(0, 8).join(' / ') + '|' + heads.length;
  return {sig: sig.slice(0, 400), next: next, headings: heads};
})()"""

_JS_CLICK_NEXT = r"""(() => {
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el); return s.display !== 'none' && s.visibility !== 'hidden'; };
  const root = document.querySelector('form') || document.querySelector('div[role="main"]') || document.body;
  const isNext = t => /^(next|next page|continue|proceed|aage|agla|अगला|आगे)(\s|$)/i.test(t);
  const isBad = t => /(submit|send|clear|reset|back|previous|pichla|पीछे)/i.test(t);
  for (const b of Array.from(root.querySelectorAll('div[role="button"], button, input[type="button"]')).filter(vis)) {
    const t = clean(b.getAttribute('aria-label') || b.innerText || b.value || '');
    if (t && isNext(t) && !isBad(t)) { try { b.scrollIntoView({block: 'center'}); } catch (e) {} b.click(); return t.slice(0, 60); }
  }
  return '';
})()"""


def _vault():
    from . import vault
    return vault.default_vault()


# Custom question -> profile field mappings (e.g. an application form's own label "University Roll No").
MAP_PREFIX = "formmap."


def normalize_question(text: str) -> str:
    """Clean a form question label for custom mappings (lowercase, single spaces, no required marks)."""
    s = str(text or "").replace("\u00a0", " ").replace("*", " ")
    s = " ".join(s.split()).strip().strip(":?.!,;").strip().lower()
    return s[:110]


def _mapping_stored_key(label: str) -> str:
    from . import vault
    return vault.normalize_key(MAP_PREFIX + normalize_question(label)[:70])


def add_mapping(label: str, field: str) -> tuple[str, str]:
    """Remember a custom form-question -> profile-field mapping in the encrypted vault."""
    label_n = normalize_question(label)
    if len(label_n) < 2:
        raise ValueError("Enter the form question label (at least 2 characters).")
    field_n = normalize_field(field)
    if not field_n:
        raise ValueError(f"Unknown profile field '{field}'. Known fields: " + ", ".join(FIELDS))
    _vault().remember(MAP_PREFIX + label_n[:70], field_n)
    return label_n, field_n


def list_mappings() -> list[dict]:
    """Custom form mappings saved by the user: [{label, field, field_label}]."""
    out = []
    try:
        for k, v in _vault().list_all(limit=2000):
            if k.startswith(MAP_PREFIX):
                f = str(v or "").strip()
                if f in FIELDS:
                    out.append({"label": k[len(MAP_PREFIX):], "field": f, "field_label": FIELDS[f]})
    except Exception as e:
        print(f"[profile] mappings read failed: {e}")
    out.sort(key=lambda m: m["label"])
    return out


def remove_mapping(label: str) -> bool:
    """Remove one custom mapping (exact key only - never fuzzy-deletes other memories)."""
    label_n = normalize_question(label)
    if not label_n:
        return False
    v = _vault()
    key = _mapping_stored_key(label_n)
    facts = v.data.get("facts", {})
    if key in facts:
        del facts[key]
        v._save()
        return True
    return False


def _custom_mapping(meta: dict) -> str | None:
    """A user-saved mapping for this control's question label/aria/placeholder, if any (longest label wins)."""
    raw = " ".join(str(meta.get(k, "") or "") for k in ("label", "group", "aria", "placeholder"))
    blob = " " + re.sub(r"[^a-z0-9]+", " ", raw.lower()).strip() + " "
    if not blob.strip():
        return None
    for m in sorted(list_mappings(), key=lambda x: -len(x["label"])):
        nl = re.sub(r"[^a-z0-9]+", " ", m["label"].lower()).strip()
        if nl and (" " + nl + " ") in blob:
            return m["field"]
    return None


def normalize_field(name: str) -> str | None:
    k = re.sub(r"\s+", " ", (name or "").strip().lower().replace("_", " ").replace("-", " "))
    k = re.sub(r"^(?:my|mera|meri|the)\s+", "", k).strip(" ?.!,:;")
    k = k.replace("_", " ")
    if k in FIELDS:
        return k
    if k in _ALIASES:
        return _ALIASES[k]
    if k.replace(" ", "_") in FIELDS:
        return k.replace(" ", "_")
    return None


def set_value(field: str, value: str) -> tuple[str, str]:
    key = normalize_field(field)
    if not key:
        raise ValueError(f"I don't know the profile field '{field}'. Known fields: " + ", ".join(FIELDS))
    v = re.sub(r"\s+", " ", str(value or "").strip())
    if not v or len(v) > 1500:
        raise ValueError("Profile values must be 1-1500 characters.")
    _vault().remember(f"profile.{key}", v)
    return key, v


def get_profile() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for k, v in _vault().list_all(limit=500):
            if k.startswith("profile."):
                f = k[8:]
                if f in FIELDS:
                    out[f] = v
    except Exception as e:
        print(f"[profile] vault read failed: {e}")
    return out


def clear_profile() -> int:
    v = _vault()
    n = 0
    for k in list(get_profile()):
        if v.forget(f"profile.{k}"):
            n += 1
    return n


def profile_text() -> str:
    p = get_profile()
    if not p:
        return ("No profile saved yet. Say e.g. 'my name is Asha Verma', 'my email is asha@example.com', "
                "'my college is IIT Patna', 'my skills are Python, SQL', or set several at once.")
    lines = ["My Profile (encrypted vault):"]
    for f, label in FIELDS.items():
        if f in p:
            val = p[f]
            if f in ("email", "phone"):
                val = val if len(val) <= 4 else val[:2] + "…" + val[-2:]
            lines.append(f"- {label}: {val[:160]}")
    return "\n".join(lines)


# ---------------- safe autofill ----------------
def _field_text(meta: dict) -> str:
    return " ".join(str(meta.get(k, "") or "") for k in
                    ("name", "id", "placeholder", "label", "group", "aria", "autocomplete")).lower()


def _match_key(meta: dict) -> str | None:
    """Best profile field for one page control: custom mappings first, then autocomplete, labels and aliases."""
    typ = (meta.get("type") or "text").lower()
    custom = _custom_mapping(meta)
    if custom:
        return custom
    ac = (meta.get("autocomplete") or "").lower().replace("shipping ", "").replace("billing ", "")
    key = None
    for cand in ac.split():
        key = normalize_field(cand)
        if key:
            break
    if not key:
        blob = _field_text(meta)
        best = None
        for phrase, f in sorted(list(_ALIASES.items()) + [(k.replace("_", " "), k) for k in FIELDS],
                                key=lambda x: -len(x[0])):
            if re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", blob):
                best = f
                break
        key = best
    if not key:
        if typ == "email":
            key = "email"
        elif typ == "tel":
            key = "phone"
    return key


def plan(fields: list[dict], profile: dict[str, str] | None = None) -> tuple[dict[str, str], list[dict]]:
    """Map page fields to profile values: (fills {ref: value}, skipped [{ref, reason, field}]).

    Payment/bank/password/OTP/ID fields are always skipped. Existing user-entered values are not overwritten
    unless the field is empty. Custom choice widgets (Google Forms radio/dropdown) use plan_choices()."""
    prof = profile if profile is not None else get_profile()
    fills: dict[str, str] = {}
    skipped: list[dict] = []
    used: set[str] = set()
    for meta in fields or []:
        ref = meta.get("ref") or meta.get("id") or ""
        if not ref:
            continue
        blob = _field_text(meta)
        typ = (meta.get("type") or "text").lower()
        if (meta.get("kind") or "input") != "input":
            continue
        if typ in ("password", "hidden", "file", "submit", "button", "checkbox", "radio", "image") or \
                SENSITIVE.search(blob) or _PAYMENT_HINTS.search(meta.get("autocomplete", "") or ""):
            skipped.append({"ref": ref, "reason": "payment/password/OTP/ID field — never autofilled", "field": blob[:60]})
            continue
        key = _match_key(meta)
        if not key or not prof.get(key):
            continue
        if key in used or (meta.get("current") or "").strip():
            continue  # don't overwrite text the user already typed
        fills[ref] = prof[key]
        used.add(key)
    return fills, skipped


def plan_choices(fields: list[dict], profile: dict[str, str] | None = None) -> tuple[dict[str, str], list[dict]]:
    """Map custom radio/checkbox/dropdown controls (Google Forms) to profile values: ({ref: value}, skipped)."""
    prof = profile if profile is not None else get_profile()
    wants: dict[str, str] = {}
    skipped: list[dict] = []
    used: set[str] = set()
    for meta in fields or []:
        if (meta.get("kind") or "input") not in ("choice", "dropdown"):
            continue
        ref = meta.get("ref") or ""
        blob = _field_text(meta)
        if not ref:
            continue
        if SENSITIVE.search(blob):
            skipped.append({"ref": ref, "reason": "payment/password/OTP/ID field — never autofilled", "field": blob[:60]})
            continue
        key = _match_key(meta)
        if not key or not prof.get(key) or key in used:
            continue
        wants[ref] = prof[key]
        used.add(key)
    return wants, skipped


def _cdp_eval(browser, tab_id, expression, by_value=True):
    r = browser._call_raw("cdp", tabId=tab_id, method="Runtime.evaluate",
                          params={"expression": expression, "returnByValue": by_value, "awaitPromise": True})
    if "exceptionDetails" in r:
        raise RuntimeError(str(r["exceptionDetails"].get("text", "page script error"))[:120])
    return r.get("result", {}).get("value")


def _page_state(browser, tab_id) -> dict:
    try:
        st = _cdp_eval(browser, tab_id, _JS_PAGE_STATE)
    except Exception:
        return {}
    return st if isinstance(st, dict) else {}


def _fill_current_page(browser, tab_id, fields: list[dict], prof: dict[str, str]) -> dict:
    """Fill one form page: text/select fields + custom choices. Returns {filled, selected, skipped}."""
    fills, skipped = plan(fields, prof)
    choices, skipped_choices = plan_choices(fields, prof)
    skipped = list(skipped) + list(skipped_choices)
    n = 0
    if fills:
        n = int(_cdp_eval(browser, tab_id, f"({_JS_FILL})({json.dumps(fills, ensure_ascii=False)})") or 0)
    choice_n, choice_done = 0, []
    if choices:
        try:
            res = _cdp_eval(browser, tab_id, f"({_JS_CHOICE_FILL})({json.dumps(choices, ensure_ascii=False)})") or {}
            if isinstance(res, dict):
                choice_n = int(res.get("n") or 0)
                choice_done = list(res.get("done") or [])
            else:
                choice_n = int(res or 0)
        except Exception as e:
            if not fills:
                raise
            print(f"[profile] choice fill failed: {str(e)[:100]}")
    return {"filled": int(n) + int(choice_n), "selected": choice_done, "skipped": skipped}


def autofill_page(browser, profile: dict[str, str] | None = None, max_pages: int = MAX_FORM_PAGES) -> str:
    """Fill the active Chrome tab's form from My Profile (never payment fields).

    Multi-page Google Forms: after filling a page, a visible Next/Continue/Aage button is clicked (never
    Submit/Send/Clear/Back), the next page is scanned and filled, up to ``max_pages`` pages."""
    if not features.on("profile_autofill"):
        return "Profile autofill is off. Turn it on in Settings → Features."
    prof = profile if profile is not None else get_profile()
    if not prof:
        return "Your profile is empty. Tell me e.g. 'my name is …' and 'my email is …' first."
    if browser is None or not hasattr(browser, "_call_raw"):
        return "Autofill needs Chrome with Deep Bridge on the open page."
    try:
        info = browser._call_raw("tabs")
        tabs = info.get("tabs") or []
        active = next((t for t in tabs if t.get("id") == info.get("active")), None)
        if not active:
            return "There is no active Chrome tab to fill."
        url = active.get("url") or ""
        from . import trust
        chk = trust.check(url=url, action="autofill")
        if not chk["allowed"]:
            return chk["reason"]
        tab_id = active["id"]
    except Exception as e:
        return f"I couldn't read the form: {str(e)[:140]}"
    total, pages_visited, seen_fields = 0, 0, 0
    skipped: list[dict] = []
    selected: list[str] = []
    seen_sigs: set[str] = set()
    pages = max(1, int(max_pages or 1))
    for page_no in range(pages):
        pages_visited += 1
        try:
            fields = _cdp_eval(browser, tab_id, _JS_SCAN) or []
        except Exception as e:
            if page_no == 0:
                return f"I couldn't read the form: {str(e)[:140]}"
            break
        seen_fields += len(fields)
        try:
            res = _fill_current_page(browser, tab_id, fields, prof)
        except Exception as e:
            if page_no == 0:
                return f"I matched the form fields but couldn't fill them: {str(e)[:140]}"
            print(f"[profile] page {page_no + 1} fill failed: {str(e)[:100]}")
            break
        total += int(res["filled"])
        selected.extend(res["selected"])
        skipped.extend(res["skipped"])
        state = _page_state(browser, tab_id)
        if not state.get("next"):
            break
        sig = str(state.get("sig") or "")
        if sig and sig in seen_sigs:
            break
        seen_sigs.add(sig)
        try:
            clicked = bool(_cdp_eval(browser, tab_id, _JS_CLICK_NEXT))
        except Exception:
            clicked = False
        if not clicked:
            break
        changed = False
        for _ in range(24):  # Google Forms animates between pages; wait for the new page's signature
            time.sleep(0.15)
            st2 = _page_state(browser, tab_id)
            if st2 and str(st2.get("sig") or "") != sig:
                changed = True
                break
        if not changed:
            break
        time.sleep(0.2)  # let the page transition settle before scanning the next page
    if not total and not selected:
        why = " (payment/password fields are never filled)" if skipped else ""
        return f"I found {seen_fields} field(s) but none matched my saved profile{why}."
    skipped_pay = sum(1 for s in skipped if "payment" in s["reason"])
    try:
        from . import trust
        trust.audit("autofill", url, f"filled {total} field(s) across {pages_visited} page(s); skipped {len(skipped)}",
                    True)
    except Exception:
        pass
    extra = f" Selected: {', '.join(str(x)[:30] for x in selected[:5])}." if selected else ""
    where = (f"across {pages_visited} page(s) in {url[:60] or 'the page'}" if pages_visited > 1
             else f"in {url[:60] or 'the page'}")
    return (f"Filled {total} field(s) from your profile {where}"
            + (f"; skipped {skipped_pay} payment/password field(s)." if skipped_pay else ".")
            + extra)


def run(action: str, arg: str | None = None, agent=None, extra: str | None = None) -> str:
    if not features.on("profile_autofill"):
        return "Profile autofill is off. Turn it on in Settings → Features."
    try:
        if action == "show":
            return profile_text()
        if action == "set":
            key, val = set_value(arg or "", extra or "")
            return f"Saved {FIELDS.get(key, key)}: {val}."
        if action == "set_text":
            text = (arg or "").strip()
            body = re.sub(r"^(?:update|set|edit)\s+(?:my\s+)?profile\s*[:\-]?\s*", "", text, flags=re.I)
            n = 0
            for part in re.split(r"[,;\n]+", body):
                m = re.match(r"\s*([A-Za-z _-]{2,30})\s*(?:is|are|to|=|:)\s*(.+)\s*$", part)
                if m and normalize_field(m.group(1)):
                    set_value(m.group(1), m.group(2))
                    n += 1
            if not n:
                # "my email is x and phone is y" - try splitting on ' and '
                for part in re.split(r"\s+and\s+", body, flags=re.I):
                    m = re.match(r"\s*(?:my\s+)?([A-Za-z _-]{2,30})\s*(?:is|are|to|=|:)\s*(.+)\s*$", part, re.I)
                    if m and normalize_field(m.group(1)):
                        set_value(m.group(1), m.group(2))
                        n += 1
            return f"Saved {n} profile field(s). Say 'my profile' to see it." if n else \
                "I couldn't find a field to save. Try: my email is asha@example.com"
        if action == "clear":
            return f"Cleared {clear_profile()} profile field(s)."
        if action == "fill":
            browser = getattr(agent, "browser", None) if agent is not None else None
            if browser is None:
                return "Open a form in Chrome first, then ask me to fill it with your profile."
            return autofill_page(browser)
    except Exception as e:
        return f"Profile failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that profile command."
