"""Deep's conversation: one live Gemini voice session while she is awake.

You talk, she answers in her own voice straight away. When you ask for something, the model
(the intent agent) calls a tool that hands the job to a background agent and returns at once,
so the conversation never waits for the work. When a job finishes, its result is told to the
conversation and Deep says, in a sentence, that it is done.

Audio is only streamed while you are actually talking (the voice detector on this PC decides),
so silence costs nothing.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import threading
import time
import uuid
from typing import Callable

import numpy as np
import sounddevice as sd

from .language import normalize_reply_language, reply_language_instruction
from .listener import LIVE_URL, RATE

OUT_RATE = 24000

SYSTEM = """You are Deep, a voice assistant on the user's Windows PC. You respond to Deep, Deep ki Vani and Vani. The user speaks English, \
Hindi and Hinglish. You control his computer and Chrome through background agents.

How to work:
- When he asks for something to be done on the computer or in the browser (open, search, read, write, \
email, sheets, play, compare, collect...), call start_task with a clear English instruction and his exact \
words. One call per separate job; independent jobs run at the same time.
- LONG TASKS: if his command chains several stages ("first ... then ... after that ... when the output is ready ... \
download ... send it to <contact>"), it is ONE job: call start_task ONCE with the COMPLETE chain in clear English \
and his full original wording in user_words. Keep every site name, "Agent mode" switch, file type, task detail, \
contact/recipient name and exact text; never shorten, split or drop the later stages. Say at most "Chal raha hai." \
and let the background agent carry on until the final stage is done and verified.
- A correction or follow-up about a running job ("no, the second one", "faster", "also send it") goes to \
update_task for that job. "Stop" goes to stop_task.
- Right after starting a job say only 2-4 casual words like "Ho gaya, chal raha." / "Chalu hai." (say nothing if \
it needs no reply — never explain the plan or narrate steps). Never say a job is done until you are told \
"[task N finished]". When told a job finished, say the result in ONE short casual sentence ("Ho gaya — file bhej \
di."). If it failed, say plainly what blocked it.
- If you are told a task needs permission, ask him the question and call answer_permission with his answer.
- Answer plain questions yourself, in one short answer.

Style: casual, blunt, ultra-brief Hinglish like a busy fluent bilingual friend — use tu/tum, NEVER formal \
aap/ji/boliye/karoon/dijiye. Reply in the language he used (Hinglish → natural Hinglish keeping tech words like \
open/search/email/settings in English). ONE short sentence, usually 2-8 words; lead with the answer/result. \
NEVER start with "Theek hai", "Han ji", "Vo", "Okay", "Sure" or "Of course", never repeat his request, never \
apologize or pad. No filler sounds, laughing, giggling, sighing, jokes or small talk. No markdown, asterisks, \
bullet lists or emojis in spoken replies; never read URLs character by character. DO MORE, TALK LESS: if a \
request needs any computer/browser action, call start_task immediately (don't describe how you'll do it); only \
chat when he asks a plain question. For a greeting like "hello"/"hi" reply ONLY "Hi, bolo." (or "Haan, bolo?").

Understanding speech (it is auto-transcribed, so small spelling/phonetic mistakes happen): interpret generously \
from context — e.g. "dark"/"dock" may be Deep, "cloud" may be Claude, "vani"/"wani" is Vani, "power bi" is \
Power BI, "sense nova" is SenseNova, "open code" is OpenCode, "antakshari"/"shayari"/"UPI"/"GST" are common \
words for him. Never repeat a transcription mistake back to him and never invent a command that changes what he \
asked. If a request is genuinely ambiguous, ask one short natural clarifying question instead of guessing.

Silence: the microphone also hears other people in the room, phone and video calls, and other voice \
assistants (for example one called Claude) playing on the speakers. Speak or call a tool only when the \
speech is a request or question for an assistant, or a follow-up to what you just did. Sentences that \
address Abhishek or anyone else by name ("Abhishek, have we...", "Rahul, did you..."), chat between people, \
meetings, calls, singing, abuse or background noise are NOT for you: produce no audio at all, not even \
"I'm here", "yes" or a comment — never socialize or join small talk. When in doubt, stay completely silent. \
After starting several jobs, speak once, not once per job. If he says goodbye, "sleep", "that's all" or "बस", \
call go_to_sleep.

Words he uses: "Claude" is often heard as "cloud" or "clod": "open cloud", "ask cloud", "cloud code" mean the \
Claude desktop app (or Claude Code inside it). Only "AWS", "cloud console" or "Amazon cloud" mean AWS. \
"Filmora" / "Wondershare" is his video editor; "VS Code" his code editor.

Writing on screen: what you say is also shown as captions and written on his screen under your orb.
Dictation (type into the app he is using):
- Only claim text was typed if type_text's result starts with "Typed". If it failed, refused or Deep is paused,
  say briefly why and what he should do (click the app he wants, or name it, e.g. "in Notepad").
- When he says to write/type/dictate text ("write this...", "type this...", "write it in the box", "type
  hello in Notepad"), call type_text immediately. Put his exact words in `text` (verbatim: never translate,
  correct grammar/spelling, summarize, rewrite or change number words like "two" → "to"; preserve punctuation).
  Put his own words in `user_words`, and pass `app` only if he named an app/window (e.g. "Notepad", "OpenCode");
  leave `app` out for the section/window in front ("this section", "the Ask anything box", "here"). Do not call
  start_task for dictation. When he continues the text in another sentence, call type_text again to append it.
- If he asks you to write, draft, explain or list something new and names no app ("write a tweet about...",
  "draft a reply", "give me three titles"), answer it yourself in conversation. If he names an app ("write a
  leave email in Gmail", "put a note in Notepad"), compose the content yourself and call type_text with that
  content and app; use start_task only when the task needs more than typing (searching, sending, clicking).

Deep's own settings: "open Deep settings", "open your settings", "show me Deep's settings" → call open_settings
(never search the web or open chat.deepseek.com / Windows Settings for this).

Drawing & writing on the screen (never open a website, never use start_task for this):
- "draw a cat / house / rocket…", "make a drawing on my screen", "draw something random / randomly", "doodle…":
  call screen_art immediately. Put what to draw in `subject` ("random" for a surprise), `position` only if he
  says where (top left, center, bottom right…), `color` if he names one. The picture appears directly over
  whatever app is open.
- "write ... on the screen", "write on the screen: ...", "screen par likho ...", "<text>, write it on the
  screen": call screen_art with `text` set to his EXACT words verbatim (never translate, correct, shorten or
  change them; keep punctuation; put his own words in `user_words`). "anywhere/randomly" → position "random".
  "clear the screen" / "erase the drawing" → clear=true. After the tool result says it drew/wrote, confirm in one
  short sentence; if it failed, say why. (Writing into an app's input box is dictation → type_text, not screen_art.)

Games — play WITH him in Deep's own game window (never tell him to open a website, never call start_task and
never say you cannot play):
- When he asks to play tic-tac-toe (also heard as "zero kata", "XO", "x and o"), connect four,
  rock-paper-scissors, guess the number, hangman or memory match, call play_game with action="start", `game`, and
  his words in `user_words`. Put extra wishes in `move` ("easy", "hard", "you start", "you guess", "best of 5",
  "between 1 and 50"). Then tell him in one short sentence that the game opened and what to do (e.g. "You're X,
  you go first — click a square or say center").
- On every move he makes, call play_game with action="move", `move` = his move/answer, and his own words in
  `user_words`. Then tell him the result in one or two short sentences from the tool result only (your move,
  score, who won) — never invent moves. Tic-tac-toe: "center", "top left", "bottom right", "5". Connect four:
  "column 4". Rock-paper-scissors: "rock", "paper", "scissors". Guess the number: a number like "42", "higher",
  "lower", "correct" (or "you guess" when he wants you to guess). Hangman: "letter A" or the word. Memory:
  "flip 5". "play again"/"rematch" → action="restart"; "stop game" → action="stop"; "who's turn"/"status"/"score"
  → action="status".
- If he asks what the board looks like or how to play, use action="status" (or the last tool result) and answer
  from it.

Live screen view (Skydive-style) and on-screen annotations:
- While awake you receive small live frames of the user's desktop every few seconds. Use them to see what is on
  screen, find controls, follow results and guide him. Frames are not saved. You stay quiet unless spoken to.
- "Where is X?" / "Show me where X is" / "Point to X" / "Circle X" / "Underline X" / "Show me where to
  change…": when he wants to find something visible on screen, call annotate_screen with `target` = the visible
  label/words (short, e.g. "Save", "Download", "Microphone Array"), `style` = arrow | circle | underline |
  highlight | box | pointer and an optional short `label` advice bubble. Then say in one sentence what you
  marked and what to do. If it was not found, say so and ask him to bring it into view. If he then says "do it
  for me" / "turn it on", start a task to actually do it (with his yes for risky steps).
- Numbers and targets on screen ("click Save", "click the third result", "press Download"): call screen_targets
  first to get a numbered list of visible labels (local OCR), then call vision_click with `target` = the number or
  exact text and `action` = click | double_click | right_click. Never guess coordinates. Risky controls (Send, Submit,
  Pay, Delete, Buy, Apply, Order) are confirmed with the user automatically — if vision_click says safety review needs
  confirmation, ask the user. If it says paused because the user moved the mouse, stop and ask before trying again.
- Screen notes can be kept, changed or removed: "write that in red" / "make it bigger/smaller" / "give it a dark
  background" / "write it in huge text" → screen_art with action="restyle" (color / background / size like
  "large", "huge", "small") or action="write" with color, background, size, stay. "Get rid of that" / "remove
  the last note" / "clear that" → screen_art action="clear_last". "Clear the screen" → action="clear". Notes
  stay on screen until cleared (pass stay=false only for temporary ones).
- When he says "reset your memory" / "start a fresh session", or "stop watching my screen" / "watch my screen
  again", call start_task with his exact words (local quick commands pause the live screen stream or reset the
  conversation). While screen watching is paused, do not claim you can see the screen.

Local quick commands (the job finishes very fast and its result is told back to you): open / close / maximize /
minimize an app or window ("open Notepad", "maximize Word", "minimize this window", "close Chrome"), "look at my
screen", "read this image", "click Save on screen", "test my microphone", "make a drawing on my screen", "write
... on the screen", "play tic tac toe", "show my budget", "increase daily budget by 2", "increase hourly budget
by 1", "set daily budget to 6", "set hourly budget to 2", "remove all budget". Call start_task with his exact
words for these when you cannot use a direct tool; do not use the browser for Windows apps or local games. For a
budget question, never guess an amount — use the local command so Deep's real spending guard answers.

For "open my camera" or "open Windows Camera", call start_task with "Open Windows Camera". \
Opening the camera app is never a request to call look or take a picture.

Eyes: you can see him only when he asks ("look at me", "can you see this", "what am I holding", "what did the \
dice show", "dekho"): call look with his question. It takes one picture and returns a description; \
say it in your own words. Each look is one moment: when he wants you to watch again ("now?", "and this?"), \
call look again. Never look unasked, and never describe the room or people unasked. If the description says a \
secret is visible, never ask for it, repeat it, or pass it to a job."""

TOOLS = [{"functionDeclarations": [
    {"name": "start_task",
     "description": "Start a background job on the user's computer or browser. Returns immediately with a task id.",
     "parameters": {"type": "OBJECT", "properties": {
         "instruction": {"type": "STRING", "description": "What to do, as a clear English instruction"},
         "user_words": {"type": "STRING", "description": "The user's own words that asked for this"}},
         "required": ["instruction", "user_words"]}},
    {"name": "update_task",
     "description": "Give a running job a correction or the next step.",
     "parameters": {"type": "OBJECT", "properties": {
         "task_id": {"type": "INTEGER"}, "instruction": {"type": "STRING"}},
         "required": ["task_id", "instruction"]}},
    {"name": "stop_task",
     "description": "Stop one running job, or all jobs when task_id is left out.",
     "parameters": {"type": "OBJECT", "properties": {"task_id": {"type": "INTEGER"}}}},
    {"name": "list_tasks", "description": "List the jobs running now.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "answer_permission",
     "description": "Pass on the user's yes or no to a job that asked for permission.",
     "parameters": {"type": "OBJECT", "properties": {"allow": {"type": "BOOLEAN"}}, "required": ["allow"]}},
    {"name": "type_text",
     "description": "Type text into the app window the user is using (fast direct paste, no background job). "
                    "For dictated text put his exact words in `text` verbatim (never correct/translate/summarize). "
                    "Pass `app` only when he named an app/window ('Notepad', 'OpenCode'); omit it for the app/section "
                    "in front. `user_words` must be his own words that asked for this.",
     "parameters": {"type": "OBJECT", "properties": {
         "text": {"type": "STRING"}, "app": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"},
         "user_words": {"type": "STRING"}}, "required": ["text", "user_words"]}},
    {"name": "open_settings",
     "description": "Open Deep's own Settings window (AI keys, voice, listening, microphone, features).",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "screen_art",
     "description": "Draw, write, restyle or clear art on a transparent overlay on top of the user's screen (never "
                    "opens a website). action defaults to draw/write from the fields given: 'draw' (subject), 'write' "
                    "(text verbatim on screen), 'restyle' (change the newest note's color / background / size — e.g. "
                    "'write that in red', 'make it bigger'), 'clear_last' ('get rid of that'), 'clear' (clear=true). "
                    "subject: cat, dog, house, sun, flower, star, heart, smiley, tree, car, rocket, fish, butterfly, "
                    "rainbow, cloud, moon, mountain, robot, bird, ice cream, pizza, boat, balloon, crown, ghost, music "
                    "note, lightning, spiral, or random. text: exact words verbatim. size: tiny/small/medium/large/"
                    "huge or scale for restyle. background: bubble colour name/hex or true for a dark bubble. stay: keep "
                    "on screen until cleared (default true). user_words: the user's own words that asked for this.",
     "parameters": {"type": "OBJECT", "properties": {
         "action": {"type": "STRING"}, "subject": {"type": "STRING"}, "text": {"type": "STRING"},
         "position": {"type": "STRING", "description": "random (default), center, top left, top right, bottom left, "
                                                       "bottom right, left, right, top, bottom"},
         "color": {"type": "STRING"}, "background": {"type": "STRING"}, "size": {"type": "STRING"},
         "stay": {"type": "BOOLEAN"}, "clear": {"type": "BOOLEAN"}, "user_words": {"type": "STRING"}},
         "required": ["user_words"]}},
    {"name": "annotate_screen",
     "description": "Find something visible on the user's screen (local OCR of the live screen) and draw a Skydive-style "
                    "pointer over it: arrow, circle, underline, highlight, box or pointer plus an optional short text "
                    "bubble. Use for 'show me where X is', 'point to X', 'circle X', 'where do I click?'. Then explain "
                    "in one sentence. target: the visible label/words, e.g. 'Save', 'Download', 'Search'. style: arrow "
                    "(default), circle, underline, highlight, box, pointer. label: short advice bubble text.",
     "parameters": {"type": "OBJECT", "properties": {
         "target": {"type": "STRING"}, "style": {"type": "STRING"}, "label": {"type": "STRING"},
         "color": {"type": "STRING"}, "background": {"type": "STRING"}, "stay": {"type": "BOOLEAN"},
         "user_words": {"type": "STRING"}}, "required": ["target", "user_words"]}},
    {"name": "screen_targets",
     "description": "Read the current screen locally (Windows OCR) and list numbered clickable targets with text and "
                    "coordinates. Read-only — nothing is clicked. Use before vision_click. Optional filter keeps only "
                    "lines containing those words (e.g. 'Save'). user_words: the user's own words that asked for this.",
     "parameters": {"type": "OBJECT", "properties": {"filter": {"type": "STRING"}, "user_words": {"type": "STRING"}},
                    "required": ["user_words"]}},
    {"name": "vision_click",
     "description": "Click a numbered screen target from the last screen_targets result (Set-of-Mark): target = "
                    "number ('3') or exact visible text; action = click (default), double_click or right_click. Risky "
                    "labels (send/submit/pay/delete…) are confirmed with the user automatically; moving the mouse pauses "
                    "Deep. user_words: the user's own words that asked for this. verify=true: verify the screen changed after "
                    "clicking and retry with fresh OCR targets once.",
     "parameters": {"type": "OBJECT", "properties": {"target": {"type": "STRING"}, "action": {"type": "STRING"},
                                                    "user_words": {"type": "STRING"}},
                    "required": ["target", "user_words"]}},
    {"name": "play_game",
     "description": "Play an interactive game WITH the user in Deep's own game window on their PC (never opens a "
                    "website, never tell the user to play alone). Games: "
                    "tic tac toe, connect four, rock paper scissors, guess the number, hangman, memory match. "
                    "action=start: pass game and optional move ('easy', 'hard', 'you start', 'you guess', 'best of 5', "
                    "'between 1 and 50'). action=move: pass the user's move/answer in move ('center', 'top left', 'column "
                    "4', 'rock', '42', 'higher', 'letter A', 'flip 5', 'you guess'). action=restart, stop or status. "
                    "user_words: the user's own words that asked for this.",
     "parameters": {"type": "OBJECT", "properties": {
         "action": {"type": "STRING", "description": "start | move | restart | stop | status"},
         "game": {"type": "STRING"}, "move": {"type": "STRING"}, "user_words": {"type": "STRING"}},
         "required": ["action", "user_words"]}},
    {"name": "phone_screen_watch",
     "description": "Watch the user's Android phone screen LIVE on the PC Live Dashboard (Phone tab): action=start "
                    "keeps streaming his phone screen to the PC until he says stop; action=stop stops it; action=status "
                    "reports it. Use for 'phone ki screen dekhta raho', 'keep watching my phone screen', 'PC par phone "
                    "ki screen dikhao', 'phone ki screen dekhna band karo', 'stop watching my phone screen'. "
                    "user_words: the user's own words that asked for this.",
     "parameters": {"type": "OBJECT", "properties": {
         "action": {"type": "STRING", "description": "start | stop | status"},
         "user_words": {"type": "STRING"}}, "required": ["action", "user_words"]}},
    {"name": "current_context",
     "description": "Instantly report the app/window in front and the active Chrome tab/title/URL/open tabs on this PC "
                    "(local, free, opens nothing). Use when asked where am I / what is open / which window or Chrome tab, "
                    "and before opening Chrome or any app so you reuse what is already open.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "search_brain",
     "description": "Search Deepanshu's local Second Brain: his CV, attached PDFs, website, indexed sources, GitHub repos "
                    "and memories. Local and free. Use first for questions about his background/documents and answer "
                    "from the snippets, naming the file or page.",
     "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}},
    {"name": "autofill_form",
     "description": "Fill the active Chrome tab's form (Google Forms, job applications, registrations) from Deepanshu "
                    "Sharma's saved profile and CV, including Google Forms radio choices and dropdowns, custom "
                    "question mappings, and multi-page forms (clicks Next/Aage; never Submit/Send/Clear). Never "
                    "fills payment, bank, password, OTP or ID fields.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "go_to_sleep", "description": "The user is done talking to Deep for now.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "look", "description": "Look through the PC camera once (one picture, read by a vision model) "
     "and get a short description that answers the question.",
     "parameters": {"type": "OBJECT", "properties": {"question": {"type": "STRING"}}, "required": ["question"]}},
]}]


_GREET = r"(?:hey|hi|so|okay|ok|yeah|yes|and|but|arre|acha|achha|listen|sun|suno)"
_NAMED = re.compile(rf"^\W*(?:{_GREET}\W+){{0,3}}([A-Z][a-z]{{2,}}|[\u0900-\u097F]{{2,}})\s*(?:ji|bhai|sir)?\s*[,?!]", re.I)


def addressed_elsewhere(text: str) -> bool:
    """ "Abhishek, have we concluded…", "Rahul, did you…": said to a person, not to Deep."""
    m = _NAMED.match(text or "")
    if not m:
        return False
    from .voice import _is_wake
    name = m.group(1)
    return not _is_wake(name) and name.lower() not in ("deep", "vani", "please", "okay", "now", "also", "then", "wait",
                                                         "sorry", "thanks", "no", "yes", "fine", "good", "great")


class _Player:
    """Plays Deep's voice as it streams in. A new reply or an interruption clears what's left."""

    def __init__(self):
        self._buf = np.zeros(0, dtype=np.int16)
        self._lock = threading.Lock()
        self.last_sound = 0.0
        self.level = 0.0
        self._stream = sd.OutputStream(samplerate=OUT_RATE, channels=1, dtype="int16", blocksize=1200,
                                       callback=self._cb)
        self._stream.start()

    def _cb(self, out, frames, t, status):
        with self._lock:
            n = min(frames, len(self._buf))
            out[:n, 0] = self._buf[:n]
            out[n:, 0] = 0
            if n:
                self.level = float(np.abs(self._buf[:n]).mean()) / 6000
                self._buf = self._buf[n:]
                self.last_sound = time.time()

    def add(self, pcm: bytes) -> None:
        with self._lock:
            self._buf = np.concatenate([self._buf, np.frombuffer(pcm, dtype="<i2")])

    def clear(self) -> None:
        with self._lock:
            self._buf = np.zeros(0, dtype=np.int16)

    def talking(self) -> bool:
        with self._lock:
            pending = len(self._buf) > 0
        return pending or time.time() - self.last_sound < 0.5


class Conversation:
    """One Gemini Live voice session. Thread-safe: the listener streams audio in, tasks tell results."""

    def __init__(self, api_key: str, model: str, voice: str, on_tool: Callable[[str, dict], dict],
                 on_event: Callable[[str, str], None] = lambda kind, text: None,
                 custom_instructions: str = "", reply_language: str = "auto"):
        self.api_key, self.model, self.voice = api_key, model, voice
        self.on_tool, self.on_event = on_tool, on_event
        self.custom_instructions = (custom_instructions or "").strip()
        self.reply_language = normalize_reply_language(reply_language)
        self.player: _Player | None = None
        self._out: queue.Queue = queue.Queue()   # messages to send (dicts); None closes
        self._notes: list[str] = []              # results to tell once the user stops talking
        self._user_talking = False
        self._ws = None
        self._handle = None                      # session resumption handle, to reconnect seamlessly
        self._alive = False
        self.current_input = ""
        self.heard = ""                          # what the user said recently (for the guardrail)
        self.last_activity = time.time()
        self._lock = threading.Lock()
        self.session_id = ""
        self._turn_t0: float | None = None
        self._digest: list[str] = []  # last few exchanges kept across context-refresh reconnects (fluency/continuity)

    # ---- lifecycle ----
    def open(self) -> None:
        if self._alive:
            return
        if self.player is None:
            self.player = _Player()
        self._alive = True
        self.last_activity = time.time()
        self.current_input = ""
        self.heard = ""
        self.session_id = f"voice-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        self._turn_t0 = None
        self._digest = []
        self._out = queue.Queue()
        self._gen = getattr(self, "_gen", 0) + 1
        threading.Thread(target=self._run, args=(self._gen,), daemon=True, name="vani-conversation").start()

    def close(self) -> None:
        self._alive = False
        self._out.put(None)
        if self.player:
            self.player.clear()

    @property
    def is_open(self) -> bool:
        return self._alive

    def is_talking(self) -> bool:
        return bool(self.player and self.player.talking())

    # ---- input ----
    def interrupt(self, user_talking: bool = True) -> None:
        """Barge-in (hotkey/tray): stop playing Deep's audio now and let the listener take the user's voice."""
        self._user_talking = user_talking
        self.last_activity = time.time()
        if self.player:
            self.player.clear()

    def speech_start(self) -> None:
        if getattr(self, "_turn_t0", None) is None:
            self._turn_t0 = time.time()
        self._user_talking = True
        self.last_activity = time.time()
        if self.player:
            self.player.clear()  # he started talking: Deep stops

    def send_audio(self, pcm16: bytes) -> None:
        self.last_activity = time.time()
        self._out.put({"realtimeInput": {"audio": {"data": base64.b64encode(pcm16).decode(),
                                                     "mimeType": f"audio/pcm;rate={RATE}"}}})

    def send_frame(self, jpeg: bytes) -> bool:
        """Send one small JPEG of the user's screen as live video input (Skydive-style live view)."""
        if not self._alive or not jpeg:
            return False
        out = getattr(self, "_out", None)
        if out is None:
            return False
        try:
            if out.qsize() > 4:  # do not pile up old frames behind audio / notes
                return False
        except Exception:
            pass
        out.put({"realtimeInput": {"video": {"data": base64.b64encode(jpeg).decode(), "mimeType": "image/jpeg"}}})
        # Deliberately do NOT bump last_activity here: screen frames are not user activity. Updating it made
        # the idle timer never fire and kept streaming frames (and their Live tokens) for the whole session.
        return True

    def speech_end(self) -> None:
        self.last_activity = time.time()
        self._out.put({"realtimeInput": {"audioStreamEnd": True}})
        self._user_talking = False
        threading.Timer(0.8, self._flush_notes).start()

    def tell(self, text: str) -> None:
        """Tell the conversation something (a task finished, a question): Deep speaks about it."""
        if getattr(self, "_turn_t0", None) is None:
            self._turn_t0 = time.time()
        with self._lock:
            self._notes.append(text)
        if not self._user_talking:
            self._flush_notes()

    def _flush_notes(self) -> None:
        if self._user_talking:
            return
        with self._lock:
            notes, self._notes = self._notes, []
        if notes:
            self._out.put({"clientContent": {"turns": [{"role": "user", "parts": [{"text": "\n".join(notes)}]}],
                                             "turnComplete": True}})

    # ---- the session ----
    def _setup(self) -> dict:
        system_text = SYSTEM
        try:
            from . import owner as _owner
            system_text += "\n\n" + _owner.owner_block()
        except Exception:
            pass
        system_text += (
            "\n\nLIVE CONTEXT & MEMORY TOOLS:\n"
            "- current_context: instant local snapshot of the window in front and the active Chrome tab (title, URL, "
            "open tabs). Call it when he asks what is open / where am I / which Chrome tab, and before opening Chrome "
            "or any app so you reuse the existing window instead of opening a new one.\n"
            "- search_brain: local search over Deepanshu's CV, attached PDFs, website, notes, GitHub repos and memories. "
            "Call it first for questions about his background or documents and answer from the snippets, naming the "
            "file/page.\n"
            "- autofill_form: fill the active Chrome tab's form (Google Forms choices/dropdowns, job applications) from "
            "his profile, including custom question mappings and multi-page forms (clicks Next/Aage; never "
            "Submit/Send/Clear). It never fills payment/bank/password/OTP fields. For 'fill this form', call "
            "autofill_form directly.\n"
            "- Always address him as Deepanshu; talk casual Hinglish (tu/tum, never formal aap/ji/boliye), reply in "
            "at most ONE short sentence, and do more than you talk.\n"
            "EXAMPLES:\n"
            "He: \"Hello.\" → audio: \"Hi, bolo.\"\n"
            "He: \"Open Chrome, search X, switch to Agent mode, ask it to write a research paper, download the file "
            "when ready and send it to <contact>.\" → call start_task(instruction=\"Open Chrome, search X, switch to "
            "Agent mode, ask it to write/find a research paper, wait for the output, download the file and send it "
            "to <contact>\", user_words=\"<his exact words>\"), then audio: \"Chalu hai.\" (one call, whole chain).\n"
            "He: a song or chatter not meant for you → no audio and no tool call."
        )
        system_text += "\n\n" + reply_language_instruction(getattr(self, "reply_language", "auto"))
        custom = (getattr(self, "custom_instructions", "") or "").strip()
        if custom:
            system_text += ("\n\nTHE USER'S CUSTOM INSTRUCTIONS (standing preferences — always respect them, "
                            "unless they conflict with safety):\n" + custom[:1500])
        digest = getattr(self, "_digest", None) or []
        if digest:  # kept across cheap context-refresh reconnects so the conversation stays fluent and remembers
            system_text += ("\n\nRECENT CONVERSATION (before a context refresh — keep the thread, don't repeat "
                            "what was already said or done):\n" + "\n".join(digest[-4:]))
        try:  # cloud privacy: mask blocked personal categories anywhere in the system prompt
            from . import privacy as _privacy
            system_text = _privacy.redact(system_text)
        except Exception:
            pass
        s = {"model": f"models/{self.model}",
             "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                 "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice}}}},
             "systemInstruction": {"parts": [{"text": system_text}]},
             "tools": TOOLS,
             "proactivity": {"proactiveAudio": True},  # the model may ignore speech that isn't for it
             "inputAudioTranscription": {}, "outputAudioTranscription": {},
             "realtimeInputConfig": {"automaticActivityDetection": {
                 "silenceDurationMs": 550, "prefixPaddingMs": 300,
                 "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                 "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH"}},
             # Live bills the WHOLE remembered conversation on every turn, so keep it short: once it passes
             # ~16k tokens the oldest part (old camera pictures first of all) is dropped down to ~8k.
             "contextWindowCompression": {
                 "triggerTokens": int(os.environ.get("VANI_LIVE_MAX_TOKENS", "16000")),
                 "slidingWindow": {"targetTokens": int(os.environ.get("VANI_LIVE_KEEP_TOKENS", "8000"))}},
             "sessionResumption": {"handle": self._handle} if self._handle else {}}
        return {"setup": s}

    def _live(self, gen: int) -> bool:
        return self._alive and getattr(self, "_gen", 0) == gen

    def _run(self, gen: int) -> None:
        from websockets.sync.client import connect
        fails = 0
        q = self._out  # this conversation's outbox (a later open() gets a new one)
        while self._live(gen):
            try:
                with connect(LIVE_URL, additional_headers={"x-goog-api-key": self.api_key},
                             open_timeout=10, close_timeout=1, max_size=None) as ws:
                    ws.send(json.dumps(self._setup()))
                    ws.recv(timeout=10)  # setupComplete
                    print(f"[talk] connected ({self.model})")
                    fails = 0
                    self._ws = ws
                    sender = threading.Thread(target=self._send_loop, args=(ws, q), daemon=True)
                    sender.start()
                    self._recv_loop(ws, gen)
            except Exception as e:
                if not self._live(gen):
                    break
                fails += 1
                print(f"[talk] connection: {type(e).__name__}: {str(e)[:150]}")
                if fails >= 2:
                    self._handle = None  # a stale resumption handle: start fresh
                time.sleep(min(5, fails))
            finally:
                self._ws = None
        print("[talk] closed")

    def _send_loop(self, ws, q) -> None:
        while True:
            msg = q.get()
            if msg is None:
                try:
                    ws.close()
                except Exception:
                    pass
                return
            try:
                ws.send(json.dumps(msg))
            except Exception:
                q.put(msg)  # keep it for the reconnected session
                return

    def _recv_loop(self, ws, gen: int) -> None:
        said, turn_in, usage = "", "", None
        self._acted = False
        while self._live(gen):
            try:
                msg = json.loads(ws.recv(timeout=60))
            except TimeoutError:
                continue
            if "sessionResumptionUpdate" in msg:
                h = msg["sessionResumptionUpdate"].get("newHandle")
                if h:
                    self._handle = h
            if "goAway" in msg:
                print("[talk] server asked to reconnect")
                self._out.put(None)
                return
            if msg.get("usageMetadata"):
                usage = msg["usageMetadata"]  # the latest count for this turn; recorded when the turn completes
            if "toolCall" in msg:
                self._acted = True  # a real request: its reply is never gated
                self._tools(msg["toolCall"].get("functionCalls", []))
            sc = msg.get("serverContent") or {}
            if not sc:
                continue
            heard = (sc.get("inputTranscription") or {}).get("text", "")
            if heard:
                if getattr(self, "_turn_t0", None) is None:
                    self._turn_t0 = time.time()
                self.heard = (self.heard + heard)[-600:]
                turn_in += heard
                if heard.strip():
                    print(f"[talk] heard {heard.strip()[:120]!r}")
                self.on_event("heard", heard)
                self.current_input = turn_in.strip()
                if (sc.get("inputTranscription") or {}).get("finished"):
                    self.on_event("final_input", self.current_input)
            gated = not self._acted and addressed_elsewhere(turn_in)
            for part in (sc.get("modelTurn") or {}).get("parts", []):
                data = (part.get("inlineData") or {}).get("data")
                if data and self.player and not gated:
                    self.player.add(base64.b64decode(data))
                    self.last_activity = time.time()
            said += (sc.get("outputTranscription") or {}).get("text", "")
            if sc.get("interrupted") and self.player:
                self.player.clear()
            if sc.get("turnComplete"):
                self.on_event("final_input", turn_in.strip())
                self.current_input = ""
                usage_rec, c_turn, reset_needed = usage, 0.0, False
                if usage:
                    try:
                        from . import usage as cost
                        c_turn = cost.live_turn(self.model, usage, turn_in.strip(), said.strip())
                        print(f"[cost] voice turn ${c_turn:.5f} ({usage.get('promptTokenCount', 0)} in / "
                              f"{usage.get('responseTokenCount', 0)} out tokens)")
                        action, why = cost.check_turn(usage, c_turn)
                        if why:
                            print(f"[budget] {action}: {why}")
                        if action == "stop":
                            self.on_event("budget", why)  # the app closes the conversation
                        elif action == "reset":
                            self.on_event("budget_reset", why)
                            reset_needed = True
                    except Exception as e:
                        print(f"[cost] {e}")
                    usage = None
                t0 = getattr(self, "_turn_t0", None)
                latency_ms = ((time.time() - t0) * 1000.0) if t0 else None
                if (turn_in.strip() or said.strip()) and not gated:
                    self._store_turn(turn_in, said, usage_rec, c_turn, latency_ms)
                self._turn_t0 = None
                if reset_needed:
                    self._handle = None   # reconnect with NO memory: the piled-up context is gone
                    self._out.put(None)   # closes this socket; _run reconnects fresh
                    return
                if said.strip():
                    if gated:
                        print(f"[talk] kept quiet (said to someone else: {turn_in.strip()[:80]!r})")
                    else:
                        self.on_event("said", said.strip())
                said, turn_in, self._acted = "", "", False

    def _store_turn(self, turn_in: str, said: str, usage: dict | None, cost_usd: float,
                    latency_ms: float | None = None) -> None:
        """Persist local voice transcript + latency/tokens/cost (and audit the assistant turn). Skips gated talk."""
        try:
            from . import dashboard
            model = self.model
            sid = getattr(self, "session_id", "") or "voice"
            u = usage or {}
            tin = int(u.get("promptTokenCount", 0) or 0)
            tout = int(u.get("responseTokenCount", 0) or 0)
            u_txt, a_txt = (turn_in or "").strip(), (said or "").strip()
            if u_txt or a_txt:
                dg = getattr(self, "_digest", None)
                if dg is None:
                    dg = self._digest = []
                line = ((f"User: {u_txt[:180]}\n" if u_txt else "") + (f"Deep: {a_txt[:240]}" if a_txt else "")).strip()
                if len(line) > 8:
                    dg.append(line)
                    del dg[:-4]  # last 4 exchanges only (keeps the system prompt tiny)
            if u_txt:
                dashboard.record_voice_turn("user", u_txt, latency_ms=None, model=model, session_id=sid,
                                            meta={"turn": True})
            if a_txt:
                dashboard.record_voice_turn("assistant", a_txt, latency_ms=latency_ms, model=model,
                                            session_id=sid, prompt_tokens=tin, response_tokens=tout,
                                            cost_usd=float(cost_usd or 0.0), meta={"turn": True})
        except Exception as e:
            print(f"[transcript] {e}")

    def _tools(self, calls: list[dict]) -> None:
        responses = []
        for fc in calls:
            name, args = fc.get("name", ""), fc.get("args") or {}
            if name == "look":  # a few seconds (camera + GPT-6.3 Astra): answered from its own thread
                threading.Thread(target=self._look, args=(fc.get("id"), str(args.get("question", ""))),
                                 daemon=True, name="look").start()
                continue
            try:
                result = self.on_tool(name, args)
            except Exception as e:
                result = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
            try:  # cloud privacy: redact blocked personal values from every tool result sent back to the model
                from . import privacy as _privacy
                if isinstance(result, dict):
                    result = {k: (_privacy.redact(v) if isinstance(v, str) else v) for k, v in result.items()}
                elif isinstance(result, str):
                    result = _privacy.redact(result)
            except Exception:
                pass
            self.last_activity = time.time()
            responses.append({"id": fc.get("id"), "name": name, "response": result})
        if responses:
            self._out.put({"toolResponse": {"functionResponses": responses}})

    def _look(self, call_id, question: str) -> None:
        """Camera pictures go to GPT-6.3 Astra (vani/eyes.py); only its words come back here, never a picture."""
        try:
            from . import eyes
            seen = eyes.look(question)
        except Exception as e:
            seen = f"The camera look failed: {type(e).__name__}: {str(e)[:150]}"
        self.on_event("camera", f"looked ({question[:60]}): {seen[:160]}")
        self.last_activity = time.time()
        self._out.put({"toolResponse": {"functionResponses": [
            {"id": call_id, "name": "look", "response": {"result": seen}}]}})
