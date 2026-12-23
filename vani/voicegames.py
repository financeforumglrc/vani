"""Voice games (0.18.0): Trivia quiz, Antakshari, Shayari and Guess-the-Animal — all local, zero AI cost."""
from __future__ import annotations

import random
import re
import threading
import time

_LOCK = threading.RLock()
_GAME: dict | None = None

TRIVIA = [
    {"q": "Bharat ka national bird kaun hai?", "options": ["Mor", "Tota", "Kabootar", "Eagle"], "ans": 0},
    {"q": "Finance me 'ROI' ka matlab kya hota hai?", "options": ["Rate of Interest", "Return on Investment", "Risk of Inflation", "Revenue of Industry"], "ans": 1},
    {"q": "Kaunsa planet 'Red Planet' kehlata hai?", "options": ["Venus", "Jupiter", "Mars", "Mercury"], "ans": 2},
    {"q": "Excel me SUM kaunse function se hota hai?", "options": ["=ADD()", "=TOTAL()", "=SUM()", "=PLUS()"], "ans": 2},
    {"q": "India ke pehle Finance Minister (independent India) kaun the?", "options": ["R. K. Shanmukham Chetty", "C. D. Deshmukh", "Morarji Desai", "T. T. Krishnamachari"], "ans": 0},
    {"q": "GDP ka full form kya hai?", "options": ["General Domestic Price", "Gross Domestic Product", "Gross Development Plan", "Global Domestic Product"], "ans": 1},
    {"q": "Kaunsa number Fibonacci sequence me agla hai: 0, 1, 1, 2, 3, 5, ?", "options": ["7", "8", "9", "10"], "ans": 1},
    {"q": "'Bull market' ka matlab kya hota hai?", "options": ["Prices gir rahe hain", "Prices badh rahe hain", "Market band hai", "Sirf gold me tezi"], "ans": 1},
    {"q": "Kaunsa Indian city 'Silicon Valley of India' kehlata hai?", "options": ["Mumbai", "Bengaluru", "Hyderabad", "Pune"], "ans": 1},
    {"q": "'Inflation' ka seedha matlab kya hai?", "options": ["Paisa mehnga hona / prices badhna", "Paisa sasta hona", "Export badhna", "Tax kam hona"], "ans": 0},
    {"q": "Excel me kisi range ka average nikalne ke liye kaunsa function hai?", "options": ["=AVG()", "=AVERAGE()", "=MEAN()", "=MID()"], "ans": 1},
    {"q": "Bharat ka stock market regulator kaun hai?", "options": ["RBI", "SEBI", "IRDAI", "NABARD"], "ans": 1},
]
SHAYARI = [
    "Zindagi ki kitaab me kuch pann aise hote hain,\njo bina likhe bhi har roz padhe jaate hain.",
    "Chand se tera chehra bhi kam nahi lagta,\naankhon me teri duniya gam nahi lagta.",
    "Mehnat karte raho phal zaroor milega,\nsafar lamba sahi par manzil zaroor milega.",
    "Dost wo hain jo bina kahe samajh jaate hain,\nkuch log bas rishte nibhaate hain.",
    "Waqt sabko badalta hai, hum badal jaate hain,\npar yaadein purani kabhi nahi jaati hain.",
]
ANTAAKSHARI_LETTERS = list("कखगघचजझटतदनपबमयरलवसह") + list("ABDGHKMNRSTVY")
ANIMALS = [
    {"name": "tiger", "hints": ["Mujh par dhoriyan hoti hain", "Main jungle ka shikari hoon", "Main 'Sher' ka parivar hoon"]},
    {"name": "elephant", "hints": ["Main sabse bada jameen par rehne wala jaanwar hoon", "Meri soond bahut lambi hoti hai", "Mujhe 'Hathi' bhi kehte hain"]},
    {"name": "dolphin", "hints": ["Main paani me rehti hoon", "Main bahut intelligent aur dost banane wali hoon", "Main apni chehre wali muskurahat ke liye jaani jaati hoon"]},
    {"name": "owl", "hints": ["Main raat ko jaagti hoon", "Mujhe samajhdar maana jaata hai", "Main 'Ullu' kehlati hoon"]},
    {"name": "peacock", "hints": ["Main apne pankh faila kar dance karti hoon", "Main monsoons me khush hoti hoon", "Main India ka national bird hoon"]},
]
_WORDS = {"mor": "peacock", "peacock": "peacock", "tiger": "tiger", "sher": "tiger", "elephant": "elephant", "hathi": "elephant", "dolphin": "dolphin", "owl": "owl", "ullu": "owl"}


def active() -> bool:
    return _GAME is not None


def status() -> dict:
    with _LOCK:
        if not _GAME:
            return {"active": False}
        return {"active": True, "kind": _GAME["kind"], "round": _GAME.get("i", 0), "score": _GAME.get("score", 0)}


def stop() -> str:
    global _GAME
    with _LOCK:
        if not _GAME:
            return "Koi voice game chal raha nahi hai."
        g = _GAME
        _GAME = None
    if g["kind"] == "trivia":
        return f"Quiz band. Score: {g.get('score', 0)}/{g.get('asked', 0)} sahi!"
    return "Game band — phir kabhi khelenge!"


def start(kind: str = "trivia") -> str:
    global _GAME
    kind = (kind or "trivia").strip().lower()
    if kind in ("quiz", "trivia", "gk"):
        kind = "trivia"
    if kind not in ("trivia", "antakshari", "shayari", "guess"):
        raise ValueError("Game kind trivia, antakshari, shayari or guess.")
    with _LOCK:
        if kind == "trivia":
            qs = random.sample(TRIVIA, 5)
            _GAME = {"kind": kind, "qs": qs, "i": 0, "score": 0, "asked": 0, "started": time.time()}
            return _trivia_prompt()
        if kind == "antakshari":
            letter = random.choice(ANTAAKSHARI_LETTERS)
            _GAME = {"kind": kind, "letter": letter, "score": 0, "started": time.time()}
            return f"Antakshari shuru! '{letter}' se koi gaana ya line bolo — main phir agla letter dunga."
        if kind == "shayari":
            _GAME = {"kind": kind, "started": time.time()}
            return "Ek shayari suno:\n" + random.choice(SHAYARI) + "\nAur sunao? Bolo 'aur' ya 'next'."
        animal = random.choice(ANIMALS)
        _GAME = {"kind": kind, "animal": animal, "hint": 0, "tries": 0, "score": 0, "started": time.time()}
        return ("Guess the Animal! Main ek jaanwar soch rahi hoon.\nHint 1: " + animal["hints"][0] +
                "\nNaam guess karo, ya bolo 'next hint'.")


def _trivia_prompt() -> str:
    g = _GAME
    q = g["qs"][g["i"]]
    labels = "ABCD"
    opts = "  ".join(f"{labels[j]}) {o}" for j, o in enumerate(q["options"]))
    return f"Sawaal {g['i'] + 1}/{len(g['qs'])}: {q['q']}\n{opts}\nBolo 'answer B' (ya option ka naam)."


def handle(text: str) -> str:
    global _GAME
    t = re.sub(r"\s+", " ", str(text or "").strip())
    low = t.lower()
    with _LOCK:
        g = _GAME
        if not g:
            return "Abhi koi game active nahi hai. Bolo 'play trivia' ya 'antakshari'."
        kind = g["kind"]
        if re.fullmatch(r"(?:stop|end|quit|band|chhodo|close)(?: the)?(?: game| quiz)?|stop game|end game", low):
            return stop()
        if kind == "trivia":
            q = g["qs"][g["i"]]
            labels = "ABCD"
            pick = None
            m = re.match(r"^(?:answer|option|ans|jawab)?\s*[:\-]?\s*([a-d1-4])\b", low)
            if m:
                c = m.group(1)
                pick = (ord(c) - 97) if c.isalpha() else int(c) - 1
            if pick is None:
                for j, o in enumerate(q["options"]):
                    o_low = o.lower()
                    if low and (low == o_low or low in o_low or (len(o_low) > 3 and o_low in low)):
                        pick = j
                        break
            if pick is None or not (0 <= pick < len(q["options"])):
                return "Option bolo — jaise 'answer B' ya option ka naam. (Sawaal: " + q["q"] + ")"
            g["asked"] += 1
            correct = pick == q["ans"]
            if correct:
                g["score"] += 1
            fb = (f"Sahi jawab! {q['options'][q['ans']]} 🎉" if correct
                  else f"Oops, sahi jawab tha {labels[q['ans']]}) {q['options'][q['ans']]}.")
            g["i"] += 1
            if g["i"] >= len(g["qs"]):
                score, asked = g["score"], g["asked"]
                _GAME = None
                return f"{fb} Quiz khatam! Aapka score: {score}/{asked}. Shandaar!" if score >= max(1, asked - 1) else f"{fb} Quiz khatam! Score: {score}/{asked}. Phir se try karo!"
            return fb + "\n" + _trivia_prompt()
        if kind == "antakshari":
            letter = g["letter"]
            clean = re.sub(r"^(?:answer\s+|gaana\s*:?\s*)", "", t, flags=re.I).strip()
            if not clean:
                return f"'{letter}' se gaana ya line bolo!"
            if clean[0].upper() == letter.upper():
                g["score"] += 1
                nxt = random.choice(ANTAAKSHARI_LETTERS)
                g["letter"] = nxt
                return f"Wah! '{clean[:40]}' — sahi! Score {g['score']}. Ab '{nxt}' se bolo."
            return f"Nahi, ye '{clean[0]}' se shuru ho raha hai. '{letter}' se bolo!"
        if kind == "shayari":
            if re.search(r"\b(aur|next|more|ek aur|suno)\b", low):
                return random.choice(SHAYARI) + "\nAur sunao? Bolo 'aur' ya 'stop game'."
            return "Shayari pasand aayi? 'aur' bolo ya 'stop game'."
        if kind == "guess":
            animal = g["animal"]
            if re.search(r"\b(hint|next hint|aur hint|hint do)\b", low):
                g["hint"] = min(g["hint"] + 1, len(animal["hints"]) - 1)
                return f"Hint {g['hint'] + 1}: {animal['hints'][g['hint']]}"
            word = re.sub(r"[^a-z ]", "", low).strip()
            guess = None
            for k, v in _WORDS.items():
                if re.search(r"\b" + re.escape(k) + r"\b", word):
                    guess = v
                    break
            if guess == animal["name"]:
                g["score"] += 1
                name = animal["name"]
                nxt = random.choice(ANIMALS)
                g["animal"], g["hint"], g["tries"] = nxt, 0, 0
                return (f"Sahi! Wo {name} tha. 🎉 Agla jaanwar —\nHint 1: {nxt['hints'][0]}\n"
                        "Naam guess karo ya 'next hint'.")
            g["tries"] += 1
            if g["tries"] >= 3:
                name = animal["name"]
                nxt = random.choice(ANIMALS)
                g["animal"], g["hint"], g["tries"] = nxt, 0, 0
                return f"Teen try ho gaye — wo {name} tha! Naya jaanwar:\nHint 1: {nxt['hints'][0]}"
            return f"Nahi, ye {animal['name']} nahi hai. Phir guess karo ya 'next hint'."
    return ""


def reset_for_tests() -> None:
    global _GAME
    with _LOCK:
        _GAME = None
