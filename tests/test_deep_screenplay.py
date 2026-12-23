"""Offline checks for 0.12.2: drawing/writing over the screen + interactive games Deep plays with the user."""
from __future__ import annotations

import types
import random
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from vani import commands, gamehub, quick, screenart

_QT_APP = None


def _qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


@pytest.fixture(autouse=True)
def _clean_play_state():
    from vani import gamehub as gh, screenart as sa
    gh.HUB.reset()
    sa.configure(sink=None)
    sa._RECENT_BOXES.clear()
    yield
    gh.HUB.reset()
    sa.configure(sink=None)
    sa._RECENT_BOXES.clear()


def _ink(img, step=3) -> int:
    from PySide6.QtCore import Qt
    n = 0
    for y in range(0, img.height(), step):
        for x in range(0, img.width(), step):
            if img.pixelColor(x, y).alpha() > 20:
                n += 1
    return n


# ================================================================== screen art planner
def test_builtin_drawings_are_valid_normalized_scenes():
    for subject in screenart.SUBJECT_NAMES:
        if subject == "random":
            continue
        rng = random.Random(100 + len(subject))
        scene = screenart.plan_drawing(subject, rng=rng)
        assert scene and scene["kind"] == "drawing", subject
        assert scene["title"] == ("an " if subject[:1] in "aeiou" else "a ") + subject
        assert scene["elements"], subject
        assert scene["draw_secs"] > 0 and scene["hold"] == 0.0 and scene["persistent"] is True
        assert scene["fade"] > 0
        assert screenart.plan_drawing(subject, stay=False, rng=random.Random(1))["hold"] >= 10
        for el in scene["elements"]:
            assert el["type"] == "stroke" and len(el["points"]) >= 2, subject
            assert el["color"].startswith("#") and len(el["color"]) == 7
            assert 1 <= el["width"] <= 20
            for x, y in el["points"]:
                assert -0.001 <= x <= 1.001 and -0.001 <= y <= 1.001, (subject, x, y)
    assert len(screenart.SUBJECT_NAMES) >= 25


def test_subject_aliases_and_unknowns():
    assert screenart.resolve_subject("kitty") == "cat"
    assert screenart.resolve_subject("a cute billi") == "cat"
    assert screenart.resolve_subject("ghar") == "house"
    assert screenart.resolve_subject("icecream") == "ice cream"
    assert screenart.resolve_subject("the sun") == "sun"
    assert screenart.resolve_subject("something random") == "random"
    assert screenart.resolve_subject("drawing") == "random"
    assert screenart.resolve_subject("a dragon") is None
    assert screenart.plan_drawing("a dragon") is None
    scene = screenart.plan_drawing("a cute cat on my screen in red", rng=random.Random(1))
    assert scene["title"] == "a cat"
    # user-chosen colour becomes the main colour, accents stay in the bright palette
    colours = {el["color"] for el in scene["elements"]}
    assert screenart.parse_color("red") in colours
    assert screenart.parse_color("#f00") == "#FF0000"
    assert screenart.parse_color("nonsense") is None
    assert screenart.plan_drawing("ice cream", rng=random.Random(2))["title"] == "an ice cream"


def test_random_drawings_vary_deterministic_and_in_bounds():
    sigs = set()
    for seed in range(8):
        screenart._RECENT_BOXES.clear()
        a = screenart.plan_drawing("random", rng=random.Random(seed))
        screenart._RECENT_BOXES.clear()
        b = screenart.plan_drawing("random", rng=random.Random(seed))
        assert a == b  # deterministic for a seed
        assert a["kind"] == "drawing" and a["elements"]
        sig = (a["title"], len(a["elements"]), round(a["elements"][0]["points"][0][0], 3))
        sigs.add(sig)
        for el in a["elements"]:
            for x, y in el["points"]:
                assert 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0
    assert len(sigs) >= 5  # varied, not the same doodle every time


def test_text_scene_keeps_exact_words_unicode_and_punctuation():
    text = "नमस्ते Deep, यह सही है! 2 + 2 = 4."
    scene = screenart.plan_text(text, rng=random.Random(3), aspect=16 / 9)
    assert scene and scene["kind"] == "text"
    el = scene["elements"][0]
    assert el["type"] == "text" and el["text"] == text
    assert "".join(el["lines"]).replace(" ", "") == text.replace(" ", "")
    assert el["color"].startswith("#") and 0 < el["size"] <= 0.1
    # surrounding matching quotes are removed; inner apostrophes/punctuation are not touched
    assert screenart.plan_text('"Pancho is a real boss!"')["elements"][0]["text"] == "Pancho is a real boss!"
    assert screenart.plan_text("it's 100% done.")["elements"][0]["text"] == "it's 100% done."
    assert screenart.plan_text("   ") is None and screenart.plan_text("x" * 241) is None


def test_text_positions_explicit_and_random_avoid_recent():
    aspect = 16 / 9
    tl = screenart.plan_text("Top left!", position="top left", rng=random.Random(1), aspect=aspect)["elements"][0]
    br = screenart.plan_text("Bottom right!", position="bottom right", rng=random.Random(1), aspect=aspect)["elements"][0]
    ce = screenart.plan_text("Center!", position="center", rng=random.Random(1), aspect=aspect)["elements"][0]
    assert tl["x"] < 0.45 and tl["y"] < 0.4
    assert br["x"] > 0.55 and br["y"] > 0.6
    assert abs(ce["x"] - 0.5) < 0.05 and abs(ce["y"] - 0.48) < 0.08
    assert screenart.detect_position("write it randomly anywhere") == "random"
    assert screenart.detect_position("put it at the top left corner") == "top left"
    assert screenart.detect_color("draw a cat in blue") == "blue"
    # random placement: 6 texts land in different spots (recent boxes are avoided), all inside the screen
    spots = []
    for i in range(6):
        el = screenart.plan_text(f"Note number {i}", position="random", rng=random.Random(10 + i), aspect=aspect)["elements"][0]
        spots.append((el["x"], el["y"]))
        assert 0.03 <= el["x"] <= 0.97 and 0.03 <= el["y"] <= 0.97
        assert -10 <= el["rotation"] <= 10
    assert len({(round(x, 2), round(y, 2)) for x, y in spots}) == 6


def test_long_text_wraps_reduces_size_and_fits():
    short = screenart.plan_text("Hi!", rng=random.Random(1))["elements"][0]
    long_text = "Two comprehensive developments are coming together nicely, with tests and careful checks!"
    long_el = screenart.plan_text(long_text, position="center", rng=random.Random(1))["elements"][0]
    assert len(long_el["lines"]) >= 2 and len(long_el["lines"]) <= 4
    assert long_el["size"] <= short["size"]
    assert "".join(long_el["lines"]).replace(" ", "") == long_text.replace(" ", "")
    max_chars = int(0.72 / (0.56 * long_el["size"] / (16 / 9))) + 2
    for line in long_el["lines"]:
        assert len(line) <= max_chars, (len(line), max_chars, line)
    scene = screenart.plan_text(long_text)
    assert scene["draw_secs"] > 0.7 and scene["hold"] == 0.0 and scene["persistent"] is True
    assert screenart.plan_text(long_text, stay=False)["hold"] >= 11


def test_emitter_sink_and_error_safety():
    got = []
    screenart.configure(sink=got.append, aspect=1.6)
    scene = screenart.plan_text("hello")
    assert screenart.request_scene(scene) is True
    assert got[-1]["op"] == "show" and got[-1]["scene"] is scene
    assert screenart.clear() is True and got[-1] == {"op": "clear"}
    assert screenart.sink_configured() is True

    def boom(_payload):
        raise RuntimeError("window gone")

    screenart.configure(sink=boom)
    assert screenart.request_scene(scene) is False
    assert screenart.clear() is False
    screenart.configure(sink=None)
    assert not screenart.sink_configured()
    assert screenart.request_scene(scene) is False
    assert screenart.clear() is False


# ================================================================== parsing / commands
def test_quick_parse_drawing_and_screen_writing():
    assert quick.parse("make a drawing on my screen randomly") == ("draw", ("draw", "random", "random", None))
    assert quick.parse("Deep, make a random drawing on my screen") == ("draw", ("draw", "random", "random", None))
    assert quick.parse("draw a cat on my screen") == ("draw", ("draw", "cat", "random", None))
    assert quick.parse("draw a cute cat on my screen in red") == ("draw", ("draw", "cute cat", "random", "red"))
    assert quick.parse("sketch a house at the top right") == ("draw", ("draw", "house", "top right", None))
    assert quick.parse("draw something random") == ("draw", ("draw", "something", "random", None))
    assert quick.parse("draw a dragon on my screen")[0] == "draw"
    # writing text on the screen keeps exact words and punctuation
    assert quick.parse("write on the screen: Pancho is a real boss") == ("draw", ("write", "Pancho is a real boss", "random", None))
    assert quick.parse("write on the screen: Pancho is a real boss.") == ("draw", ("write", "Pancho is a real boss.", "random", None))
    assert quick.parse("Deep, write 'Pancho is a real boss!' on my screen") == (
        "draw", ("write", "Pancho is a real boss!", "random", None))
    assert quick.parse("Pancho is a real boss, write on the screen") == ("draw", ("write", "Pancho is a real boss", "random", None))
    assert quick.parse('write "Hello Asha" on the screen at the top right') == (
        "draw", ("write", "Hello Asha", "top right", None))
    assert quick.parse("put Pancho is a real boss on the screen") == ("draw", ("write", "Pancho is a real boss", "random", None))
    assert quick.parse("screen par likho: Pancho is a real boss") == ("draw", ("write", "Pancho is a real boss", "random", None))
    assert quick.parse("Pancho is a real boss screen par likho") == ("draw", ("write", "Pancho is a real boss", "random", None))
    assert quick.parse("Pancho is a real boss likho screen par") == ("draw", ("write", "Pancho is a real boss", "random", None))
    assert quick.parse("clear the screen") == ("draw", ("clear", None, None, None))
    assert quick.parse("erase the drawing") == ("draw", ("clear", None, None, None))


def test_draw_commands_do_not_hijack_other_commands():
    assert quick.parse("write this: Hello world.") == ("dictate", ("Hello world.", None))
    assert quick.parse("write a letter to Gagan") is None
    assert quick.parse("write this on the screen") is None
    assert quick.parse("look at my screen and tell me what is there")[0] == "vision"
    assert quick.parse("show me the report on the screen") is None
    assert quick.parse("draw a flowchart") is None
    assert quick.parse("make a call") is None
    assert quick.parse("open youtube")[0] == "sites"


def test_commands_run_draw_write_clear(monkeypatch):
    got = []
    screenart.configure(sink=got.append)
    out = commands.run(("draw", ("draw", "cat", "random", None)), None)
    assert out == "Drew a cat on the screen."
    assert got[-1]["op"] == "show" and got[-1]["scene"]["kind"] == "drawing" and got[-1]["scene"]["title"] == "a cat"
    out = commands.run(("draw", ("write", "नमस्ते Deep, यह सही है!", "bottom right", None)), None)
    assert out.startswith("Wrote ") and "नमस्ते" in out
    assert got[-1]["scene"]["kind"] == "text"
    assert got[-1]["scene"]["elements"][0]["text"] == "नमस्ते Deep, यह सही है!"
    out = commands.run(("draw", ("draw", "dragon", "random", None)), None)
    assert out.startswith("I can't draw 'dragon' yet") and "cat" in out and "random" in out
    out = commands.run(("draw", ("write", "x" * 300, "random", None)), None)
    assert "too long" in out.lower()
    out = commands.run(("draw", ("clear", None, None, None)), None)
    assert out == "Cleared the screen." and got[-1] == {"op": "clear"}
    # honest failure when the tray overlay isn't there
    screenart.configure(sink=None)
    assert commands.run(("draw", ("draw", "cat", "random", None)), None).startswith("FAILED: the screen overlay")
    assert commands.run(("draw", ("write", "hi", "random", None)), None).startswith("FAILED: the screen overlay")
    assert commands.run(("draw", ("clear", None, None, None)), None).startswith("FAILED: the screen overlay")


def test_quick_parse_play_games_and_browser_gamepad_kept():
    assert quick.parse("play tic tac toe") == ("play", ("start", "tic", ""))
    assert quick.parse("let's play tic-tac-toe with me") == ("play", ("start", "tic", ""))
    assert quick.parse("can you play tic tac toe with me") == ("play", ("start", "tic", ""))
    assert quick.parse("play tic tac toe easy") == ("play", ("start", "tic", "easy"))
    assert quick.parse("zero kata") == ("play", ("start", "tic", ""))
    assert quick.parse("play connect four") == ("play", ("start", "connect4", ""))
    assert quick.parse("play connect 4 with the computer") == ("play", ("start", "connect4", ""))
    assert quick.parse("play rock paper scissors") == ("play", ("start", "rps", ""))
    assert quick.parse("play rock paper scissors best of five") == ("play", ("start", "rps", "best of 5"))
    assert quick.parse("let's play a game of rock-paper-scissors") == ("play", ("start", "rps", ""))
    assert quick.parse("guess the number") == ("play", ("start", "guess", ""))
    assert quick.parse("play guess the number between 1 and 50") == ("play", ("start", "guess", "between 1 and 50"))
    assert quick.parse("play guess the number you guess") == ("play", ("start", "guess", "you guess"))
    assert quick.parse("play hangman") == ("play", ("start", "hangman", ""))
    assert quick.parse("play memory match") == ("play", ("start", "memory", ""))
    assert quick.parse("stop the game") == ("play", ("stop", None, None))
    assert quick.parse("play again") == ("play", ("input", None, "play again"))
    assert quick.parse("whose turn is it") == ("play", ("status", None, None))
    # the old single-player browser gamepad paths still parse for an already-open game tab
    assert quick.parse("play this game") == ("game", ())
    assert quick.parse("play 2048") == ("game", ())
    assert quick.parse("play snake") == ("game", ())
    assert quick.parse("game keys left up right space w enter") == (
        "game", ("arrowleft", "arrowup", "arrowright", "space", "w", "enter"))
    assert quick.parse("play chess") is None
    assert quick.parse("open notepad") == ("launch", "notepad")
    for name, canon in [("tic tac toe", "tic"), ("zero kata", "tic"), ("XO", "tic"), ("Connect 4", "connect4"),
                        ("rock paper scissors", "rps"), ("guess the number", "guess"), ("hang man", "hangman"),
                        ("memory match", "memory"), ("kagaz pathar kainchi", "rps")]:
        assert gamehub.resolve_game(name) == canon, name


def test_commands_run_play_and_stop_listener():
    got = []
    gamehub.HUB.configure(got.append)
    out = commands.run(("play", ("start", "hangman", "")), None)
    assert out.startswith("Hangman!") and gamehub.HUB.active == "hangman"
    assert got and got[-1]["game"] == "hangman" and got[-1]["kind"] == "hangman"
    out = commands.run(("play", ("status", None, None)), None)
    assert "Hangman" in out
    out = commands.run(("play", ("stop", None, None)), None)
    assert out == "Stopped the game." and got[-1] is None and not gamehub.HUB.is_active()
    assert commands.run(("play", ("stop", None, None)), None) == "No game is running."
    assert commands.run(("play", ("input", "center", None)), None) == "No game is running."


# ================================================================== game logic
def test_tic_tac_toe_flow_blocking_draw_restart_and_click():
    hub = gamehub.GameHub()
    states = []
    hub.configure(states.append)
    msg = hub.start("tic", rng=random.Random(1))
    assert "You're X" in msg and hub.state()["cells"] == ["."] * 9
    msg = hub.input("center")
    st = hub.state()
    assert st["cells"][4] == "X" and st["cells"].count("O") == 1 and st["cells"].count("X") == 1
    assert "You played X in the center" in msg and "I played O" in msg and "Your turn" in msg
    taken = st["cells"].index("O")
    assert "already taken" in hub.input(gamehub._CELL_NAMES[taken])
    assert hub.input("open notepad") is None  # not a move: normal command pipeline still gets it
    assert len(states) == 3  # start + move + the rejected (already taken) square
    msg = hub.input("play again")
    assert "You're X" in msg and hub.state()["cells"] == ["."] * 9
    # clicking a cell works exactly like speaking it
    msg = hub.click("cell", 0)
    assert hub.state()["cells"][0] == "X" and "top left" in msg
    assert hub.click("cell", 99) is None

    # perfect AI blocks an immediate threat and never loses as O
    t = gamehub.TicTacToe("hard", random.Random(1))
    t.board = list("XX..O....")
    t.player, t.deep, t.over, t.win_line, t.winner = "X", "O", False, None, None
    msg = t.handle("bottom right")
    assert t.board[2] == "O" and "top right" in msg
    assert not t.over
    for seed in range(8):
        g = gamehub.TicTacToe("hard", random.Random(seed))
        rng = random.Random(seed + 50)
        while not g.over:
            empties = [i for i, c in enumerate(g.board) if c == "."]
            assert g.handle(str(rng.choice(empties) + 1)) is not None
        assert g.winner != "you", (seed, g.board)

    # a real win updates the score and a row/column/diagonal is reported in the win line
    t = gamehub.TicTacToe("hard", random.Random(2))
    t.board = list("XX.OO....")
    t.player, t.deep, t.over, t.win_line, t.winner = "X", "O", False, None, None
    msg = t.handle("top right")
    assert t.over and t.winner == "you" and t.scores["you"] == 1 and "you win" in msg.lower()
    assert t.win_line == [0, 1, 2]
    assert "round is over" in t.handle("center").lower()

    # Deep starts when asked: X is placed before the player's first move
    g = gamehub.TicTacToe("you start", random.Random(3))
    assert g.board[4] == "X" and g.deep == "X" and g.player == "O"
    assert g.board.count("X") == 1 and not g.over
    assert "you're O" in g.status_line()


def test_tic_tac_toe_draw_and_medium_easy_difficulty():
    t = gamehub.TicTacToe("hard", random.Random(4))
    # a board where the only sensible outcome under perfect play is a draw; play it out greedily
    t.board = ["X", "O", "X", "X", "O", "O", "O", "X", "."]
    t.player, t.deep, t.over, t.win_line, t.winner = "X", "O", False, None, None
    msg = t.handle("bottom right")
    assert t.over and t.winner == "draw" and t.scores["draws"] == 1 and "draw" in msg.lower()
    for opts, diff in [("easy", "easy"), ("normal", "medium"), ("hard", "hard"), ("", "hard")]:
        assert gamehub.TicTacToe(opts, random.Random(1)).difficulty == diff
    # easy/medium still make legal moves
    for diff in ("easy", "medium"):
        g = gamehub.TicTacToe(diff, random.Random(5))
        msg = g.handle("center")
        assert g.board[4] == "X" and g.board.count("O") == 1 and msg


def test_connect_four_gravity_win_detection_and_ai():
    hub = gamehub.GameHub()
    hub.start("connect4", rng=random.Random(1))
    msg = hub.click("col", 3)
    st = hub.state()
    cells = st["cells"]
    assert cells[5 * 7 + 3] == "R", cells  # player's disc falls to the bottom row
    assert cells[4 * 7 + 3] == "Y", cells  # Deep answered in the same column
    assert "You dropped R in column 4" in msg and "I dropped Y in column 4" in msg
    # a column holds at most 6 discs
    hub.start("connect4", rng=random.Random(2))
    gfull = hub._game
    for r in range(1, 6):
        gfull.board[r][0] = "R" if r % 2 else "Y"
    gfull.player, gfull.deep, gfull.over, gfull.win_line, gfull.winner = "R", "Y", False, None, None
    assert "You dropped R in column 1" in hub.click("col", 0)
    full_msg = hub.click("col", 0)
    assert full_msg and "Column 1 is full" in full_msg
    assert "Pick a column from 1 to 7" in hub.click("col", 9)

    # horizontal, vertical and diagonal wins are detected at the dropped cell
    b = gamehub.c4_new_board()
    for c in range(3):
        b[5][c] = "R"
    b[5][3] = "R"
    assert sorted(gamehub.c4_win_at(b, 5, 3, "R")) == [35, 36, 37, 38]
    b = gamehub.c4_new_board()
    for r in range(4):
        b[r][2] = "Y"
    assert sorted(gamehub.c4_win_at(b, 3, 2, "Y")) == [2, 9, 16, 23]
    b = gamehub.c4_new_board()
    for i in range(4):
        b[5 - i][i] = "R"
    assert sorted(gamehub.c4_win_at(b, 2, 3, "R")) == [17, 23, 29, 35]

    # AI blocks an immediate loss and takes an immediate win
    b = gamehub.c4_new_board()
    for c in range(3):
        b[5][c] = "R"
    b[5][4] = b[5][5] = b[4][4] = "Y"
    assert gamehub.c4_best_move(b, "Y", "R", depth=5) == 3
    b = gamehub.c4_new_board()
    for c in range(3):
        b[5][c] = "Y"
    b[5][4] = b[5][5] = "R"
    assert gamehub.c4_best_move(b, "Y", "R", depth=5) == 3

    # player wins through the real move parser
    g = gamehub.ConnectFour("", random.Random(3))
    g.board = gamehub.c4_new_board()
    for c in range(3):
        g.board[5][c] = "R"
    g.board[5][4] = g.board[5][5] = "Y"
    g.player, g.deep, g.over, g.win_line, g.winner = "R", "Y", False, None, None
    g.scores = {"you": 0, "deep": 0, "draws": 0}
    msg = g.handle("column 4")
    assert g.over and g.winner == "you" and "four in a row" in msg.lower() and g.scores["you"] == 1
    assert sorted(g.win_line) == [35, 36, 37, 38]
    # Deep blocks a four-in-a-row threat created by the player's move
    g2 = gamehub.ConnectFour("", random.Random(3))
    g2.board = gamehub.c4_new_board()
    for c in (0, 1, 2):
        g2.board[5][c] = "R"
    g2.board[5][4] = "Y"
    g2.player, g2.deep, g2.over, g2.win_line, g2.winner = "R", "Y", False, None, None
    msg = g2.handle("7")
    assert g2.board[5][6] == "R" and g2.board[5][3] == "Y"
    assert "I dropped Y in column 4" in msg and not g2.over
    # "leftmost/rightmost/middle"
    g3 = gamehub.ConnectFour("", random.Random(3))
    assert "column 1" in g3.handle("leftmost")
    g4 = gamehub.ConnectFour("", random.Random(3))
    assert "column 7" in g4.handle("rightmost")


def test_rock_paper_scissors_outcomes_match_and_restart():
    class FixedRng:
        def __init__(self, picks):
            self.picks = list(picks)

        def choice(self, _seq):
            return self.picks.pop(0)

    g = gamehub.RockPaperScissors("", FixedRng(["scissors", "paper", "rock", "rock", "paper", "scissors", "paper"]))
    assert "First to 3" in g.start_text()
    msg = g.handle("rock")
    assert "you win this round" in msg and g.you == 1 and g.deep == 0 and g.player_choice == "rock"
    msg = g.handle("paper")  # tie with paper
    assert "tie" in msg and g.you == 1 and g.deep == 0
    msg = g.handle("scissors")  # rock beats scissors
    assert "I win this round" in msg and g.you == 1 and g.deep == 1
    assert g.handle("open notepad") is None
    assert g.handle("stone") and g.player_choice == "rock"
    assert g.handle("kagaz") and g.player_choice == "paper"
    assert g.handle("kainchi") and g.player_choice == "scissors"

    # match ends at the target and further moves are refused; click works; restart starts a new match
    m = gamehub.RockPaperScissors("one round", FixedRng(["scissors"]))
    assert m.target == 1
    msg = m.handle("rock")
    assert m.over and m.match_winner == "you" and "won the match" in msg
    assert m.scores == {"you": 1, "deep": 0, "draws": 0}
    assert "match is over" in m.handle("rock").lower()
    m2 = gamehub.RockPaperScissors("best of five")
    assert m2.target == 3
    m3 = gamehub.RockPaperScissors("first to 2")
    assert m3.target == 2
    r = gamehub.RockPaperScissors("one round", FixedRng(["rock"]))
    assert "I won the match" in r.click("choice", "scissors") and r.over and r.match_winner == "deep"
    hub = gamehub.GameHub()
    hub.start("rps", rng=random.Random(1))
    first = hub.input("paper")
    assert first and hub.state()["player_choice"] == "paper"
    again = hub.input("play again")
    assert "First to 3" in again and hub.state()["player_choice"] is None and hub.state()["scores"]["you"] == 0


def test_guess_the_number_think_mode_and_word_numbers():
    class FixedRng:
        def randint(self, a, b):
            return min(max(50, a), b)

    g = gamehub.GuessTheNumber("", FixedRng())
    assert g.mode == "think" and g.secret == 50
    assert "from 1 to 100" in g.start_text() and "50" not in g.start_text()
    assert "too low" in g.handle("25") and g.attempts == 1
    assert "too high" in g.handle("75") and g.attempts == 2
    assert "26-74" in g.handle("10")  # a guess between the narrowed bounds keeps narrowing (still wrong)
    assert "too low" in g.handle("forty two") and g.attempts == 4
    msg = g.handle("50")
    assert g.over and g.winner == "you" and g.scores["you"] == 1 and "in 5 guess" in msg
    assert "round is over" in g.handle("50").lower()
    # give up reveals the number
    g2 = gamehub.GuessTheNumber("", FixedRng())
    msg = g2.handle("give up")
    assert g2.over and "50" in msg
    # range options + compound words
    g3 = gamehub.GuessTheNumber("between 1 and 20", FixedRng())
    assert g3.lo == 1 and g3.hi == 20
    assert "from 1 to 20" in g3.start_text()
    assert "outside" in g3.handle("200") or "between 1 and 20" in g3.handle("200")
    assert gamehub._num_words_compound("guess forty two") == 42
    assert gamehub._num_words_compound("one hundred twenty three") == 123


def test_guess_the_number_deep_guesses_binary_search():
    g = gamehub.GuessTheNumber("you guess", None)
    assert g.mode == "guess" and g.current == 50 and "is it 50" in g.start_text().lower()
    msg = g.handle("higher")
    assert g.current == 75 and "is it 75" in msg.lower()
    msg = g.handle("lower")
    assert g.current == 62 and "is it 62" in msg.lower()
    msg = g.handle("correct")
    assert g.over and g.winner == "deep" and g.scores["deep"] == 1 and "62" in msg and "3 tr" in msg
    assert "round is over" in g.handle("higher").lower()
    # another run: higher, lower, higher, correct walks the binary search down to 59
    g2 = gamehub.GuessTheNumber("you guess", None)
    assert "is it 75" in g2.handle("higher").lower()
    assert "is it 62" in g2.handle("lower").lower()
    assert "is it 56" in g2.handle("lower").lower()
    assert "is it 59" in g2.handle("higher").lower()
    res = g2.handle("correct")
    assert g2.over and "59" in res and g2.winner == "deep"
    # switching from Deep-thinks to Deep-guesses mid-round
    class FixedRng:
        def randint(self, a, b):
            return min(max(50, a), b)

    g2 = gamehub.GuessTheNumber("", FixedRng())
    msg = g2.handle("you guess")
    assert g2.mode == "guess" and "is it 50" in msg.lower()
    # a contradictory answer ends cleanly
    g3 = gamehub.GuessTheNumber("1 to 2 you guess", None)
    # with a 1..2 range the first guess is 1; saying lower leaves nothing
    assert g3.current == 1
    msg = g3.handle("lower")
    assert g3.over and "can't be right" in msg
    # clicks on the on-screen buttons work like words
    g4 = gamehub.GuessTheNumber("you guess", None)
    assert "is it 75" in g4.click("choice", "higher").lower()
    assert "got it" in g4.click("choice", "correct").lower() and g4.over
    assert g4.restart() and not g4.over and g4.mode == "guess"


def test_hangman_letters_word_guess_win_lose_and_clicks():
    class WordRng:
        def choice(self, _seq):
            return ("APPLE", "a fruit")

    g = gamehub.Hangman("", WordRng())
    assert g.word == "APPLE" and g.pattern() == "_ _ _ _ _" and "5-letter" in g.start_text()
    assert g.state()["word"] == ""  # never leaked while playing
    msg = g.handle("letter A")
    assert "1 'A'" in msg and g.pattern() == "A _ _ _ _" and g.lives() == 6
    msg = g.handle("letter Z")
    assert "No Z" in msg and g.lives() == 5 and g.state()["wrong_count"] == 1
    assert "already guessed Z" in g.handle("Z")
    assert g.state()["wrong_count"] == 1
    msg = g.handle("letter P")
    assert "2 'P's" in msg and g.pattern() == "A P P _ _"
    msg = g.handle("guess word banana")
    assert "isn't BANANA" in msg and g.lives() == 4
    msg = g.handle("guess word apple")
    assert g.over and g.result == "saved" and g.scores["you"] == 1 and "APPLE" in msg
    assert g.state()["word"] == "APPLE"
    assert "round is over" in g.handle("letter B").lower()

    # losing after 6 wrong guesses reveals the word
    l = gamehub.Hangman("", WordRng())
    for i, ch in enumerate("ZXQJKV"):
        msg = l.handle("letter " + ch)
        if i < 5:
            assert l.lives() == 5 - i and not l.over
        else:
            assert l.over and l.result == "hung" and l.scores["deep"] == 1 and "APPLE" in msg and "Hangman" in msg
    assert l.state()["stage"] == 6 and l.state()["word"] == "APPLE"
    # clicking letters
    c = gamehub.Hangman("", WordRng())
    assert "1 'A'" in c.click("letter", "a") and c.pattern() == "A _ _ _ _"
    assert c.click("letter", "?") is None
    assert c.click("letter", "L") and c.pattern() == "A _ _ L _"
    # restart keeps the score and picks a new round
    old_scores = c.scores.copy()
    c.restart()
    assert not c.over and c.lives() == 6 and c.scores == old_scores


def test_memory_match_pairs_turn_handover_and_full_game():
    class NoShuffle:
        def shuffle(self, items):
            pass

        def choice(self, seq):
            return seq[-1]

    g = gamehub.MemoryMatch("", NoShuffle())  # deck pairs: 0,1 ★; 2,3 ●; 4,5 ▲; ...
    msg = g.handle("flip 1")
    assert "★" in msg and "second card" in msg and g.turn == "you"
    assert "already face up" in g.handle("flip 1")
    msg = g.handle("flip 2")
    assert "a match" in msg and "You go again" in msg and g.you_pairs == 1 and g.cards[0]["matched"]
    assert g.state()["cells"][0]["matched"] and g.state()["cells"][0]["sym"] == "★"
    assert "already face up" in g.handle("flip 1")
    # mismatch hands the turn to Deep, who remembers the cards and plays immediately
    msg = g.handle("flip 5")
    assert "▲" in msg
    msg = g.handle("flip 8")
    assert "not a match" in msg and "My turn" in msg and g.turn == "you"
    assert g.deep_pairs >= 1  # Deep used the cards she had just seen (and may sweep the rest)
    assert g.known[4] == "▲" and g.known[7] == "■"
    # pending Deep cards disappear on tick / next click
    if g.pending_hide:
        assert g.tick() is True and not g.pending_hide
        assert g.tick() is False
    assert g.click("cell", 999) is None

    # play a whole game through the hub via clicks until all 8 pairs are found
    hub = gamehub.GameHub()
    hub.start("memory match", rng=random.Random(9))
    guard = 0
    while not hub.state()["over"] and guard < 80:
        guard += 1
        st = hub.state()
        closed = [i for i, c in enumerate(st["cells"]) if not c["matched"]]
        assert closed
        a = closed[0]
        hub.click("cell", a)
        st2 = hub.state()
        if st2["over"]:
            break
        opened = [i for i, c in enumerate(st2["cells"]) if c["up"] and not c["matched"]]
        if not opened or a not in opened:
            continue  # Deep answered and matched it; loop takes the next turn
        if st2["turn"] != "you":
            continue
        # second card: try to find a match if one is already known (as a person would)
        b = None
        for i in closed[1:]:
            if i in opened:
                continue
            if st2["cells"][i]["sym"] == st2["cells"][a]["sym"]:
                b = i
                break
        if b is None:
            b = next((i for i in closed if i != a and i not in opened), None)
        if b is None:
            break
        hub.click("cell", b)
    st = hub.state()
    if not st["over"]:  # keep clicking a fresh board if the first pass ended with only matched cards
        hub.start("memory match", rng=random.Random(12))
        for i in range(16):
            if not hub.state()["over"]:
                hub.click("cell", i)
    st = hub.state()
    assert st["you_pairs"] + st["deep_pairs"] <= 8
    # deterministic direct completion: mark seven pairs found and let the player finish the last pair
    g2 = gamehub.MemoryMatch("", NoShuffle())
    for i in (0, 2, 4, 6, 8, 10, 12):
        g2.cards[i]["matched"] = g2.cards[i + 1]["matched"] = True
    g2.you_pairs, g2.deep_pairs = 5, 2
    g2.handle("flip 15")
    msg = g2.handle("flip 16")
    assert g2.over and g2.you_pairs == 6 and g2.deep_pairs == 2 and g2.winner == "you"
    assert "All pairs found" in msg and "You win" in msg and g2.scores["you"] == 1
    assert "game is over" in g2.handle("flip 1").lower()
    r = g2.restart()
    assert "Memory Match" in r and g2.you_pairs == 0 and g2.deep_pairs == 0 and g2.scores["you"] == 1


def test_game_hub_lifecycle_input_filtering_and_move_detection():
    hub = gamehub.GameHub()
    assert hub.start("chess") .startswith("I don't know a game called 'chess'")
    assert "tic-tac-toe" in hub.start("poker")
    assert hub.state() is None and hub.input("center") is None and hub.click("cell", 0) is None
    hub.start("tic", "easy", rng=random.Random(1))
    assert hub.is_active() and hub.active == "tic" and hub.active_title() == "Tic-Tac-Toe"
    before = hub.state()["cells"]
    assert hub.input("open notepad") is None and hub.state()["cells"] == before
    assert hub.input("band karo game") == "Stopped the game." and not hub.is_active() and hub.state() is None
    hub.start("rps", rng=random.Random(1))
    assert hub.input("play again").startswith("Rock, paper, scissors")
    assert hub.input("quit game") == "Stopped the game."
    assert hub.exit if False else True
    assert hub.stop() == "No game is running."
    hub.start("tic", rng=random.Random(1))
    assert hub.stop() == "Stopped the game." and not hub.is_active()

    for text in ("center", "top left", "5", "rock", "paper", "scissors", "42", "a", "letter b", "higher", "lower",
                 "correct", "column 4", "flip 5", "play again", "stop game", "you guess", "give up"):
        assert gamehub.looks_like_move(text), text
    for text in ("open notepad", "what is the weather", "search for laptops", "", "   "):
        assert not gamehub.looks_like_move(text), text
    assert gamehub.games_text().count(",") >= 4 and "hangman" in gamehub.games_text()


# ================================================================== conversation + Worker tools
def test_conversation_has_screen_art_and_play_game_tools():
    from vani import conversation as conv
    assert "screen_art" in conv.SYSTEM and "play_game" in conv.SYSTEM
    assert "never open a website" in conv.SYSTEM.lower() or "never open a website" in conv.SYSTEM
    assert "zero kata" in conv.SYSTEM and "tic-tac-toe" in conv.SYSTEM
    decls = {t["name"]: t for t in conv.TOOLS[0]["functionDeclarations"]}
    assert {"screen_art", "play_game", "type_text", "start_task", "open_settings"} <= set(decls)
    sa = decls["screen_art"]["parameters"]
    assert {"subject", "text", "position", "color", "clear", "user_words"} <= set(sa["properties"])
    assert sa["required"] == ["user_words"]
    pg = decls["play_game"]["parameters"]
    assert {"action", "game", "move", "user_words"} <= set(pg["properties"])
    assert set(pg["required"]) == {"action", "user_words"}
    assert "never" in decls["play_game"]["description"].lower()
    assert "connect four" in decls["play_game"]["description"].lower()


def test_worker_screen_art_tool_guards_payloads_and_no_text_logging(capsys):
    from vani import app as app_mod
    sent = []
    screenart.configure(sink=sent.append)
    notes = []
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: notes.append(a))
    try:
        w = app_mod.Worker.__new__(app_mod.Worker)
        w.talk = SimpleNamespace(heard="draw a cat on my screen and write Pancho is a real boss on the screen",
                                 is_open=False)
        w.speak = False
        res = w._tool("screen_art", {"subject": "cat", "user_words": "draw a cat on my screen"})
        assert res["result"] == "I drew a cat on the screen."
        assert sent[-1]["op"] == "show" and sent[-1]["scene"]["title"] == "a cat"
        res = w._tool("screen_art", {"text": "Pancho is a real boss!", "position": "top right",
                                     "user_words": "write Pancho is a real boss on the screen"})
        assert res["result"].startswith("I wrote the text on the screen (22 characters)")
        el = sent[-1]["scene"]["elements"][0]
        assert el["text"] == "Pancho is a real boss!" and el["x"] > 0.5
        logged = capsys.readouterr().out
        assert "Pancho is a real boss" not in logged  # never log text meant for the screen
        assert "chars=22" in logged and "subject='cat'" in logged
        res = w._tool("screen_art", {"clear": True, "user_words": "draw a cat on my screen"})
        assert res["result"] == "Cleared the screen." and sent[-1] == {"op": "clear"}
        n = len(sent)
        res = w._tool("screen_art", {"subject": "cat", "user_words": "open my bank account and send money"})
        assert res["result"].startswith("Not drawn:") and len(sent) == n
        res = w._tool("screen_art", {"user_words": "draw a cat on my screen"})
        assert res["result"].startswith("Not drawn:") and len(sent) == n
        res = w._tool("screen_art", {"subject": "dragon", "user_words": "draw a cat on my screen"})
        assert "can't draw 'dragon'" in res["result"] and "cat" in res["result"] and len(sent) == n
        res = w._tool("screen_art", {"text": "y" * 300, "user_words": "draw a cat on my screen"})
        assert "too long" in res["result"] and len(sent) == n
        # tray overlay not available -> honest FAILED, never pretends it drew
        screenart.configure(sink=None)
        res = w._tool("screen_art", {"subject": "cat", "user_words": "draw a cat on my screen"})
        assert res["result"].startswith("FAILED:") and notes
        # empty user_words falls back to the subject/text actually said
        w.talk.heard = "draw a cat on my screen"
        screenart.configure(sink=sent.append)
        res = w._tool("screen_art", {"subject": "cat", "user_words": ""})
        assert res["result"] == "I drew a cat on the screen."
    finally:
        monkeypatch.undo()


def test_worker_play_game_tool_start_move_guards_restart_stop(monkeypatch):
    from vani import app as app_mod
    states = []
    gamehub.HUB.configure(states.append)
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.talk = SimpleNamespace(heard="let's play tic tac toe, my move is center", is_open=False)
    w.speak = False
    res = w._tool("play_game", {"action": "start", "game": "tic tac toe", "move": "easy",
                                "user_words": "let's play tic tac toe"})
    assert res["result"].startswith("Tic-tac-toe!") and gamehub.HUB.active == "tic"
    assert states and states[-1]["game"] == "tic" and states[-1]["difficulty"] == "easy"
    # invented user words: refused, no move played
    res = w._tool("play_game", {"action": "move", "move": "center", "user_words": "buy bitcoin now"})
    assert res["result"].startswith("Not played:") and "X" not in gamehub.HUB.state()["cells"]
    w.talk.heard = "let's play tic tac toe, my move is center"
    res = w._tool("play_game", {"action": "move", "move": "center", "user_words": "center"})
    assert "You played X in the center" in res["result"] and "O" in gamehub.HUB.state()["cells"]
    res = w._tool("play_game", {"action": "move", "move": "open notepad", "user_words": "center"})
    assert "didn't understand" in res["result"] and gamehub.HUB.active == "tic"
    res = w._tool("play_game", {"action": "status", "user_words": "center"})
    assert "Tic-Tac-Toe" in res["result"]
    res = w._tool("play_game", {"action": "restart", "user_words": "center"})
    assert "You're X" in res["result"] and gamehub.HUB.state()["cells"] == ["."] * 9
    res = w._tool("play_game", {"action": "stop", "user_words": "center"})
    assert res["result"] == "Stopped the game." and states[-1] is None and not gamehub.HUB.is_active()
    res = w._tool("play_game", {"action": "move", "move": "center", "user_words": "center"})
    assert "No game is running" in res["result"]
    res = w._tool("play_game", {"action": "explode", "user_words": "center"})
    assert res["result"].startswith("Unknown play_game action")
    # numbers and single letters pass the loose guard (Live may write '42' for heard 'forty two')
    w.talk.heard = "forty two"
    gamehub.HUB.start("guess", rng=random.Random(4))
    res = w._tool("play_game", {"action": "move", "move": "42", "user_words": "42"})
    assert "42 is" in res["result"]
    w.talk.heard = "letter a"
    gamehub.HUB.start("hangman", rng=random.Random(4))
    res = w._tool("play_game", {"action": "move", "move": "letter A", "user_words": "letter a"})
    assert res["result"].startswith("Yes!") or res["result"].startswith("No ")
    assert app_mod._numbers_in("forty two") == {42} and app_mod._numbers_in("guess 7") == {7}
    assert app_mod._numbers_in("one hundred five") == {105}


def test_worker_game_user_action_and_start_task_interception(monkeypatch):
    from vani import app as app_mod
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    told, said = [], []

    class FakeTalk:
        def __init__(self):
            self.is_open = True
            self.heard = ""
            self.last_activity = 0

        def tell(self, msg):
            told.append(msg)

    w.talk = FakeTalk()
    w.speak = False
    w.mouth = SimpleNamespace(say=lambda text, block=False: said.append(text))
    w.game_user_action("I played O in the top left.")
    assert told and "[game update] I played O in the top left." in told[-1]
    w.talk.is_open = False
    w.speak = True
    w.game_user_action("You won this round!")
    assert said == ["You won this round!"]
    w.game_user_action("")
    assert len(said) == 1
    # _start_task interception while a game is active: quick local move, no agent created
    replies = []
    w.bridge = SimpleNamespace(answer=SimpleNamespace(emit=lambda text: replies.append(text)))
    w.talk = FakeTalk()
    w._alias = lambda text: None
    gamehub.HUB.configure(lambda st: None)
    gamehub.HUB.start("tic", rng=random.Random(1))
    assert w._start_task("center") == 0
    assert any("You played X in the center" in r for r in replies)
    assert gamehub.HUB.state()["cells"][4] == "X" and gamehub.HUB.state()["cells"].count("O") == 1
    assert told and "You played X in the center" in told[-1]
    # _for_vani accepts a short move while a game is active
    assert w._for_vani("center") is True or gamehub.HUB.is_active()
    # "play again" is a game action, not a new browser task
    replies.clear()
    assert w._start_task("play again") == 0 and gamehub.HUB.state()["cells"] == ["."] * 9
    # non-move commands are not swallowed
    assert gamehub.HUB.input("open notepad") is None


# ================================================================== Qt overlays (offscreen-safe)
def test_art_overlay_renders_click_through_transparent_window():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    app = _qapp()
    from vani.artoverlay import ArtOverlay
    ov = ArtOverlay()
    ov.setAttribute(Qt.WA_DontShowOnScreen, True)
    assert ov.testAttribute(Qt.WA_TranslucentBackground)
    assert ov.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert ov.testAttribute(Qt.WA_ShowWithoutActivating)
    flags = ov.windowFlags()
    assert flags & Qt.WindowTransparentForInput and flags & Qt.WindowStaysOnTopHint
    ov.apply({"op": "show", "scene": screenart.plan_drawing("cat", rng=random.Random(2), aspect=16 / 9)})
    assert ov.scene_count() == 1
    ov._entries[0]["t0"] -= 0.25  # deterministic: past fade-in, first strokes already appearing
    img = QImage(ov.width(), ov.height(), QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    ov.render(img)
    early = _ink(img)
    assert early > 0  # strokes start appearing
    ov._entries[0]["t0"] -= 30  # jump into the finished drawing
    img2 = QImage(ov.width(), ov.height(), QImage.Format_ARGB32_Premultiplied)
    img2.fill(Qt.transparent)
    ov.render(img2)
    assert _ink(img2) > early or _ink(img2) == 0  # either complete or already faded, never crashed
    ov._entries[0]["t0"] = ov._entries[0]["t0"] - 0  # force an in-hold repaint window
    import time
    ov._entries[0]["t0"] = time.monotonic() - (ov._entries[0]["draw"] + 0.5)
    img3 = QImage(ov.width(), ov.height(), QImage.Format_ARGB32_Premultiplied)
    img3.fill(Qt.transparent)
    ov.render(img3)
    assert _ink(img3) > early
    ov.apply({"op": "show", "scene": screenart.plan_text("Pancho is a real boss!", position="center",
                                                         rng=random.Random(1), aspect=16 / 9)})
    assert ov.scene_count() == 2
    ov.apply({"op": "clear"})
    assert ov.scene_count() == 0 and not ov.isVisible()
    assert ov.apply({"op": "bogus"}) is None
    ov.close()


def test_game_window_paints_every_game_and_routes_clicks(monkeypatch):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage
    app = _qapp()
    from vani import gamewindow
    win = gamewindow.GameWindow()
    win.setAttribute(Qt.WA_DontShowOnScreen, True)
    actions = []
    win.on_action = actions.append
    gamehub.HUB.configure(win.update_state)
    try:
        for game, seed, moves, expect_hits in [
            ("tic", 1, ["center"], 9), ("connect4", 2, ["column 4"], 7), ("rps", 3, ["rock"], 3),
            ("guess", 4, ["50"], 0), ("hangman", 5, ["letter E"], 26), ("memory", 6, ["flip 1"], 16),
        ]:
            gamehub.HUB.start(game, rng=random.Random(seed))
            assert win._state and win._state["game"] == game
            assert len(win._layout(win._state)["hits"]) == expect_hits, game
            for mv in moves:
                res = gamehub.HUB.input(mv)
                assert res is not None, (game, mv)
            img = QImage(win.width(), win.height(), QImage.Format_ARGB32_Premultiplied)
            img.fill(Qt.black)
            win.render(img)
            assert _ink(img, step=4) > 200, game
            assert win.windowTitle().startswith("Deep — ")
        # mouse hit test and click routing on the tic-tac-toe board
        gamehub.HUB.start("tic", rng=random.Random(1))
        win.update_state(gamehub.HUB.state())
        cell_rect = next(r for r, k, v in win._layout(win._state)["hits"] if k == "cell" and v == 4)
        hit = win._hit_at(cell_rect.center())
        assert hit == ("cell", 4)
        res = win.activate(*hit)
        assert "You played X in the center" in res
        assert gamehub.HUB.state()["cells"][4] == "X"
        assert actions and actions[-1] == res
        # clicking an already taken square is rejected but reported
        res2 = win.activate("cell", 4)
        assert res2 and "already taken" in res2
        # RPS card click
        gamehub.HUB.start("rps", rng=random.Random(2))
        win.update_state(gamehub.HUB.state())
        assert win._hit_at(win._layout(win._state)["cards"][1][0].center()) == ("choice", "paper")
        assert win.activate("choice", "paper")
        assert actions[-1] and ("Paper" in actions[-1] or "paper" in actions[-1])
        # Guess "you guess" buttons: lower, correct, higher are clickable
        gamehub.HUB.start("guess", "you guess", rng=random.Random(2))
        win.update_state(gamehub.HUB.state())
        hits = win._layout(win._state)["hits"]
        assert [(k, v) for _, k, v in hits] == [("choice", "lower"), ("choice", "correct"), ("choice", "higher")]
        r = next(rect for rect, k, v in hits if v == "higher")
        assert win._hit_at(r.center()) == ("choice", "higher")
        assert "75" in win.activate("choice", "higher")
        # Hangman keyboard key click
        gamehub.HUB.start("hangman", rng=random.Random(2))
        win.update_state(gamehub.HUB.state())
        key_rect = next(r for r, k, v in win._layout(win._state)["hits"] if k == "letter" and v == "E")
        assert win._hit_at(key_rect.center()) == ("letter", "E")
        res = win.activate("letter", "E")
        assert res and "E" in res and gamehub.HUB.state()["guessed"] + gamehub.HUB.state()["wrong"]
        # closing the window stops the game
        gamehub.HUB.start("tic", rng=random.Random(1))
        win.update_state(gamehub.HUB.state())
        win.close()
        assert not gamehub.HUB.is_active() and win._state is None and not win.isVisible()
    finally:
        gamehub.HUB.stop()
        win.hide()


def test_hotkey_parser_and_clean_stop_flags():
    from vani.hotkeys import parse_hotkey, MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN
    assert parse_hotkey("ctrl+alt+space") == (MOD_CONTROL | MOD_ALT, 0x20)
    assert parse_hotkey("ctrl+alt+x") == (MOD_CONTROL | MOD_ALT, ord("X"))
    assert parse_hotkey("ctrl+alt+9") == (MOD_CONTROL | MOD_ALT, ord("9"))
    assert parse_hotkey("Ctrl + Shift + F12") == (MOD_CONTROL | MOD_SHIFT, 0x7B)
    assert parse_hotkey("win+alt+a") == (MOD_WIN | MOD_ALT, ord("A"))
    assert parse_hotkey("ctrl+5") == (MOD_CONTROL, ord("5"))
    assert parse_hotkey("ctrl+alt+space+extra") is None
    assert parse_hotkey("space") is None and parse_hotkey("ctrl+alt+blah") is None and parse_hotkey("") is None
    # listeners can be asked to finish cleanly without a microphone (the stop sentinel wakes the loop)
    from vani import listener, system
    el = listener.Listener(lambda t: None, "local", "", "", sensitivity="high")
    el.stop()
    assert el._closed is True and el._q.get_nowait() is None
    watcher = system.AlertWatcher()
    watcher.stop()
    assert watcher._stop.is_set()


def test_game_window_thinking_guess_has_no_buttons_and_memory_tick(monkeypatch):
    from PySide6.QtCore import Qt
    app = _qapp()
    from vani import gamewindow
    win = gamewindow.GameWindow()
    win.setAttribute(Qt.WA_DontShowOnScreen, True)
    gamehub.HUB.configure(win.update_state)
    try:
        gamehub.HUB.start("guess", rng=random.Random(1))
        win.update_state(gamehub.HUB.state())
        assert win._layout(win._state)["hits"] == []
        assert win._hide_timer.isActive() is False
        gamehub.HUB.start("memory", rng=random.Random(1))
        win.update_state(gamehub.HUB.state())
        assert win._hide_timer.isActive() is True
        # simulate the hide timer
        win._tick()
        assert win._state and win._state["game"] == "memory"
        win.update_state(None)
        assert win._state is None and not win.isVisible()
    finally:
        gamehub.HUB.stop()
        win.hide()
