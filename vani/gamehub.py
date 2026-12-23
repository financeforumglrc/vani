"""Interactive games Deep plays WITH the user, inside her own game window (no website, no AI call needed).

Pure Python logic shared by the Live voice tools (``play_game``), quick commands ("play tic tac toe"),
typed commands and the Qt ``GameWindow``. One game runs at a time in ``HUB``; every change returns a short
text result for Deep to say and emits the game's state dict so the window repaints.

Games: tic-tac-toe (perfect/normal/easy), connect four (alpha-beta), rock-paper-scissors, guess the number
(Deep thinks OR Deep guesses), hangman and memory match.
"""
from __future__ import annotations

import random
import re
import threading
from functools import lru_cache

# ------------------------------------------------------------------ helpers
def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", (text or "").lower().replace("-", " ")).split())


def _board_line(rows) -> str:
    return " / ".join("".join(str(c) for c in row) for row in rows)


_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
                 "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20}
_HINDI_NUM = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7,
              "aath": 8, "nau": 9}


def looks_like_move(text: str) -> bool:
    """Cheap check used only in non-Live listening: is this clearly a move/answer for an active game?"""
    s = _norm(text)
    if not s:
        return False
    if re.search(r"\b(rock|paper|scissors|scissor|stone|pathar|kagaz|kagaj|kainchi|qainchi|higher|lower|correct|"
                 r"greater|smaller|bigger|guess|letter|word|flip|card|column|col|row|square|cell|center|"
                 r"centre|middle|corner|top|bottom|left|play again|rematch|restart|new game|one more|give up|"
                 r"you guess|stop game|quit game|end game|stop playing|status|board)\b", s):
        return True
    if re.search(r"\b(?:correct|yes|no|haan|sahi)\b", s):
        return True
    if re.fullmatch(r"[a-z]", s):
        return True
    if re.search(r"\d", s):
        return True
    return False


def _num_in(text: str) -> int | None:
    s = _norm(text)
    m = re.search(r"\b(\d{1,3})\b", s)
    if m:
        return int(m.group(1))
    for w in s.split():
        if w in _HINDI_NUM:
            return _HINDI_NUM[w]
        if w in _NUMBER_WORDS:
            return _NUMBER_WORDS[w]
    return None


_STOP_RE = re.compile(r"(?:please\s+)?(?:stop|quit|exit|end|close|finish|band|bandh)\s+(?:the\s+|this\s+|my\s+)?"
                      r"(?:game|playing|khel)(?:\s+please)?|(?:please\s+)?(?:stop|quit)\s+(?:it|this)\s+game|"
                      r"^(?:stop|quit)\s+(?:the\s+)?game$|game\s+(?:stop|band(?:\s+karo)?)|"
                      r"(?:band|bandh|stop|quit)\s+(?:karo\s+|kar\s+do\s+)?(?:the\s+|this\s+|ye\s+|yeh\s+)?(?:game|khel)|"
                      r"khel\s+band(?:\s+karo)?", re.I)
_AGAIN_RE = re.compile(r"(?:please\s+)?(?:play\s+again|rematch|restart(?:\s+(?:the\s+)?(?:game|round))?|"
                       r"new\s+(?:game|round)|one\s+more(?:\s+(?:game|round|time))?|again|phir\s+se(?:\s+khelo)?|"
                       r"ek\s+aur\s+baar|dobara)", re.I)
_STATUS_RE = re.compile(r"(?:show|what(?:'s| is))\s+(?:the\s+)?(?:board|game|status|score)|whose\s+turn|"
                        r"how(?:'s| is)\s+the\s+game(?:\s+going)?|game\s+status|score\s+kya\s+hai", re.I)


class GameBase:
    id = "game"
    title = "Game"
    kind = "custom"
    scores: dict

    def __init__(self, options: str = "", rng: random.Random | None = None):
        self.options = (options or "").strip()
        self.rng = rng or random.Random()
        self.scores = {"you": 0, "deep": 0, "draws": 0}
        self.message = ""
        self.over = False

    def start_text(self) -> str:
        return self.message

    def handle(self, text: str) -> str | None:
        return None

    def click(self, kind: str, value) -> str | None:
        return None

    def tick(self) -> bool:
        return False

    def restart(self) -> str:
        self.message = self.start_text()
        return self.message

    def status_text(self) -> str:
        return self.message or self.start_text()

    def state(self) -> dict:
        return {"game": self.id, "title": self.title, "kind": self.kind, "over": bool(self.over),
                "scores": dict(self.scores), "message": self.message, "status": self.status_line(),
                "hint": self.hint()}

    def status_line(self) -> str:
        return ""

    def hint(self) -> str:
        return "Say 'play again' for a rematch or 'stop game' to quit."


# ================================================================== Tic-Tac-Toe
LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
_CELL_NAMES = ("top left", "top center", "top right", "middle left", "center", "middle right",
               "bottom left", "bottom center", "bottom right")


def tic_winner(board) -> str | None:
    s = "".join(board)
    for a, b, c in LINES:
        if s[a] in "XO" and s[a] == s[b] == s[c]:
            return s[a]
    return None


def tic_win_line(board) -> list[int] | None:
    s = "".join(board)
    for a, b, c in LINES:
        if s[a] in "XO" and s[a] == s[b] == s[c]:
            return [a, b, c]
    return None


@lru_cache(maxsize=8192)
def _tic_best(s: str, player: str):
    """Perfect minimax for tic-tac-toe. Returns (score, move) from `player`'s point of view."""
    w = tic_winner(s)
    if w:
        return -1, None  # the previous player just completed a line: bad for the player to move now
    if "." not in s:
        return 0, None
    score, move = -2, None
    other = "O" if player == "X" else "X"
    for k in (4, 0, 2, 6, 8, 1, 3, 5, 7):
        if s[k] != ".":
            continue
        v = -_tic_best(s[:k] + player + s[k + 1:], other)[0]
        if v > score:
            score, move = v, k
    return score, move


def _parse_tic_cell(text: str) -> int | None:
    s = _norm(text)
    if not s:
        return None
    if re.search(r"\b(?:play again|rematch|restart|new game|one more)\b", s):
        return None
    m = re.search(r"\b(?:row\s*)?([1-3])\s*(?:,|and)?\s*(?:col(?:umn)?|c)\s*([1-3])\b", s) or \
        re.search(r"\br([1-3])\s*c([1-3])\b", s)
    if m:
        return (int(m.group(1)) - 1) * 3 + (int(m.group(2)) - 1)
    table = [
        (("top left", "upper left", "upar left", "top left corner"), 0),
        (("top center", "top centre", "top middle", "upper middle", "top center"), 1),
        (("top right", "upper right", "upar right", "top right corner"), 2),
        (("middle left", "center left", "centre left", "left middle", "middle left"), 3),
        (("center", "centre", "middle", "beech", "beech mein", "madhy", "center square", "middle square"), 4),
        (("middle right", "center right", "centre right", "right middle"), 5),
        (("bottom left", "lower left", "neeche left", "bottom left corner"), 6),
        (("bottom center", "bottom centre", "bottom middle", "lower middle"), 7),
        (("bottom right", "lower right", "neeche right", "bottom right corner"), 8),
    ]
    for names, idx in table:
        for n in names:
            if re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", s):
                return idx
    # bare cell numbers 1-9 ("5", "square 5", "cell 5", "put X in 5") - only one number in the text
    nums = re.findall(r"\b([1-9])\b", s)
    if len(nums) == 1 and not re.search(r"\b(?:row|column|col)\b", s):
        return int(nums[0]) - 1
    m = re.fullmatch(r"(?:square|cell|box|number|spot|position|go|play|pick|put x in|place x in|mark)?\s*"
                     r"(one|two|three|four|five|six|seven|eight|nine)", s)
    if m:
        return _NUMBER_WORDS[m.group(1)] - 1
    return None


class TicTacToe(GameBase):
    id = "tic"
    title = "Tic-Tac-Toe"
    kind = "grid"
    rows = cols = 3

    def __init__(self, options: str = "", rng: random.Random | None = None):
        super().__init__(options, rng)
        o = _norm(options)
        self.difficulty = "easy" if "easy" in o or "aasan" in o else "medium" if "medium" in o or "normal" in o else "hard"
        self._deep_first = any(k in o for k in ("you start", "you go first", "you begin", "deep starts", "deep first",
                                                "you first", "pehle tum", "tum pehle"))
        self._new_round()

    def _new_round(self) -> None:
        self.board = ["."] * 9
        self.player, self.deep = ("O", "X") if self._deep_first else ("X", "O")
        self.win_line: list[int] | None = None
        self.winner: str | None = None
        self.over = False
        if self._deep_first:
            move = self._deep_move()
            self.board[move] = self.deep
            self.win_line = tic_win_line(self.board)
            self.message = (f"Tic-tac-toe! I'm {self.deep} and I go first — I played {self.deep} in the "
                            f"{_CELL_NAMES[move]}. You're {self.player}. Your turn — click a square or say a cell "
                            f"like center or bottom right. Board: {self._board_text()}.")
        else:
            self.message = (f"Tic-tac-toe! You're {self.player} and go first. Click a square or say a cell like "
                            f"center, top left, bottom right (or a number 1-9). Board: {self._board_text()}.")

    def _board_text(self) -> str:
        b = self.board
        return " / ".join("".join(b[r * 3:r * 3 + 3]) for r in range(3))

    def _apply_scores(self) -> None:
        if self.winner == "you":
            self.scores["you"] += 1
        elif self.winner == "deep":
            self.scores["deep"] += 1
        elif self.winner == "draw":
            self.scores["draws"] += 1

    def _score_text(self) -> str:
        return f"Score: you {self.scores['you']}, me {self.scores['deep']}, draws {self.scores['draws']}."

    def _deep_move(self) -> int | None:
        empties = [i for i, c in enumerate(self.board) if c == "."]
        if not empties:
            return None
        if self.difficulty == "easy":
            return self.rng.choice(empties)
        if self.difficulty == "medium" and len(empties) > 1 and self.rng.random() < 0.35:
            return self.rng.choice(empties)
        move = _tic_best("".join(self.board), self.deep)[1]
        return move if move in empties else self.rng.choice(empties)

    def _apply_move(self, idx: int) -> str:
        if self.over or tic_win_line(self.board) or "." not in self.board:
            self.over = True
            return "This round is over. Say 'play again' for a rematch, or 'stop game' to quit."
        if self.board[idx] != ".":
            return f"{_CELL_NAMES[idx].capitalize()} is already taken. Pick an empty square — say its name or number."
        self.board[idx] = self.player
        line = tic_win_line(self.board)
        if line:
            self.win_line, self.over, self.winner = line, True, "you"
            self._apply_scores()
            return (f"You played {self.player} in the {_CELL_NAMES[idx]} — three in a row, you win this round! "
                    f"{self._score_text()} Say 'play again' for a rematch. Board: {self._board_text()}.")
        if "." not in self.board:
            self.over, self.winner = True, "draw"
            self._apply_scores()
            return (f"You played {self.player} in the {_CELL_NAMES[idx]}. It's a draw! {self._score_text()} "
                    f"Say 'play again' for a rematch. Board: {self._board_text()}.")
        move = self._deep_move()
        self.board[move] = self.deep
        dline = tic_win_line(self.board)
        msg = f"You played {self.player} in the {_CELL_NAMES[idx]}. I played {self.deep} in the {_CELL_NAMES[move]}."
        if dline:
            self.win_line, self.over, self.winner = dline, True, "deep"
            self._apply_scores()
            return (f"{msg} Three in a row — I win this round! {self._score_text()} Say 'play again' for a rematch. "
                    f"Board: {self._board_text()}.")
        if "." not in self.board:
            self.win_line, self.over, self.winner = None, True, "draw"
            self._apply_scores()
            return (f"{msg} The board is full — it's a draw! {self._score_text()} Say 'play again' for a rematch. "
                    f"Board: {self._board_text()}.")
        return f"{msg} Your turn. Board: {self._board_text()}."

    def handle(self, text: str) -> str | None:
        idx = _parse_tic_cell(text)
        if idx is None:
            return None
        if self.over:
            return "This round is over. Say 'play again' for a rematch, or 'stop game' to quit."
        return self._apply_move(idx)

    def click(self, kind: str, value) -> str | None:
        if kind == "cell":
            try:
                idx = int(value)
            except (TypeError, ValueError):
                return None
            if 0 <= idx <= 8:
                return self._apply_move(idx)
        return None

    def restart(self) -> str:
        self._new_round()
        return self.message

    def status_text(self) -> str:
        if self.over:
            return {"you": "You won this round!", "deep": "I won this round.", "draw": "It's a draw."}.get(
                self.winner, "Round over.") + f" {self._score_text()} Say 'play again'."
        return f"Tic-Tac-Toe ({self.difficulty}). {self.message}"

    def status_line(self) -> str:
        if self.over:
            return {"you": "You won this round!", "deep": "I won this round.", "draw": "It's a draw!"}.get(
                self.winner, "Round over")
        x, o = self.board.count("X"), self.board.count("O")
        turn = "X" if x == o else "O"
        # Deep always answers immediately, so normally it is the player's turn here.
        return f"Your turn — you're {self.player}" if turn == self.player else "Deep's turn"

    def hint(self) -> str:
        return "Click a square or say 'center', 'top left', 'bottom right' or a number 1-9."

    def state(self) -> dict:
        st = super().state()
        st.update({"rows": 3, "cols": 3, "cells": list(self.board), "win": list(self.win_line) if self.win_line else None,
                   "can_click": not self.over, "difficulty": self.difficulty})
        return st


# ================================================================== Connect Four
C4_ROWS, C4_COLS = 6, 7
C4_ORDER = (3, 2, 4, 1, 5, 0, 6)
_C4_WINDOWS = []


def _init_c4_windows():
    for r in range(C4_ROWS):
        for c in range(C4_COLS):
            for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                r3, c3 = r + 3 * dr, c + 3 * dc
                if 0 <= r3 < C4_ROWS and 0 <= c3 < C4_COLS:
                    _C4_WINDOWS.append(tuple((r + k * dr, c + k * dc) for k in range(4)))


_init_c4_windows()


def c4_new_board():
    return [["."] * C4_COLS for _ in range(C4_ROWS)]


def c4_next_row(board, col: int) -> int:
    for r in range(C4_ROWS - 1, -1, -1):
        if board[r][col] == ".":
            return r
    return -1


def c4_win_at(board, r: int, c: int, disk: str) -> list[int] | None:
    for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
        cells = [(r, c)]
        for sign in (1, -1):
            rr, cc = r + dr * sign, c + dc * sign
            while 0 <= rr < C4_ROWS and 0 <= cc < C4_COLS and board[rr][cc] == disk:
                cells.append((rr, cc))
                rr += dr * sign
                cc += dc * sign
        if len(cells) >= 4:
            cells.sort()
            return [rr * C4_COLS + cc for rr, cc in cells]
    return None


def _c4_flat(board):
    return [board[r][c] for r in range(C4_ROWS) for c in range(C4_COLS)]


def _c4_eval(board, me: str, opp: str) -> int:
    score = 0
    for r in range(C4_ROWS):
        v = board[r][3]
        if v == me:
            score += 4
        elif v == opp:
            score -= 4
    for w in _C4_WINDOWS:
        cm = co = 0
        for r, c in w:
            v = board[r][c]
            if v == me:
                cm += 1
            elif v == opp:
                co += 1
        if cm and co:
            continue
        if cm:
            score += (1, 4, 16, 80)[cm - 1]
        elif co:
            score -= (1, 4, 16, 80)[co - 1]
    return score


def _c4_negamax(board, player: str, opp: str, depth: int, alpha: int, beta: int, ply: int = 0):
    best, best_c = -10 ** 9, None
    for c in C4_ORDER:
        r = c4_next_row(board, c)
        if r < 0:
            continue
        board[r][c] = player
        if c4_win_at(board, r, c, player):
            val = 100000 - ply
        elif depth <= 1:
            val = _c4_eval(board, player, opp)
        else:
            val = -_c4_negamax(board, opp, player, depth - 1, -beta, -alpha, ply + 1)[0]
        board[r][c] = "."
        if val > best:
            best, best_c = val, c
        if best > alpha:
            alpha = best
        if alpha >= beta:
            break
    if best_c is None:
        return 0, None
    return best, best_c


def c4_best_move(board, disk: str, opp: str, depth: int = 5) -> int | None:
    # immediate win first (always take it), then alpha-beta
    for c in C4_ORDER:
        r = c4_next_row(board, c)
        if r >= 0:
            board[r][c] = disk
            win = c4_win_at(board, r, c, disk)
            board[r][c] = "."
            if win:
                return c
    _, col = _c4_negamax(board, disk, opp, depth, -10 ** 9, 10 ** 9)
    if col is None:
        col = next((c for c in C4_ORDER if c4_next_row(board, c) >= 0), None)
    return col


def _parse_c4_col(text: str) -> int | None:
    s = _norm(text)
    if not s:
        return None
    if "leftmost" in s or "far left" in s or "sabse left" in s or s == "first column":
        return 0
    if "rightmost" in s or "far right" in s or "sabse right" in s or s == "last column":
        return C4_COLS - 1
    if re.search(r"\b(?:middle|center|centre|beech|beech wala)\b", s) and not re.search(r"\d", s):
        return 3
    if "second from left" in s or "second column" in s:
        return 1
    if "second from right" in s or "sixth column" in s:
        return 5
    m = re.search(r"\b(\d)\b", s)
    if m:
        v = int(m.group(1))
        return v - 1 if 1 <= v <= C4_COLS else None
    m = re.search(r"\b(one|two|three|four|five|six|seven|ek|do|teen|char|chaar|paanch|panch|chhe|saat)\b", s)
    if m:
        w = m.group(1)
        v = _HINDI_NUM.get(w) or _NUMBER_WORDS.get(w)
        return v - 1 if v and 1 <= v <= C4_COLS else None
    if re.fullmatch(r"(?:please\s+)?(?:drop|put|play|go|throw)\b.*", s):  # "drop it"
        return None
    return None


class ConnectFour(GameBase):
    id = "connect4"
    title = "Connect Four"
    kind = "connect4"
    rows, cols = C4_ROWS, C4_COLS

    def __init__(self, options: str = "", rng: random.Random | None = None):
        super().__init__(options, rng)
        o = _norm(options)
        self._deep_first = any(k in o for k in ("you start", "you go first", "deep starts", "you first"))
        self.player, self.deep = ("Y", "R") if self._deep_first else ("R", "Y")
        self._new_round()

    def _new_round(self) -> None:
        self.board = c4_new_board()
        self.win_line: list[int] | None = None
        self.winner: str | None = None
        self.over = False
        if self._deep_first:
            self._deep_drop()
            self.message = (f"Connect Four! I'm {self.deep} and go first. I dropped {self.deep} in column "
                            f"{self._last_col + 1}. You're {self.player}. Pick a column 1-7. Board: {self._board_text()}.")
        else:
            self.message = (f"Connect Four! You're {self.player} and go first. Click a column or say 'column 4' "
                            f"(columns 1-7). Get four in a row. Board: {self._board_text()}.")

    def _board_text(self) -> str:
        return _board_line(self.board)

    def _drop(self, col: int, disk: str) -> int:
        r = c4_next_row(self.board, col)
        self.board[r][col] = disk
        line = c4_win_at(self.board, r, col, disk)
        return line

    def _deep_drop(self) -> str | None:
        col = c4_best_move(self.board, self.deep, self.player, depth=5)
        if col is None:
            return None
        self._last_col = col
        return self._drop(col, self.deep)

    def _apply_col(self, col: int) -> str:
        if self.over:
            return "The round is over. Say 'play again' for a rematch, or 'stop game' to quit."
        if not (0 <= col < C4_COLS):
            return "Pick a column from 1 to 7."
        r = c4_next_row(self.board, col)
        if r < 0:
            return f"Column {col + 1} is full. Pick another column from 1 to 7."
        line = self._drop(col, self.player)
        if line:
            self.win_line, self.over, self.winner = line, True, "you"
            self.scores["you"] += 1
            return (f"You dropped {self.player} in column {col + 1} — four in a row, you win! {self._score_text()} "
                    f"Say 'play again' for a rematch. Board: {self._board_text()}.")
        if all(v != "." for row in self.board for v in row):
            self.over, self.winner = True, "draw"
            self.scores["draws"] += 1
            return f"It's a draw — the board is full! {self._score_text()} Say 'play again' for a rematch."
        dline = self._deep_drop()
        dcol = getattr(self, "_last_col", 0)
        msg = f"You dropped {self.player} in column {col + 1}. I dropped {self.deep} in column {dcol + 1}."
        if dline:
            self.win_line, self.over, self.winner = dline, True, "deep"
            self.scores["deep"] += 1
            return (f"{msg} Four in a row — I win! {self._score_text()} Say 'play again' for a rematch. "
                    f"Board: {self._board_text()}.")
        if all(v != "." for row in self.board for v in row):
            self.over, self.winner = True, "draw"
            self.scores["draws"] += 1
            return f"{msg} The board is full — it's a draw! {self._score_text()} Say 'play again'."
        return f"{msg} Your turn. Board: {self._board_text()}."

    def _score_text(self) -> str:
        return f"Score: you {self.scores['you']}, me {self.scores['deep']}, draws {self.scores['draws']}."

    def handle(self, text: str) -> str | None:
        col = _parse_c4_col(text)
        if col is None:
            return None
        if self.over:
            return "The round is over. Say 'play again' for a rematch, or 'stop game' to quit."
        return self._apply_col(col)

    def click(self, kind: str, value) -> str | None:
        if kind == "col":
            try:
                col = int(value)
            except (TypeError, ValueError):
                return None
            return self._apply_col(col)
        return None

    def restart(self) -> str:
        self._new_round()
        return self.message

    def status_text(self) -> str:
        if self.over:
            return {"you": "You won!", "deep": "I won!", "draw": "It's a draw!"}.get(self.winner, "Game over.") + \
                f" {self._score_text()} Say 'play again'."
        return f"Connect Four. {self.message}"

    def status_line(self) -> str:
        if self.over:
            return {"you": "You won!", "deep": "I won!", "draw": "It's a draw!"}.get(self.winner, "Game over") + \
                f" {self._score_text()} Say 'play again'."
        return f"Your turn — you're {self.player}"

    def hint(self) -> str:
        return "Click a column or say 'column 4' (1-7). Four in a row wins."

    def state(self) -> dict:
        st = super().state()
        st.update({"rows": C4_ROWS, "cols": C4_COLS, "cells": _c4_flat(self.board),
                   "win": list(self.win_line) if self.win_line else None, "can_click": not self.over,
                   "player_disk": self.player, "deep_disk": self.deep})
        return st


# ================================================================== Rock-Paper-Scissors
_RPS_WORDS = {
    "rock": "rock", "stone": "rock", "pathar": "rock", "patthar": "rock", "boulder": "rock",
    "paper": "paper", "kagaz": "paper", "kagaj": "paper", "kaagaz": "paper", "page": "paper",
    "scissors": "scissors", "scissor": "scissors", "kainchi": "scissors", "qainchi": "scissors", "kainchy": "scissors",
}
_RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


def _parse_rps(text: str) -> str | None:
    s = _norm(text)
    if not s:
        return None
    s = re.sub(r"^(?:my (?:move|choice) is|i (?:choose|pick|play|select|go with|am choosing|pick)|"
               r"i m choosing|play|choose|pick|main|mai|me|mera|meri)\s+", "", s)
    s = re.sub(r"\s+(?:please|only|wala|wali)$", "", s)
    if s in _RPS_WORDS:
        return _RPS_WORDS[s]
    return None


class RockPaperScissors(GameBase):
    id = "rps"
    title = "Rock-Paper-Scissors"
    kind = "rps"

    def __init__(self, options: str = "", rng: random.Random | None = None):
        super().__init__(options, rng)
        o = _norm(options)
        target = 3
        m = re.search(r"\b(?:best of|first to)\s+(\d+)\b", o)
        if m:
            n = int(m.group(1))
            target = max(1, n // 2 + 1) if "best of" in o else max(1, min(20, n))
        elif "best of three" in o:
            target = 2
        elif "best of five" in o:
            target = 3
        elif "one round" in o or "single round" in o:
            target = 1
        self.target = target
        self._new_round()

    def _new_round(self) -> None:
        self.you, self.deep = 0, 0
        self.scores = {"you": 0, "deep": 0, "draws": 0}
        self.rounds = 0
        self.player_choice: str | None = None
        self.deep_choice: str | None = None
        self.match_winner: str | None = None
        self.over = False
        self.message = (f"Rock, paper, scissors! First to {self.target} wins. Say rock, paper or scissors "
                        f"(or click one).")

    def _apply(self, choice: str) -> str:
        if self.over:
            return "The match is over. Say 'play again' for a rematch, or 'stop game' to quit."
        deep = self.rng.choice(("rock", "paper", "scissors"))
        self.player_choice, self.deep_choice = choice, deep
        self.rounds += 1
        you, me = choice.capitalize(), deep.capitalize()
        if choice == deep:
            outcome = f"Both chose {you} — it's a tie!"
        elif _RPS_BEATS[choice] == deep:
            self.you += 1
            outcome = f"You chose {you}, I chose {me} — you win this round!"
        else:
            self.deep += 1
            outcome = f"You chose {you}, I chose {me} — I win this round."
        self.scores = {"you": self.you, "deep": self.deep, "draws": 0}
        msg = f"{outcome} Score: you {self.you}, me {self.deep} (first to {self.target})."
        if self.you >= self.target or self.deep >= self.target:
            self.over = True
            self.match_winner = "you" if self.you > self.deep else "deep"
            if self.match_winner == "you":
                return f"{msg} You won the match {self.you}-{self.deep}! Say 'play again' for a rematch."
            return f"{msg} I won the match {self.deep}-{self.you}! Say 'play again' for a rematch."
        return f"{msg} Next: rock, paper or scissors?"

    def handle(self, text: str) -> str | None:
        choice = _parse_rps(text)
        if choice is None:
            return None
        return self._apply(choice)

    def click(self, kind: str, value) -> str | None:
        if kind == "choice" and str(value) in ("rock", "paper", "scissors"):
            return self._apply(str(value))
        return None

    def restart(self) -> str:
        self._new_round()
        return self.message

    def status_text(self) -> str:
        if self.over:
            who = "You won" if self.match_winner == "you" else "I won"
            return f"Rock-Paper-Scissors: {who} the match {self.you}-{self.deep}. Say 'play again'."
        last = ""
        if self.player_choice:
            last = f" Last round: you {self.player_choice}, me {self.deep_choice}."
        return f"Rock-Paper-Scissors, first to {self.target}.{last} {self.message}"

    def status_line(self) -> str:
        if self.over:
            return f"{'You won' if self.match_winner == 'you' else 'Deep won'} the match!"
        return f"You {self.you}  ·  {self.deep} Deep  (first to {self.target})"

    def hint(self) -> str:
        return "Click Rock, Paper or Scissors — or just say your move."

    def state(self) -> dict:
        st = super().state()
        st.update({"player_choice": self.player_choice, "deep_choice": self.deep_choice, "target": self.target,
                   "over": self.over, "can_click": not self.over, "choices": ["rock", "paper", "scissors"]})
        return st


# ================================================================== Guess the Number
class GuessTheNumber(GameBase):
    id = "guess"
    title = "Guess the Number"
    kind = "guess"

    def __init__(self, options: str = "", rng: random.Random | None = None):
        super().__init__(options, rng)
        o = _norm(options)
        lo, hi = 1, 100
        m = re.search(r"\b(?:from\s+)?(\d{1,4})\s*(?:to|and|-|until)\s*(\d{1,4})\b", o) or \
            re.search(r"\bbetween\s+(\d{1,4})\s+and\s+(\d{1,4})\b", o)
        if m and int(m.group(1)) < int(m.group(2)):
            lo, hi = int(m.group(1)), min(9999, int(m.group(2)))
        else:
            m = re.search(r"\b(?:up to|upto|below|under|max(?:imum)?)\s+(\d{1,4})\b", o)
            if m and int(m.group(1)) >= 5:
                hi = min(9999, int(m.group(1)))
        self.lo, self.hi = lo, hi
        self._start_guess_mode = any(k in o for k in ("you guess", "you think", "you pick", "you play", "you guess it",
                                                      "i think of", "i'll think", "i have a number", "tum guess",
                                                      "tumsoch", "tum socho"))
        self._new_round(first=True)

    def _new_round(self, first: bool = False) -> None:
        self.over = False
        self.attempts = 0
        self.deep_tries = 0
        self.last_guess: int | None = None
        self.winner: str | None = None
        if first and self._start_guess_mode:
            self.mode = "guess"
        elif first:
            self.mode = "think"
        # on restart keep the same mode
        if self.mode == "think":
            self.secret = self.rng.randint(self.lo, self.hi)
            self.range_lo, self.range_hi = self.lo, self.hi
            self.message = (f"I'm thinking of a number from {self.lo} to {self.hi}. Guess it — say a number! "
                            f"(Or say 'you guess' and I'll guess your number.)")
        else:
            self.gl, self.gh = self.lo, self.hi
            self.current = (self.gl + self.gh) // 2
            self.guesses = [self.current]
            self.message = (f"Okay, you think of a number from {self.lo} to {self.hi}. I'll guess: is it "
                            f"{self.current}? Say higher, lower or correct.")

    def _switch_to_guess_mode(self) -> str:
        self.mode = "guess"
        self.over = False
        self.gl, self.gh = self.lo, self.hi
        self.current = (self.gl + self.gh) // 2
        self.guesses = [self.current]
        self.deep_tries = 0
        self.last_guess = None
        return (f"Okay, you think of a number from {self.lo} to {self.hi}. I'll guess: is it {self.current}? "
                f"Say higher, lower or correct.")

    def _think_guess(self, n: int | None) -> str:
        if n is None:
            return "Say a number to guess (or 'give up' / 'you guess')."
        if not (self.lo <= n <= self.hi):
            return f"My number is between {self.lo} and {self.hi}. Guess a number in that range."
        self.attempts += 1
        self.last_guess = n
        if n == self.secret:
            self.over, self.winner = True, "you"
            self.scores["you"] += 1
            return f"Yes! It's {self.secret}! You got it in {self.attempts} guess(es). Say 'play again' to play again."
        if n < self.secret:
            self.range_lo = max(self.range_lo, n + 1)
            return (f"{n} is too low — my number is higher than {n}. (Attempt {self.attempts}; range "
                    f"{self.range_lo}-{self.range_hi}.) Guess again.")
        self.range_hi = min(self.range_hi, n - 1)
        return (f"{n} is too high — my number is lower than {n}. (Attempt {self.attempts}; range "
                f"{self.range_lo}-{self.range_hi}.) Guess again.")

    def _guess_response(self, text: str) -> str | None:
        s = _norm(text)
        if not s:
            return None
        if re.search(r"\b(?:higher|bigger|greater|more|upar|zyada|bada|too low|low|increase|above)\b", s) and \
                not re.search(r"\b(?:not higher|lower)\b", s):
            return "higher"
        if re.search(r"\b(?:lower|smaller|less|neeche|kam|chhota|too high|high|decrease|below)\b", s) and \
                not re.search(r"\b(?:not lower|higher)\b", s):
            return "lower"
        if re.search(r"\b(?:correct|right|yes|yeah|yep|bingo|exactly|that s it|thats it|sahi|wohi|wahi|haan|got it)\b", s):
            return "correct"
        return None

    def _apply_guess_response(self, resp: str) -> str:
        if self.over:
            return "This round is over. Say 'play again' to start again."
        if resp == "correct":
            self.over, self.winner = True, "deep"
            self.scores["deep"] += 1
            try:
                self.deep_tries = self.guesses.index(self.current) + 1
            except ValueError:
                self.deep_tries = len(self.guesses)
            return (f"I got it! Your number is {self.current}. I guessed it in {self.deep_tries} "
                    f"tr{'y' if self.deep_tries == 1 else 'ies'}! Say 'play again' to play again.")
        if resp == "higher":
            self.gl = self.current + 1
        elif resp == "lower":
            self.gh = self.current - 1
        if self.gl > self.gh:
            self.over = True
            return ("Hmm, that can't be right — no number fits all your answers. Say 'play again' to start over.")
        self.current = (self.gl + self.gh) // 2
        self.guesses.append(self.current)
        return f"Is it {self.current}? Say higher, lower or correct."

    def handle(self, text: str) -> str | None:
        s = _norm(text)
        if not s:
            return None
        if re.search(r"\b(?:you guess|you guess it|you think of (?:a |the )?number|you think|you pick|swap|you play)\b", s) and \
                not re.search(r"\d", s):
            if self.mode == "think" and not self.over:
                return self._switch_to_guess_mode()
            return "I'm already guessing your number: is it %d?" % self.current
        if self.mode == "guess":
            resp = self._guess_response(text)
            if resp:
                return self._apply_guess_response(resp)
            # user may instead give a number? not meaningful here
            return None
        # ---- Deep thinks; user guesses ----
        if self.over:
            return "This round is over. Say 'play again' to play again, or 'stop game' to quit."
        if re.search(r"\b(?:give up|i give up|tell me|reveal|what is the number|what s the number|answer|surrender|haar)\b", s):
            self.over, self.winner = True, "deep"
            self.scores["deep"] += 1
            return f"The number was {self.secret}. Say 'play again' to try again."
        n = None
        # only react if this really looks like a guess (digits / number word / 'guess N')
        if re.search(r"\d", s) or re.search(r"\b(?:guess|is it|number|try)\b", s):
            n = _num_in(s)
        elif s in _NUMBER_WORDS or s in _HINDI_NUM:
            n = _num_in(s)
        elif re.fullmatch(r"(?:maybe|probably|i (?:say|choose|pick|guess)|my guess is|try)?\s*[a-z]+\s*", s):
            # a bare number word such as "fifty" not in _NUMBER_WORDS handled below
            pass
        if n is None:
            n = _num_words_compound(s)
        if n is None:
            return None
        return self._think_guess(n)

    def click(self, kind: str, value) -> str | None:
        if kind == "choice" and value in ("higher", "lower", "correct"):
            return self._apply_guess_response(str(value))
        return None

    def restart(self) -> str:
        self._new_round(first=False)
        return self.message

    def status_text(self) -> str:
        if self.over:
            if self.winner == "you":
                return f"You guessed my number {self.secret} in {self.attempts} guesses! Say 'play again'."
            if self.winner == "deep":
                if self.mode == "guess":
                    return f"I guessed your number {self.current} in {self.deep_tries} tries! Say 'play again'."
                return f"The number was {self.secret}. Say 'play again' to try again."
            return f"{self.message} Say 'play again'."
        if self.mode == "guess":
            return f"I'm guessing your number from {self.lo} to {self.hi}. Is it {self.current}? Say higher, lower or correct."
        return (f"Guess the Number. {self.message}")

    def status_line(self) -> str:
        if self.over:
            return {"you": "You got it!", "deep": "Deep got it!"}.get(self.winner, "Round over")
        return f"Attempts: {self.attempts}" if self.mode == "think" else f"Deep's guess #{len(self.guesses)}"

    def hint(self) -> str:
        if self.mode == "guess":
            return "Say 'higher', 'lower' or 'correct' (or click a button)."
        return "Say a number like 42. Say 'you guess' if you want Deep to guess."

    def state(self) -> dict:
        st = super().state()
        st.update({"mode": self.mode, "lo": self.lo, "hi": self.hi, "attempts": self.attempts,
                   "over": self.over, "winner": self.winner,
                   "range": [self.range_lo, self.range_hi] if self.mode == "think" else [self.gl, self.gh],
                   "current": self.current if self.mode == "guess" else None,
                   "deep_tries": self.deep_tries, "guesses": list(getattr(self, "guesses", [])),
                   "can_click": self.mode == "guess" and not self.over})
        return st


_COMPOUND_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
                  "ninety": 90}


def _num_words_compound(s: str) -> int | None:
    words = s.split()
    # strip filler words
    drop = {"i", "guess", "my", "is", "it", "the", "number", "try", "say", "maybe", "about", "guess.", "please",
            "choose", "pick", "go", "with", "a", "an"}
    words = [w for w in words if w not in drop]
    if not words:
        return None
    total, current = 0, None
    for w in words:
        if w in _COMPOUND_TENS:
            if current not in (None, 0):
                return None
            current = _COMPOUND_TENS[w]
        elif w == "hundred":
            total += (current if current else 1) * 100
            current = 0
        elif w == "thousand":
            total += (current if current else 1) * 1000
            current = 0
        elif w in _NUMBER_WORDS and _NUMBER_WORDS[w] < 10:
            if current in (None, 0):
                current = _NUMBER_WORDS[w]
            elif current in (20, 30, 40, 50, 60, 70, 80, 90):
                current += _NUMBER_WORDS[w]
            else:
                return None
        elif w in _NUMBER_WORDS:
            if current not in (None, 0):
                return None
            current = _NUMBER_WORDS[w]
        else:
            return None
    return total + (current or 0)


# ================================================================== Hangman
HANGMAN_WORDS = [
    ("PYTHON", "a programming language"), ("ELEPHANT", "an animal"), ("MANGO", "a fruit"),
    ("GUITAR", "a musical instrument"), ("MOUNTAIN", "nature"), ("ROCKET", "space"),
    ("CHOCOLATE", "a food"), ("FOOTBALL", "a sport"), ("DIAMOND", "a gem"), ("KEYBOARD", "a computer part"),
    ("BICYCLE", "a vehicle"), ("RAINBOW", "in the sky"), ("PIRATE", "a character"), ("VOLCANO", "nature"),
    ("PENGUIN", "an animal"), ("SUNFLOWER", "a flower"), ("TREASURE", "an adventure"), ("LIBRARY", "a place"),
    ("CROCODILE", "an animal"), ("PLANET", "space"), ("ORANGE", "a fruit"), ("BUTTERFLY", "an insect"),
    ("CASTLE", "a building"), ("DOLPHIN", "an animal"), ("PUZZLE", "a game"), ("THUNDER", "weather"),
    ("GALAXY", "space"), ("BANANA", "a fruit"), ("GARDEN", "a place"), ("MONKEY", "an animal"),
    ("SNOWMAN", "winter"), ("CANDLE", "a light"), ("BRIDGE", "a structure"), ("LION", "an animal"),
    ("TIGER", "an animal"), ("APPLE", "a fruit"), ("WATER", "a drink"), ("TRAIN", "a vehicle"),
    ("PLANE", "a vehicle"), ("SUNSET", "in the evening"), ("FLOWER", "a plant"), ("SCHOOL", "a place"),
]


class Hangman(GameBase):
    id = "hangman"
    title = "Hangman"
    kind = "hangman"
    MAX_WRONG = 6

    def __init__(self, options: str = "", rng: random.Random | None = None):
        super().__init__(options, rng)
        self._new_round()

    def _new_round(self) -> None:
        self.word, self.category = self.rng.choice(HANGMAN_WORDS)
        self.guessed: set[str] = set()
        self.wrong: set[str] = set()
        self.wrong_words: list[str] = []
        self.wrong_count = 0
        self.over = False
        self.result: str | None = None  # "saved" | "hung"
        self.message = (f"Hangman! I'm thinking of a {len(self.word)}-letter word ({self.category}). "
                        f"You have {self.MAX_WRONG} wrong guesses. Say a letter (like 'letter A') or click one.")

    def pattern(self) -> str:
        return " ".join(ch if ch in self.guessed else "_" for ch in self.word)

    def lives(self) -> int:
        return max(0, self.MAX_WRONG - self.wrong_count)

    def _guess_letter(self, ch: str) -> str:
        ch = ch.upper()
        if self.over:
            return "This round is over. Say 'play again' for a new word, or 'stop game' to quit."
        if not ("A" <= ch <= "Z"):
            return "Guess a single letter from A to Z."
        if ch in self.guessed or ch in self.wrong:
            return f"You already guessed {ch}. Pattern: {self.pattern()}. Lives left: {self.lives()}."
        if ch in self.word:
            self.guessed.add(ch)
            n = self.word.count(ch)
            found = f"Yes! {n} '{ch}'{'s' if n > 1 else ''}."
            if all(c in self.guessed for c in self.word):
                self.over, self.result = True, "saved"
                self.scores["you"] += 1
                return (f"{found} You saved him! The word was {self.word}. "
                        f"Saved {self.scores['you']}, hung {self.scores['deep']}. Say 'play again' for a new word.")
            return f"{found} {self.pattern()} — lives left: {self.lives()}. Next letter?"
        self.wrong.add(ch)
        self.wrong_count += 1
        if self.wrong_count >= self.MAX_WRONG:
            self.over, self.result = True, "hung"
            self.scores["deep"] += 1
            return (f"No {ch} in the word. That's {self.MAX_WRONG} wrong guesses — Hangman! The word was {self.word}. "
                    f"Saved {self.scores['you']}, hung {self.scores['deep']}. Say 'play again' for a new word.")
        return f"No {ch} in the word. {self.pattern()} — lives left: {self.lives()}. Wrong: {', '.join(sorted(self.wrong))}."

    def _guess_word(self, word: str) -> str:
        w = re.sub(r"[^A-Za-z]", "", word).upper()
        if not w:
            return "Say the word you want to guess."
        if self.over:
            return "This round is over. Say 'play again' for a new word, or 'stop game' to quit."
        if w == self.word:
            self.guessed.update(set(self.word))
            self.over, self.result = True, "saved"
            self.scores["you"] += 1
            return (f"Yes! The word is {self.word}! You saved him! Saved {self.scores['you']}, hung {self.scores['deep']}. "
                    f"Say 'play again' for a new word.")
        self.wrong_words.append(w)
        self.wrong_count += 1
        if self.wrong_count >= self.MAX_WRONG:
            self.over, self.result = True, "hung"
            self.scores["deep"] += 1
            return (f"No, the word isn't {w}. That's {self.MAX_WRONG} wrong guesses — Hangman! The word was "
                    f"{self.word}. Say 'play again' for a new word.")
        return f"No, the word isn't {w}. {self.pattern()} — lives left: {self.lives()}."

    def handle(self, text: str) -> str | None:
        s = text.strip()
        low = _norm(s)
        if not low:
            return None
        m = re.match(r"^(?:guess\s+(?:the\s+)?word|the\s+word\s+is|word\s+is|word|is\s+the\s+word|full\s+word)\s+([a-zA-Z]{2,})\s*$",
                     low)
        if m:
            return self._guess_word(m.group(1))
        m = re.match(r"^(?:guess\s+(?:the\s+|a\s+)?letter|letter|is\s+there\s+(?:an?\s+)?|does\s+it\s+have\s+(?:an?\s+)?|"
                     r"any)\s+([a-z])\b.*$", low)
        if m:
            return self._guess_letter(m.group(1))
        if re.fullmatch(r"[a-z]", low):
            return self._guess_letter(low)
        return None

    def click(self, kind: str, value) -> str | None:
        if kind == "letter":
            ch = str(value).strip().upper()
            if len(ch) == 1 and "A" <= ch <= "Z":
                return self._guess_letter(ch)
        return None

    def restart(self) -> str:
        self._new_round()
        return self.message

    def status_text(self) -> str:
        if self.over:
            if self.result == "saved":
                return f"You saved him! The word was {self.word}. Say 'play again' for a new word."
            return f"Hangman! The word was {self.word}. Say 'play again' for a new word."
        wrong = ", ".join(sorted(self.wrong) + self.wrong_words) or "none"
        return (f"Hangman ({self.category}): {self.pattern()}. Wrong: {wrong}. Lives left: {self.lives()}.")

    def status_line(self) -> str:
        if self.over:
            return "You saved him!" if self.result == "saved" else "Hangman!"
        return f"Lives left: {self.lives()}/{self.MAX_WRONG}"

    def hint(self) -> str:
        return "Say a letter (or 'letter A'), guess the word, or click a letter."

    def state(self) -> dict:
        st = super().state()
        st.update({"pattern": self.pattern(), "word_length": len(self.word), "category": self.category,
                   "guessed": sorted(self.guessed), "wrong": sorted(self.wrong) + self.wrong_words,
                   "wrong_count": self.wrong_count, "max_wrong": self.MAX_WRONG, "stage": self.wrong_count,
                   "over": self.over, "result": self.result, "word": self.word if self.over else "",
                   "can_click": not self.over})
        return st


# ================================================================== Memory Match
MEM_SYMBOLS = [("★", "#FFD166"), ("●", "#38BDF8"), ("▲", "#34D399"), ("■", "#F472B6"),
               ("◆", "#A78BFA"), ("♥", "#FB7185"), ("♣", "#FBBF24"), ("♠", "#60A5FA")]


class MemoryMatch(GameBase):
    id = "memory"
    title = "Memory Match"
    kind = "memory"
    rows = cols = 4

    def __init__(self, options: str = "", rng: random.Random | None = None):
        super().__init__(options, rng)
        self._new_round()

    def _new_round(self) -> None:
        deck = []
        for i, (sym, color) in enumerate(MEM_SYMBOLS):
            deck.append({"sym": sym, "color": color, "pair": i, "matched": False})
            deck.append({"sym": sym, "color": color, "pair": i, "matched": False})
        self.rng.shuffle(deck)
        self.cards = deck
        self.up: list[int] = []
        self.pending_hide: list[int] = []
        self.known: dict[int, str] = {}   # Deep's memory of every card she has seen
        self.turn = "you"
        self.you_pairs = 0
        self.deep_pairs = 0
        self.over = False
        self.winner = None
        self.message = ("Memory Match! 16 cards, 8 pairs — find the most pairs. Click a card or say "
                        "'flip 5'. You go first.")

    def _visible(self, idx: int) -> bool:
        return self.cards[idx]["matched"] or idx in self.up or idx in self.pending_hide

    def _settle(self) -> None:
        self.pending_hide = []

    def _remaining(self) -> list[int]:
        return [i for i, c in enumerate(self.cards) if not c["matched"]]

    def _finish(self) -> str | None:
        if self.you_pairs + self.deep_pairs < 8:
            return None
        self.over = True
        self._settle()
        self.up = []
        if self.you_pairs > self.deep_pairs:
            self.winner = "you"
            self.scores["you"] += 1
            return (f"All pairs found! You win {self.you_pairs}-{self.deep_pairs}. "
                    f"Score: you {self.scores['you']}, me {self.scores['deep']}. Say 'play again' for a rematch.")
        if self.deep_pairs > self.you_pairs:
            self.winner = "deep"
            self.scores["deep"] += 1
            return (f"All pairs found! I win {self.deep_pairs}-{self.you_pairs}. "
                    f"Score: you {self.scores['you']}, me {self.scores['deep']}. Say 'play again' for a rematch.")
        self.winner = "draw"
        self.scores["draws"] += 1
        return (f"All pairs found — it's a draw {self.you_pairs}-{self.deep_pairs}! "
                f"Score: you {self.scores['you']}, me {self.scores['deep']}, draws {self.scores['draws']}. "
                f"Say 'play again' for a rematch.")

    def _user_flip(self, idx: int) -> str | None:
        if not (0 <= idx < 16):
            return None
        if self.over:
            return "The game is over. Say 'play again' for a rematch, or 'stop game' to quit."
        if self.turn != "you":
            return "Hold on — it's my turn."
        self._settle()
        card = self.cards[idx]
        if card["matched"] or idx in self.up:
            return f"Card {idx + 1} is already face up. Pick another card."
        self.up.append(idx)
        self.known[idx] = card["sym"]
        label = idx + 1
        if len(self.up) == 1:
            return f"You flipped card {label}: {card['sym']}. Pick a second card (click or say 'flip N')."
        a, b = self.up
        if self.cards[a]["sym"] == self.cards[b]["sym"]:
            self.cards[a]["matched"] = self.cards[b]["matched"] = True
            self.up = []
            self.you_pairs += 1
            msg = (f"Card {a + 1}: {card['sym']} and card {b + 1}: {card['sym']} — a match! "
                   f"Pairs: you {self.you_pairs}, me {self.deep_pairs}.")
            fin = self._finish()
            if fin:
                return msg + " " + fin
            return msg + " You go again — flip another card."
        # mismatch: show them briefly, then Deep's turn
        first_sym, second_sym = self.cards[a]["sym"], self.cards[b]["sym"]
        self.pending_hide = [a, b]
        self.up = []
        self.turn = "deep"
        msg = (f"Card {a + 1}: {first_sym} and card {b + 1}: {second_sym} — not a match. My turn.")
        return msg + " " + self._deep_turn()

    def _deep_turn(self) -> str:
        flips: list[str] = []
        while self.turn == "deep" and not self.over:
            self._settle()
            remaining = self._remaining()
            if not remaining:
                break
            # 1) known pair among unmatched cards (Deep remembers every card shown)
            known_pair = None
            seen: dict[str, int] = {}
            for i in remaining:
                if i in self.known:
                    sym = self.known[i]
                    if sym in seen:
                        known_pair = (seen[sym], i)
                        break
                    seen[sym] = i
            if known_pair:
                a, b = known_pair
            else:
                a = self.rng.choice([i for i in remaining if i not in self.known] or remaining)
                self.known[a] = self.cards[a]["sym"]
                remaining2 = [i for i in remaining if i != a]
                # if Deep now knows a matching card (she just saw a card whose twin she remembers)
                match_b = next((i for i in remaining2 if i in self.known and self.known[i] == self.known[a]), None)
                if match_b is not None:
                    b = match_b
                else:
                    b = self.rng.choice([i for i in remaining2 if i not in self.known] or remaining2)
            # reveal a (and remember it)
            self.known[a] = self.cards[a]["sym"]
            if b not in (a,):
                self.known[b] = self.cards[b]["sym"]
            flips.append(f"card {a + 1}: {self.cards[a]['sym']} and card {b + 1}: {self.cards[b]['sym']}")
            if self.cards[a]["sym"] == self.cards[b]["sym"]:
                self.cards[a]["matched"] = self.cards[b]["matched"] = True
                self.up = []
                self.deep_pairs += 1
                msg_end = self._finish()
                if msg_end:
                    self.turn = "you"
                    return "I flipped " + "; ".join(flips) + " — a match! " + msg_end
                flips[-1] += " — a match"
                continue  # Deep goes again
            # mismatch: both cards stay visible briefly
            self.up = []
            self.pending_hide = [a, b]
            self.turn = "you"
            return ("I flipped " + "; ".join(flips) + " — not a match. Pairs: you %d, me %d. Your turn — click a card "
                    "or say 'flip N'." % (self.you_pairs, self.deep_pairs))
        self.turn = "you"
        return "Your turn."

    def tick(self) -> bool:
        if self.pending_hide:
            self.pending_hide = []
            return True
        return False

    def handle(self, text: str) -> str | None:
        s = _norm(text)
        if not s:
            return None
        m = re.search(r"\b(?:flip|turn|pick|choose|open|card|number)?\s*(\d{1,2})\b", s)
        if m and not re.search(r"\b(?:column|col|row)\b", s):
            n = int(m.group(1))
            if 1 <= n <= 16:
                return self._user_flip(n - 1)
            return None
        return None

    def click(self, kind: str, value) -> str | None:
        if kind == "cell":
            try:
                idx = int(value)
            except (TypeError, ValueError):
                return None
            return self._user_flip(idx)
        return None

    def restart(self) -> str:
        self._new_round()
        return self.message

    def status_text(self) -> str:
        if self.over:
            return {"you": "You won Memory Match!", "deep": "I won Memory Match!", "draw": "Memory Match was a draw."}.get(
                self.winner, "Game over.") + f" Pairs: you {self.you_pairs}, me {self.deep_pairs}. Say 'play again'."
        return f"Memory Match. {self.message}"

    def status_line(self) -> str:
        if self.over:
            return {"you": "You won!", "deep": "Deep won!", "draw": "It's a draw!"}.get(self.winner, "Game over")
        return f"You {self.you_pairs}  ·  {self.deep_pairs} Deep  ·  your turn" if self.turn == "you" else \
            f"You {self.you_pairs}  ·  {self.deep_pairs} Deep"

    def hint(self) -> str:
        return "Click a card or say 'flip 5' (cards are numbered 1-16, left to right, top to bottom)."

    def state(self) -> dict:
        st = super().state()
        cells = []
        for i, c in enumerate(self.cards):
            vis = self._visible(i)
            cells.append({"sym": c["sym"] if vis else "", "up": vis, "matched": c["matched"], "color": c["color"]})
        st.update({"rows": 4, "cols": 4, "cells": cells, "win": None, "can_click": not self.over and self.turn == "you",
                   "you_pairs": self.you_pairs, "deep_pairs": self.deep_pairs, "turn": self.turn,
                   "over": self.over, "winner": self.winner})
        return st


# ================================================================== Registry + Hub
GAME_CLASSES = {"tic": TicTacToe, "connect4": ConnectFour, "rps": RockPaperScissors, "guess": GuessTheNumber,
                "hangman": Hangman, "memory": MemoryMatch}
GAME_NAMES = {"tic": "tic-tac-toe", "connect4": "connect four", "rps": "rock-paper-scissors", "guess": "guess the number",
              "hangman": "hangman", "memory": "memory match"}

_ALIASES = {}


def _add_aliases(canon: str, *names: str) -> None:
    for n in names:
        _ALIASES[re.sub(r"[^a-z0-9]+", "", n.lower())] = canon


_add_aliases("tic", "tic", "tictactoe", "tictacto", "tictactoegame", "ticktacktoe", "ticktack", "tictac", "xo", "xando",
             "xandoo", "xandos", "noughtsandcrosses", "noughts", "crosses", "zerokata", "zerokatta", "zerokatta",
             "zerokattagame", "xo game", "x o game", "xogame", "jhandi")
_add_aliases("connect4", "connect4", "connectfour", "connectfourgame", "4inrow", "fourinrow", "fourinarow",
             "fourofakind", "c4")
_add_aliases("rps", "rps", "rockpaperscissors", "rockpaperscissor", "rockpaperscissorsgame", "rockpaper",
             "rockpaperscissor", "stonepaperscissors", "kagazpatharkainchi", "patharkagazkainchi", "kagajpatharkainchi",
             "kainchipatharkagaz")
_add_aliases("guess", "guess", "guessnumber", "guessthenumber", "guessanumber", "numberguess", "numberguessing",
             "numberguessinggame", "guessnumbergame", "guessmynumber")
_add_aliases("hangman", "hangman", "hangtheman", "hangmangame", "hangmanwordgame")
_add_aliases("memory", "memory", "memorymatch", "memorygame", "matchthepairs", "matchingpairs", "pairs", "pairgame",
             "matchpairs", "memorymatching")


def resolve_game(name: str) -> str | None:
    key = re.sub(r"[^a-z0-9]+", "", (name or "").lower())
    if not key:
        return None
    if key in GAME_CLASSES:
        return key
    if key in _ALIASES:
        return _ALIASES[key]
    # tolerate extra words like "a game of tic tac toe with me"
    for alias in sorted(_ALIASES, key=len, reverse=True):
        if len(alias) >= 4 and alias in key:
            return _ALIASES[alias]
    return None


def games_text() -> str:
    return ", ".join(GAME_NAMES[k] for k in GAME_CLASSES)


class GameHub:
    def __init__(self):
        self._lock = threading.RLock()
        self._game: GameBase | None = None
        self._listener = None

    # -- wiring -------------------------------------------------------
    def configure(self, listener=None) -> None:
        self._listener = listener

    def _emit(self, state) -> None:
        listener = self._listener
        if listener is None:
            return
        try:
            listener(state)
        except Exception as e:
            print(f"[game] listener failed: {type(e).__name__}: {str(e)[:120]}")

    # -- state --------------------------------------------------------
    @property
    def active(self) -> str | None:
        return self._game.id if self._game is not None else None

    def is_active(self) -> bool:
        return self._game is not None

    def active_title(self) -> str:
        return self._game.title if self._game is not None else ""

    def state(self) -> dict | None:
        with self._lock:
            return self._game.state() if self._game is not None else None

    def status_text(self) -> str:
        with self._lock:
            return self._game.status_text() if self._game is not None else "No game is running."

    def hint(self) -> str:
        with self._lock:
            return self._game.hint() if self._game is not None else ""

    # -- actions ------------------------------------------------------
    def start(self, game: str, options: str = "", rng: random.Random | None = None) -> str:
        gid = resolve_game(game)
        if gid is None:
            return (f"I don't know a game called '{str(game)[:40]}'. I can play: {games_text()}. "
                    f"Say 'play tic tac toe' to start.")
        cls = GAME_CLASSES[gid]
        with self._lock:
            self._game = cls(options or "", rng=rng)
            self._game.message = self._game.start_text()
            text = self._game.message
            st = self._game.state()
        self._emit(st)
        return text

    def input(self, text: str) -> str | None:
        """Feed a spoken/typed line to the active game. Returns the result, or None if it isn't a game move."""
        with self._lock:
            g = self._game
            if g is None:
                return None
            raw = (text or "").strip()
            if not raw:
                return None
            s = _norm(raw)
            if _STOP_RE.fullmatch(s) or (_STOP_RE.search(s) and len(raw.split()) <= 5):
                self._game = None
                self._emit(None)
                return "Stopped the game."
            if _AGAIN_RE.fullmatch(s):
                res = g.restart()
                g.message = res
                st = g.state()
            elif _STATUS_RE.search(s):
                res = g.status_text()
                st = None
            else:
                res = g.handle(raw)
                if res is None:
                    return None
                g.message = res
                st = g.state()
        if st is not None:
            self._emit(st)
        return res

    def click(self, kind: str, value) -> str | None:
        with self._lock:
            g = self._game
            if g is None:
                return None
            res = g.click(kind, value)
            if res is None:
                return None
            g.message = res
            st = g.state()
        self._emit(st)
        return res

    def tick(self) -> None:
        with self._lock:
            g = self._game
            if g is None:
                return
            changed = g.tick()
            st = g.state() if changed else None
        if st is not None:
            self._emit(st)

    def stop(self) -> str:
        with self._lock:
            had = self._game is not None
            self._game = None
        if had:
            self._emit(None)
            return "Stopped the game."
        return "No game is running."

    def reset(self) -> None:
        """Tests/shutdown: stop silently and forget the window listener."""
        with self._lock:
            self._game = None
            self._listener = None


HUB = GameHub()
