"""Short, interruptible turns on ordinary single-player game pages.

Supported by Deep without any model call: tic-tac-toe (perfect play), 2048 (expectimax-style scoring),
snake (BFS to the food), paddle/breakout (tracks the ball) and explicit key sequences for any other game.
"""
import math
import time
from collections import deque
from functools import lru_cache

from .quick import _tabs, _eval, _web

LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
DIRS2048 = ("arrowup", "arrowdown", "arrowleft", "arrowright")


def winner(s):
    return next((s[a] for a, b, c in LINES if s[a] in "XO" and s[a] == s[b] == s[c]), None)


@lru_cache(maxsize=6000)
def best(s, player):
    if winner(s):
        return -1, None
    if "." not in s:
        return 0, None
    score, move = -2, None
    for k in (4, 0, 2, 6, 8, 1, 3, 5, 7):
        if s[k] != ".":
            continue
        v = -best(s[:k] + player + s[k + 1:], "O" if player == "X" else "X")[0]
        if v > score:
            score, move = v, k
    return score, move


def snake(rows):
    if not rows or len(rows) > 80 or any(len(r) != len(rows[0]) or len(r) > 80 for r in rows):
        return None
    heads = [(x, y) for y, row in enumerate(rows) for x, c in enumerate(row) if c == "H"]
    if len(heads) != 1:
        return None
    queue = deque([(heads[0], None)])
    seen = set(heads)
    while queue:
        (x, y), first = queue.popleft()
        if rows[y][x] == "F":
            return first
        for dx, dy, key in [(1, 0, "arrowright"), (-1, 0, "arrowleft"), (0, 1, "arrowdown"), (0, -1, "arrowup")]:
            a, b = x + dx, y + dy
            if 0 <= a < len(rows[0]) and 0 <= b < len(rows) and (a, b) not in seen and rows[b][a] in ".F":
                seen.add((a, b))
                queue.append(((a, b), first or key))
    return None


# ---------------- 2048 ----------------
def _slide(row):
    """Slide a row left (values become 0 where empty); return (new_row, score_gained)."""
    vals = [v for v in row if v]
    out, gained, i = [], 0, 0
    while i < len(vals):
        if i + 1 < len(vals) and vals[i] == vals[i + 1]:
            out.append(vals[i] * 2)
            gained += vals[i] * 2
            i += 2
        else:
            out.append(vals[i])
            i += 1
    out += [0] * (4 - len(out))
    return out, gained


def move2048(board, d):
    """Apply direction d (0 up, 1 down, 2 left, 3 right) to a 4x4 board. Returns (new_board, gained)."""
    if d == 2:
        rows = [_slide(row) for row in board]
        return [r for r, _ in rows], sum(s for _, s in rows)
    if d == 3:
        rows = [_slide(list(reversed(row))) for row in board]
        return [list(reversed(r)) for r, _ in rows], sum(s for _, s in rows)
    nb = [[0] * 4 for _ in range(4)]
    gained = 0
    for c in range(4):
        col = [board[r][c] for r in range(4)]
        if d == 1:
            col = list(reversed(col))
        col, sc = _slide(col)
        gained += sc
        if d == 1:
            col = list(reversed(col))
        for r in range(4):
            nb[r][c] = col[r]
    return nb, gained


def _heur2048(b):
    """Reward empty cells, smooth neighbours, monotonic rows/columns and keeping the biggest tile in a corner."""
    logs = [[math.log2(v) if v else 0.0 for v in row] for row in b]
    empty = sum(1 for row in b for v in row if not v)
    smooth = 0.0
    for r in range(4):
        for c in range(4):
            if not b[r][c]:
                continue
            for dr, dc in ((0, 1), (1, 0)):
                nr, nc = r + dr, c + dc
                if nr < 4 and nc < 4 and b[nr][nc]:
                    smooth -= abs(logs[r][c] - logs[nr][nc])
    mono = 0.0
    for r in range(4):
        inc = dec = 0.0
        for c in range(3):
            a, bb = logs[r][c], logs[r][c + 1]
            if a > bb:
                dec += a - bb
            else:
                inc += bb - a
        mono -= min(inc, dec)
    for c in range(4):
        inc = dec = 0.0
        for r in range(3):
            a, bb = logs[r][c], logs[r + 1][c]
            if a > bb:
                dec += a - bb
            else:
                inc += bb - a
        mono -= min(inc, dec)
    maxl = max(max(row) for row in logs)
    corner = 1.0 if maxl and maxl in (logs[0][0], logs[0][3], logs[3][0], logs[3][3]) else 0.0
    high = sum(logs[r][c] * (r + c) for r in range(4) for c in range(4))  # prefer big tiles toward top-left
    return empty * 2.7 + smooth * 0.3 + mono * 1.0 + corner * 1.5 + maxl * 0.2 - high * 0.01


def _spawn_value(b):
    empties = [(r, c) for r in range(4) for c in range(4) if not b[r][c]]
    if not empties:
        return _heur2048(b)
    total = 0.0
    for r, c in empties:
        b2 = [row[:] for row in b]
        b2[r][c] = 2
        b4 = [row[:] for row in b]
        b4[r][c] = 4
        total += 0.9 * _heur2048(b2) + 0.1 * _heur2048(b4)
    return total / len(empties)


def move_scores(board):
    """Valid 2048 moves as (score, direction), best first."""
    out = []
    for d in range(4):
        nb, gained = move2048(board, d)
        if nb != board:
            out.append((gained * 0.05 + _spawn_value(nb), d))
    out.sort(reverse=True)
    return out


def best2048(board, exclude=()):
    moves = [(s, d) for s, d in move_scores(board) if d not in exclude]
    return moves[0][1] if moves else None


PROBE = r"""(() => {
 const visible=e=>e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
 if(document.activeElement?.matches('input,textarea,select,[contenteditable=true]'))return null;
 const root=[...document.querySelectorAll('[data-game],#game,.game,.game-board,#board,.board,.grid-container,.game-2048,#game-2048,[role=grid],canvas')].find(visible);
 if(!root)return null;
 const name=[document.title,root.dataset.game,root.getAttribute('aria-label'),root.id,typeof root.className==='string'?root.className:''].join(' ');
 const cells=[...root.querySelectorAll('[data-cell],.cell,.square,[role=gridcell],button')].filter(visible);
 if(/tic.?tac.?toe|noughts and crosses/i.test(name) && cells.length===9 && !root.closest('form')){
   const s=cells.map(e=>e.innerText.trim().toUpperCase()||'.').join('');
   if(/^[XO.]{9}$/.test(s))return {kind:'tic',s};
 }
 if(/2048/i.test(name+' '+location.pathname)){
   let b=Array.from({length:4},()=>[0,0,0,0]);
   const tiles=[...root.querySelectorAll('.tile')].filter(visible);
   if(tiles.length){
     for(const t of tiles){
       const cls=typeof t.className==='string'?t.className:'';
       const pm=cls.match(/tile-position-(\d)-(\d)/);
       const vm=cls.match(/\btile-(\d+)\b/);
       let v=parseInt((t.innerText||'').replace(/\D/g,''),10);
       if(vm)v=parseInt(vm[1],10);
       if(!pm||!Number.isFinite(v)||v<2)continue;
       const c=parseInt(pm[1],10)-1,r=parseInt(pm[2],10)-1;
       if(r>=0&&r<4&&c>=0&&c<4)b[r][c]=v;
     }
     if(b.some(row=>row.some(v=>v>0)))return {kind:'2048',board:b};
   }
   const cs=[...root.querySelectorAll('[data-cell],.cell,.grid-cell,.tile-cell,[role=gridcell]')].filter(visible);
   if(cs.length===16){
     const vals=cs.map(e=>{const raw=String((e.dataset&&e.dataset.value)??e.getAttribute('data-value')??e.innerText??'').trim();return /^\d+$/.test(raw)?parseInt(raw,10):0;});
     if(vals.some(v=>v>0) && vals.every(v=>v===0||(v>=2&&(v&(v-1))===0))){
       return {kind:'2048',board:[vals.slice(0,4),vals.slice(4,8),vals.slice(8,12),vals.slice(12,16)]};
     }
   }
 }
 if(/snake/i.test(name)){
   const rows=[...root.querySelectorAll('tr,.row,[role=row]')].slice(0,81).map(r=>
    [...r.children].map(c=>c.matches('.head,.snake-head,[data-type=head]')?'H':
     c.matches('.food,.apple,[data-type=food]')?'F':c.matches('.snake,.body,.wall,.snake-body,.obstacle')?'#':'.').join(''));
   if(rows.length)return {kind:'snake',rows};
 }
 const ball=root.querySelector('.ball,#ball'), paddle=root.querySelector('.paddle,#paddle');
 if(/brick|breakout|paddle/i.test(name) && visible(ball) && visible(paddle)){
   const b=ball.getBoundingClientRect(), p=paddle.getBoundingClientRect();
   return {kind:'paddle',delta:b.left+b.width/2-p.left-p.width/2};
 }
 if(root.matches('canvas,[data-game],#game,.game')||root.querySelector('canvas')) return {kind:'manual'};
 return null;
})()"""


def _send_key(browser, tid, key, stop):
    codes = {"arrowleft": 37, "arrowup": 38, "arrowright": 39, "arrowdown": 40, "space": 32, "enter": 13}
    vk = codes.get(key, ord(key[0].upper()))
    code = ("Arrow" + key[5:].title() if key.startswith("arrow") else "Space" if key == "space"
            else "Enter" if key == "enter" else "Key" + key.upper())
    params = dict(key=" " if key == "space" else code if key.startswith("arrow") or key == "enter" else key,
                  code=code, windowsVirtualKeyCode=vk)
    if key == "enter":
        params["text"] = "\r"
    def send(kind):
        browser._call_raw("cdp", tabId=tid, method="Input.dispatchKeyEvent", params=dict(type=kind, **params))
    try:
        send("rawKeyDown")
        stop.wait(.06)
    finally:
        send("keyUp")


def play(browser, moves, stop):
    tabs = _tabs(browser)
    tid = tabs["active"]
    target = next((t for t in tabs["tabs"] if t["id"] == tid), None)
    if not target or not _web(target) or browser.tab_in_use(tid):
        return "Open a single-player game in an idle Chrome tab first."
    browser._claim(tid)
    deadline = time.monotonic() + 12
    previous = None
    count = 0
    last_board, tried = None, set()
    while count < 30 and time.monotonic() < deadline:
        if stop.is_set():
            return "Stopped."
        # Keys go to our explicit tabId, so keep playing even if the user focuses another Chrome window;
        # stop only when that tab is closed or has navigated somewhere else.
        try:
            current = browser._call_raw("tab_info", tabId=tid) if hasattr(browser, "_call_raw") else {}
        except Exception:
            return "Stopped because the game tab closed."
        if current.get("url") not in (None, target["url"]):
            return "Stopped because the game tab changed."
        state = _eval(browser, tid, PROBE)
        if not state:
            return "I can't identify a game here. Focus the game, outside any text field."
        if moves:
            if count == len(moves):
                break
            _send_key(browser, tid, moves[count], stop)
            count += 1
            stop.wait(.09)
            continue
        kind = state["kind"]
        if kind == "tic":
            board = state["s"]
            if board.count("X") - board.count("O") not in (0, 1) or winner(board) or "." not in board:
                return "The board has no valid next turn."
            player = "X" if board.count("X") == board.count("O") else "O"
            move = best(board, player)[1]
            if stop.is_set():
                return "Stopped."
            check = """(() => {
            const r=[...document.querySelectorAll('[data-game],#game,.game,.game-board,#board,.board,[role=grid],canvas')].find(e=>e.getClientRects().length);
            if(!r||r.closest('form'))return false;
            const cells=[...r.querySelectorAll('[data-cell],.cell,.square,[role=gridcell],button')].filter(e=>e.getClientRects().length);
            if(cells.length!==9||cells.map(e=>e.innerText.trim().toUpperCase()||'.').join('')!=='%s')return false;
            const c=cells[%d];
            if(c.disabled||c.closest('a,form')||c.querySelector('a,input,button')||c.matches('input'))return false;
            c.click();return true;})()""" % (board, move)
            if _eval(browser, tid, check):
                stop.wait(.18)
                updated = _eval(browser, tid, PROBE) or {}
                if updated.get("s", board)[move] == player:
                    return f"Played {player} in square {move + 1}."
            return "I couldn't verify the move. Check whose turn it is."
        if kind == "2048":
            board = state["board"]
            if last_board != board:  # a new board: allow every direction again
                tried, last_board = set(), board
            choice = best2048(board, tried)
            if choice is None:
                return "No 2048 move changed the board." if count == 0 else f"Sent {count} game moves."
            tried.add(choice)
            _eval(browser, tid, "document.activeElement && document.activeElement.blur && document.activeElement.blur(); true")
            _send_key(browser, tid, DIRS2048[choice], stop)
            stop.wait(.28)
            updated = _eval(browser, tid, PROBE) or {}
            if updated.get("kind") == "2048" and updated.get("board") != board:
                count += 1
                last_board, tried = updated["board"], set()
            continue
        if kind == "snake":
            if previous == state["rows"]:
                break
            previous = state["rows"]
            key = snake(previous)
            if not key:
                break
        elif kind == "paddle":
            d = state["delta"]
            if abs(d) < 4:
                stop.wait(.1)
                continue
            key = "arrowleft" if d < 0 else "arrowright"
        else:
            return "I can't read that board. Try saying game keys left right up space."
        if stop.is_set():
            return "Stopped."
        _send_key(browser, tid, key, stop)  # explicit tabId prevents a replacement tab receiving keys
        count += 1
        stop.wait(.09)
    return f"Sent {count} game moves." if count else "No safe move detected on this board."
