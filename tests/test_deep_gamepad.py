"""Offline checks for Deep's game solvers (no Chrome needed)."""
from vani import gamepad


def test_tic_tac_toe_winner_and_perfect_moves():
    assert gamepad.winner("XXX.OO...") == "X"
    assert gamepad.winner("OOO.XX...") == "O"
    assert gamepad.winner("XOXXOOOXX") is None
    # X completes the top row instead of blocking or delaying
    assert gamepad.best("XX.OO...X", "X")[1] == 2
    # X has no win of its own, so it must block O's row (square 3, index 2)
    assert gamepad.best("OO..X...X", "X")[1] == 2
    # a full board is a draw and has no move
    assert gamepad.best("XOXXOOOXX", "O") == (0, None)
    # from an empty board X can at least draw
    assert gamepad.best(".........", "X")[0] >= 0
    assert gamepad.best(".........", "X")[1] in (0, 2, 4, 6, 8)


def test_snake_pathfinding():
    rows = ["....F", ".##..", "..H.."]
    assert gamepad.snake(rows) == "arrowright"
    assert gamepad.snake(["H...F"]) == "arrowright"
    assert gamepad.snake(["H.#.F", "....."]) == "arrowright"  # around the wall, first move is still right
    assert gamepad.snake(["H.F"]) == "arrowright"
    assert gamepad.snake(["H.#.F", "#####"]) is None  # food is walled off
    assert gamepad.snake(["H...."]) is None  # no food
    assert gamepad.snake([]) is None
    assert gamepad.snake(["H.", "."]) is None  # two rows need the same width; also no food


def test_2048_slide_rules():
    assert gamepad._slide([2, 2, 0, 0]) == ([4, 0, 0, 0], 4)
    assert gamepad._slide([2, 2, 2, 2]) == ([4, 4, 0, 0], 8)  # each tile merges at most once
    assert gamepad._slide([2, 0, 2, 2]) == ([4, 2, 0, 0], 4)
    assert gamepad._slide([4, 4, 4, 4]) == ([8, 8, 0, 0], 16)
    assert gamepad._slide([2, 4, 8, 16]) == ([2, 4, 8, 16], 0)
    assert gamepad._slide([0, 0, 0, 2]) == ([2, 0, 0, 0], 0)


def test_2048_directions_and_no_mutation():
    board = [[2, 2, 0, 0], [4, 0, 4, 0], [0, 0, 0, 0], [8, 8, 16, 16]]
    original = [row[:] for row in board]
    left, _ = gamepad.move2048(board, 2)
    assert left == [[4, 0, 0, 0], [8, 0, 0, 0], [0, 0, 0, 0], [16, 32, 0, 0]]
    assert board == original  # pure function
    right, _ = gamepad.move2048(board, 3)
    assert right == [[0, 0, 0, 4], [0, 0, 0, 8], [0, 0, 0, 0], [0, 0, 16, 32]]
    up, gained = gamepad.move2048([[2, 0, 0, 4], [2, 0, 0, 4], [0, 0, 0, 0], [4, 0, 0, 0]], 0)
    assert up == [[4, 0, 0, 8], [4, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
    assert gained == 12
    down, gained = gamepad.move2048([[2, 0, 0, 4], [2, 0, 0, 4], [0, 0, 0, 0], [4, 0, 0, 0]], 1)
    assert down == [[0, 0, 0, 0], [0, 0, 0, 0], [4, 0, 0, 0], [4, 0, 0, 8]]
    assert gained == 12
    same, gained = gamepad.move2048([[2, 4, 8, 16], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]], 2)
    assert same == [[2, 4, 8, 16], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]] and gained == 0


def test_2048_best_move_choices():
    board = [[2, 2, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
    moves = gamepad.move_scores(board)
    assert {d for _, d in moves} == {1, 2, 3}  # up changes nothing
    assert gamepad.best2048(board) in {2, 3}  # merge instead of just shifting down
    assert gamepad.best2048(board, exclude={2}) != 2
    # no legal moves
    dead = [[2, 4, 2, 4], [4, 2, 4, 2], [2, 4, 2, 4], [4, 2, 4, 2]]
    assert gamepad.best2048(dead) is None
    assert gamepad.move_scores(dead) == []
    # only 'down' changes anything in column 1 (every other direction is a no-op)
    one = [[8, 2, 0, 0], [4, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
    assert 1 in {d for _, d in gamepad.move_scores(one)}


def test_probe_knows_all_game_kinds():
    for marker in ("tic", "2048", "snake", "paddle", "manual"):
        assert marker in gamepad.PROBE
    assert "tile-position-" in gamepad.PROBE
    assert "data-cell" in gamepad.PROBE
