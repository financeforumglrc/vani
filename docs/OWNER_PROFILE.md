# Make Deep yours — owner profile

Deep is a personal agent: the person who installs it is the owner. The public repository ships a **template
profile** — no real email, phone, address, CV, college or employer history. Out of the box the greeting and
author credit use the creator's public name (Deepanshu); set your own name with the JSON profile below (or
`VANI_OWNER_NAME` / `VANI_OWNER_FIRST`) to personalise it.

## What uses the owner profile

| Place | Use |
|---|---|
| Startup greeting | `Hello <first>, how are you? I'm created by you. What kind of help do you need today?` (shown + spoken) |
| Agent / Live prompts | `owner_block()` + `context_for(query)` facts (identity, contact, education, experience, skills, projects, certifications, awards, website, CV) |
| Dashboard → Overview / Owner | `portal_owner()` shows profile, facts and greeting |
| Form autofill (`vani/profile.py`) | Fills name, email, phone, address, college, degree, skills, etc. from the vault profile; never fills passwords, OTPs, card or Aadhaar/ID fields |
| Second Brain | Indexes the CV and website text locally as managed sources `owner-cv` / `owner-website` |
| Transcription hints | `VANI_VOCAB` adds your own names; defaults already include Deep, Claude, Gemini, SenseNova, OpenCode, etc. |

Nothing is uploaded by the profile code itself. Facts are seeded into the DPAPI-encrypted vault on this PC
(only missing keys; later edits in the dashboard are never overwritten) and the CV/website text stays in the
local SQLite Second Brain.

## Option 1 — JSON profile (recommended)

1. Copy `docs/owner_profile.example.json` to a private location **outside the repo**, e.g.
   `C:\Users\<you>\Documents\owner_profile.json`.
2. Fill in your details (any field can be left as-is):
   - top level: `name`, `first` (used in the greeting), `creator`, `website`, `role`, `tagline`, `cv_path`
     (optional path to a local CV PDF to index too);
   - `profile`: form-autofill fields (email, phone, address, city, state, pincode, country, gender, age,
     nationality, college, degree, branch, grad_year, skills, summary, current_company, experience, education,
     certifications, achievements, projects, positions, extracurricular, languages, scores, work months);
   - `owner_facts`: optional extra `owner.*` facts; if omitted, concise facts are built from `profile`.
     `owner_facts` overrides win when both are present;
   - `cv_text` / `website_text`: optional full text for the Second Brain; if omitted they are composed from the
     profile fields.
3. Point Deep at it from `.env` (use forward slashes):

   ```dotenv
   VANI_OWNER_PROFILE=C:/Users/<you>/Documents/owner_profile.json
   ```

4. Restart Deep. On boot it logs `[owner] <name> memory ready (+N new memories; ...)`, greets you with your first
   name, and the dashboard Overview shows your profile. To re-seed after changing the JSON you can edit the
   profile in the dashboard, or set `VANI_DATA_DIR` to a fresh folder for a clean vault (advanced).

The JSON file stays outside git. Never commit your real profile to a public fork.

## Option 2 — environment variables in `.env`

Quick single-field overrides (all optional; `VANI_OWNER_*` variables are read when `vani.owner` loads):

```dotenv
VANI_OWNER_NAME=Your Name
VANI_OWNER_FIRST=YourFirstName
VANI_OWNER_EMAIL=you@example.com
VANI_OWNER_PHONE=+91 90000 00000
VANI_OWNER_ADDRESS=Street, City
VANI_OWNER_CITY=Your City
VANI_OWNER_STATE=Your State
VANI_OWNER_PINCODE=000000
VANI_OWNER_COUNTRY=India
VANI_OWNER_COLLEGE=Your College
VANI_OWNER_DEGREE=Your Degree
VANI_OWNER_ROLE=Your role
VANI_OWNER_WEBSITE=https://example.com
VANI_OWNER_TAGLINE=A short tagline
VANI_OWNER_CV=C:/Users/you/CV.pdf
VANI_OWNER_SKILLS=Skill 1, Skill 2
VANI_OWNER_SUMMARY=A short summary
VANI_OWNER_EXPERIENCE=Company — role (dates)
VANI_OWNER_EDUCATION=Degree, institution, year
VANI_OWNER_PROJECTS=Project name — description
VANI_OWNER_CERTIFICATIONS=Certifications
VANI_OWNER_ACHIEVEMENTS=Awards
```

A JSON file (`VANI_OWNER_PROFILE`) replaces these values for everything it defines.

## Option 3 — after first run

Open the dashboard → **Overview** (or **Owner / Profile**) and edit profile fields / facts in the vault. Those
edits are stored encrypted on this PC and are never overwritten by later seeding.

## Privacy notes

- `.env`, `%LOCALAPPDATA%\Vani\*` (vault, Second Brain DB, tokens, logs, screenshots, `owner_profile.json`)
  and any local profile JSON are excluded from the public repo via `.gitignore`. Keep them local.
- Cloud privacy controls (dashboard → Privacy) can block contact, address, owner facts, brain snippets, etc.
  before anything is sent to a cloud AI model; local commands and the local Second Brain never need the cloud.
- Never put real API keys or personal data in a fork / pull request.
