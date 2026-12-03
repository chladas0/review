import os
import re
import select
import shutil
import signal
import sys
import termios
import textwrap
import time
import tty
from pathlib import Path

from review import config
from review import tmux
from review.notes import of_hunk
from review.state import done_and_next, load, locked, ordered, section_done, step, undo

SECTION_WINDOW = 7

# keys in helix, with the selection; the pane has its own single keys below
HELIX_KEYS = [
    ("d", "done, go to the next change"),
    ("D", "whole section done"),
    ("n / p", "next / previous open change"),
    ("u", "mark this change as not done"),
    (".", "show the change under the cursor"),
    ("e", "explain the selected code"),
    ("E", "ask about the selection, enter sends it"),
    ("m", "note on the selection, enter saves it"),
    ("M", "remove the last note of this change"),
    ("l", "list all changes"),
    ("c", "talk to claude; F1 or alt-1 comes back"),
    ("?", "hide this"),
]
PANE_KEYS = [
    ("d / D", "done, section done"),
    ("n / p", "next / previous open change"),
    ("u", "not done"),
    ("j / k", "scroll, also the mouse wheel"),
    ("click", "a change in the list opens it"),
    ("q", "back to the code"),
    ("?", "hide this"),
]

HELIX_BAR = [("d", "done"), ("n/p", "move"), ("e", "explain"), ("m", "note"), ("c", "claude"), ("?", "keys")]
PANE_BAR = [("d", "done"), ("n/p", "move"), ("D", "section"), ("click", "jump"), ("q", "code"), ("?", "keys")]

SCROLL = {b"j": 3, b"k": -3, b"J": 8, b"K": -8, b"\x1b[B": 1, b"\x1bOB": 1, b"\x1b[A": -1, b"\x1bOA": -1,
          b" ": 12, b"\x1b[6~": 12, b"\x1b[5~": -12, b"g": -10 ** 6, b"G": 10 ** 6}

# the row of the panel each change of the overview is drawn on, for mouse clicks
ROW_HUNK = {}
# how far the change below the overview can scroll, as the last drawing found it
VIEW = {"max": 0}


def fg(name, s):
    r, g, b = config.hex_rgb(config.get().colors[name])
    return f"\x1b[38;2;{r};{g};{b}m{s}\x1b[39m"


def bg(name, s):
    r, g, b = config.hex_rgb(config.get().colors[name])
    return f"\x1b[48;2;{r};{g};{b}m{s}\x1b[49m"


def bold(s):
    return f"\x1b[1m{s}\x1b[22m"


def visible_len(s):
    return len(re.sub(r"\x1b\[[0-9;]*m", "", s))


def clip(s, width):
    out, n, i = [], 0, 0
    while i < len(s) and n < width:
        if s[i] == "\x1b":
            j = s.index("m", i) + 1
            out.append(s[i:j])
            i = j
            continue
        out.append(s[i])
        n += 1
        i += 1
    return "".join(out) + "\x1b[0m"


def ell(s, w):
    """Cut plain text to w columns with an ellipsis.

    @example ell("done-section", 6)  # Returns: "done-…"
    """
    if w <= 0:
        return ""
    return s if len(s) <= w else s[: max(w - 1, 0)] + "…"


def wrap_code(s, w):
    """Split a code line into rows of at most w columns, breaking at spaces when it can."""
    out = []
    while len(s) > w:
        cut = s.rfind(" ", w // 2, w + 1)
        cut = cut if cut > 0 else w
        out.append(s[:cut])
        s = s[cut:].lstrip(" ") if cut != w else s[cut:]
    return out + [s]


def claude_status(st, width):
    """A line about Claude's ordering when it is not done, else None."""
    state = str(st.get("claude", ""))
    if state == "running":
        return " " + fg("purple", ell("claude is ordering and explaining the changes…", width - 2))
    if state == "missing":
        return " " + fg("dim", ell("claude CLI not found: file order, no explanations", width - 2))
    if state.startswith("failed"):
        return " " + fg("del", ell("claude failed: file order, no explanations", width - 2))
    return None


def key_bar(width, focused=False):
    """The main keys of the focused pane, as many as fit in width columns."""
    items = [fg("fg", k) + " " + fg("dim", v) for k, v in (PANE_BAR if focused else HELIX_BAR)]
    lead = "" if focused else fg("dim", "space r ")
    while items:
        row = " " + lead + "  ".join(items)
        if visible_len(row) <= width:
            return row
        items.pop(-2 if len(items) > 1 else -1)
    return ""


def words(text):
    """Split prose into words, each a list of (text, is_code) pieces; `x` marks code.

    @example words("calls `f`, then")  # Returns: [[("calls", False)], [("f", True), (",", False)], [("then", False)]]
    """
    out, glue = [], False
    for k, seg in enumerate(text.split("`")):
        for j, w in enumerate(seg.split(" ")):
            if w:
                if j == 0 and glue:
                    out[-1].append((w, k % 2 == 1))
                else:
                    out.append([(w, k % 2 == 1)])
        glue = bool(out) and not seg.endswith(" ") and (bool(seg) or glue)
    return out


def prose(text, width, tone="fg", indent=" "):
    """Wrap prose to width, with `identifiers` in the accent colour."""
    rows = []
    for para in text.split("\n"):
        line, n = [], 0
        for w in words(para):
            wl = sum(len(t) for t, _ in w)
            if line and n + 1 + wl > width - len(indent):
                rows.append(line)
                line, n = [], 0
            line.append(w)
            n += wl + (1 if n else 0)
        rows.append(line)
    return [indent + " ".join("".join(fg("acc" if code else tone, t) for t, code in w) for w in line) for line in rows]


def badge(h):
    if h["old"] == 0:
        return fg("add", "new file")
    if h["start"] == 0 and h["len"] == 0:
        return fg("del", "deleted file")
    return ""


def render_focus(st, width, height, focused=False, scroll=0):
    """The change in front of you, then where it sits in the review, read top to bottom."""
    order, done, cur = ordered(st), set(st["done"]), st["current"]
    h = st["hunks"][cur]
    n_done, total = len(done & set(order)), len(order)

    count = f"{n_done}/{total}"
    # the key bar comes first; the progress bar gives up width for it
    bar_w = max(6, min(8, width // 8))
    filled = round(bar_w * n_done / total) if total else 0
    bar = fg("add", "━" * filled) + fg("dim", "━" * (bar_w - filled)) + " " + fg("fg", count)

    body = []
    if status := claude_status(st, width):
        body += [status, ""]
    title = textwrap.wrap(h.get("note") or h["func"] or Path(h["file"]).name, width - 6)
    for k, w in enumerate(title):
        body.append(" " + bold(fg("title", w)) + (fg("add", "  ✓") if cur in done and k == len(title) - 1 else ""))
    stat = " ".join(fg("add" if x[0] == "+" else "del", x) for x in
                    (f"+{h['add']}" if h["add"] else "", f"-{h['rm']}" if h["rm"] else "") if x)
    tag = badge(h)
    loc = ell(f"{h['file']}:{h['first']}", width - 16 - (len("deleted file") if tag else 0))
    body += [" " + fg("dim", loc) + "  " + stat + ("  " + tag if tag else ""), ""]
    if h.get("explain"):
        body += prose(h["explain"], width - 2) + [""]

    for n in of_hunk(st, cur):
        if body[-1] != "":
            body.append("")
        where = f"{n['line']}" + (f"-{n['end']}" if n.get("end", n["line"]) != n["line"] else "")
        body += [" " + fg("note", "◆ ") + fg("dim", where)] + prose(n["body"], width - 2, indent="   ")
    if of_hunk(st, cur):
        body.append("")

    ask = st.get("ask")
    if ask:
        sel = ask["text"].replace("\t", "    ").split("\n")
        dedent = min((len(x) - len(x.lstrip(" ")) for x in sel if x.strip()), default=0)
        body += [titled_rule("claude", width, "purple"), ""]
        body += [" " + fg("purple", "▎") + fg("mute", ell(x[dedent:], width - 4)) for x in sel[:4]]
        if len(sel) > 4:
            body.append(" " + fg("purple", "▎") + fg("dim", f"… {len(sel) - 4} more lines"))
        if ask.get("question"):
            body += [""] + [" " + bold(fg("fg", w)) for w in textwrap.wrap(ask["question"], width - 3)]
        body.append("")
        body += prose(ask["answer"], width - 2) if ask["answer"] else [" " + fg("purple", "claude is reading it…")]
        body.append("")
    removed = removed_rows(h, width)
    if removed:
        body += removed + [""]

    # the overview keeps one height for every section, so the change below it never jumps
    groups = st["groups"] or [{"title": st["name"], "hunks": order}]
    rows, ids = section_rows(st, width)
    top = [""] + rows
    ROW_HUNK.clear()
    ROW_HUNK.update({k + 1: i for k, i in enumerate(ids) if i is not None})
    top += [""] * (1 + len(groups) + min(SECTION_WINDOW, max(len(g["hunks"]) for g in groups)) - len(top))
    if total and n_done == total:
        msg = f"  ✓ all {total} changes reviewed"
        hint = "quit helix or run `review end` to close  "
        hint = hint if len(msg) + len(hint) + 2 <= width else ""
        msg = ell(msg, width)
        banner = bold(msg) + " " * max(0, width - len(msg) - len(hint)) + hint
        top = ["", bg("add_bg", fg("add", banner + " " * max(0, width - visible_len(banner)))), ""] + top[1:]
        shifted = {r + 2: i for r, i in ROW_HUNK.items()}
        ROW_HUNK.clear()
        ROW_HUNK.update(shifted)
    top += ["", titled_rule("change", width), ""]
    foot = []
    if st.get("help"):
        keys = PANE_KEYS if focused else HELIX_KEYS
        lead = "" if focused else "space r "
        foot += [titled_rule("keys here" if focused else "keys in helix", width), ""]
        foot += [" " + fg("fg", (lead + k).ljust(15)) + fg("mute", ell(v, width - 17)) for k, v in keys] + [""]
    bar_len = bar_w + len(count) + 2
    keys = key_bar(width - bar_len - 2, focused)
    foot += [keys + " " * max(1, width - visible_len(keys) - bar_len) + bar]
    while body and not body[-1]:
        body.pop()
    room = max(3, height - len(top) - len(foot) - 1)
    VIEW["max"] = max(0, len(body) - room + 1) if len(body) > room else 0
    if len(body) > room:
        off = min(scroll, VIEW["max"])
        rest = len(body) - off - (room - 1)
        more = "  ".join(x for x in (f"↑ {off}" if off else "", f"↓ {rest}" if rest > 0 else "") if x)
        body = body[off:off + room - 1] + [fg("dim", " " * max(0, width - len(more) - 1) + more)]
    return (top + body + [""] * (height - len(top) - len(foot) - len(body)) + foot)[:height]


def titled_rule(title, width, tone="title"):
    """A divider that names what is under it, drawn like the pane titles."""
    return fg("line", "── ") + bold(fg(tone, title)) + " " + fg("line", "─" * max(0, width - len(title) - 4))


def section_rows(st, width):
    """The section you are in with its changes spelled out, the other sections as one row each.

    Returns the rows and, for each row, the change it shows or None.
    """
    done, cur = set(st["done"]), st["current"]
    hs = st["hunks"]
    noted = {n["hunk"] for n in st.get("notes", [])}
    groups = st["groups"] or [{"title": st["name"], "hunks": ordered(st)}]
    tw = min(max(len(g["title"]) for g in groups), max(12, width // 2))
    rows, ids = [], []
    for g in groups:
        if cur not in g["hunks"]:
            room = max(4, (width - tw - 12) // 2)
            if len(g["hunks"]) <= room:
                marks = " ".join(fg("add", "✓") if i in done else fg("dim", "·") for i in g["hunks"])
            else:
                marks = fg("dim", f"{sum(i in done for i in g['hunks'])}/{len(g['hunks'])}")
            rows.append(" " + fg("dim", ell(g["title"], tw).ljust(tw)) + "   " + marks)
            ids.append(next((i for i in g["hunks"] if i not in done), g["hunks"][0]))
            continue
        ids_ = g["hunks"]
        start = max(0, min(ids_.index(cur) - SECTION_WINDOW // 2, len(ids_) - SECTION_WINDOW))
        shown = ids_[start:start + SECTION_WINDOW]
        n_done = sum(i in done for i in ids_)
        count = f"{n_done}/{len(ids_)}" if len(ids_) > SECTION_WINDOW else ""
        title = ell(g["title"], width - len(count) - 4)
        rows.append(" " + bold(fg("blue", title)) + " " * max(1, width - len(title) - len(count) - 2) + fg("dim", count))
        ids.append(None)
        for i in shown:
            text = ell(hs[i].get("note") or hs[i]["func"] or Path(hs[i]["file"]).name, width - 9)
            pen = fg("note", " ◆") if i in noted else ""
            if i == cur:
                rows.append("   " + fg("fg", "▶ ") + bold(fg("title", text)) + pen)
            elif i in done:
                rows.append("   " + fg("add", "✓ ") + fg("dim", text) + pen)
            else:
                rows.append("   " + fg("dim", "· ") + fg("mute", text) + pen)
            ids.append(i)
    return rows, ids


def removed_rows(h, width):
    """The lines the change deletes; the editor shows everything else."""
    removed, o = [], h["old"]
    for l in h["lines"]:
        if l[:1] == "-":
            removed.append((o, l[1:].replace("\t", "    ")))
        if l[:1] in " -":
            o += 1
    if not removed:
        return []
    dedent = min((len(b) - len(b.lstrip(" ")) for _, b in removed if b.strip()), default=0)
    bw = max(width - 11, 20)
    out = ["", titled_rule("removed", width), ""]
    for num, body in removed:
        for k, chunk in enumerate(wrap_code(body[dedent:], bw)):
            lead = fg("del", f"{num:>6}") if k == 0 else " " * 6
            out.append(" " + lead + " " + bg("del_bg", fg("del", (" " if k == 0 else "↪") + " " + chunk.ljust(bw))))
    return out


def act(d, key):
    """Run a single-key review action of the focused pane; returns False for keys it does not know."""
    actions = {b"d": done_and_next, b"D": section_done, b"n": lambda st: step(st, 1),
               b"p": lambda st: step(st, -1), b"u": undo}
    if key == b"?":
        with locked(d) as st:
            st["help"] = not st.get("help")
        return True
    if key in (b"q", b"\x1b"):
        tmux.go(d, "code")
        return True
    if key not in actions:
        return False
    with locked(d) as st:
        actions[key](st)
    tmux.open_in_helix(st, st["hunks"][st["current"]])
    return True


def jump_to(d, i):
    with locked(d) as st:
        st["current"] = i
        st.pop("ask", None)
    tmux.open_in_helix(st, st["hunks"][i])


MOUSE_RE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")


def handle_input(d, data):
    """Mouse clicks and wheel, focus changes, then keys; returns the new focus (or None) and the scroll."""
    focus, scroll = None, 0
    for m in MOUSE_RE.finditer(data):
        b, y, release = int(m[1]), int(m[3]), m[4] == b"m"
        if b in (64, 65):
            scroll += 3 if b == 65 else -3
        elif b == 0 and not release and (y - 1) in ROW_HUNK:
            jump_to(d, ROW_HUNK[y - 1])
    data = MOUSE_RE.sub(b"", data)
    if b"\x1b[I" in data:
        focus = True
    if b"\x1b[O" in data:
        focus = False
    data = data.replace(b"\x1b[I", b"").replace(b"\x1b[O", b"")
    moved = sum(n for k, n in SCROLL.items() for _ in range(data.count(k)))
    if moved:
        scroll += moved
    elif len(data) == 1 or data == b"\x1b":
        act(d, data)
    return focus, scroll


def run(d):
    """Draw the panel whenever the state, the size or the focus changes, and take keys and clicks."""
    out = sys.stdout
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd) if os.isatty(fd) else None
    if saved:
        tty.setcbreak(fd)
    # alternate screen, no cursor, SGR mouse, focus events
    out.write("\x1b[?25l\x1b[?1049h\x1b[?1000h\x1b[?1006h\x1b[?1004h")

    def restore(*_):
        if saved:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        out.write("\x1b[?1004l\x1b[?1006l\x1b[?1000l\x1b[?1049l\x1b[?25h")
        out.flush()
        sys.exit(0)

    signal.signal(signal.SIGTERM, restore)
    signal.signal(signal.SIGHUP, restore)
    last, focused, scroll, scroll_for = None, False, 0, None
    try:
        while True:
            try:
                mtime = (d / "state.json").stat().st_mtime
            except FileNotFoundError:
                restore()
            size = shutil.get_terminal_size()
            key = (mtime, size, focused, scroll)
            if key != last:
                last = key
                try:
                    st = load(d)
                    # every change starts at its top
                    if st["current"] != scroll_for:
                        scroll, scroll_for = 0, st["current"]
                    lines = render_focus(st, size.columns, size.lines, focused, scroll)[: size.lines]
                except (ValueError, KeyError):
                    last = None
                    time.sleep(0.1)
                    continue
                # rows are overwritten in place, so nothing flickers
                out.write("\x1b[H" + "\n".join(clip(l, size.columns) + "\x1b[K" for l in lines) + "\x1b[J")
                out.flush()

            if saved and select.select([fd], [], [], 0.15)[0]:
                f, moved = handle_input(d, os.read(fd, 256))
                if f is not None:
                    focused = f
                scroll = max(0, min(scroll + moved, VIEW["max"]))
            elif not saved:
                time.sleep(0.15)
    except KeyboardInterrupt:
        restore()
