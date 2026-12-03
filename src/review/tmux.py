import os
import re
import shlex
import shutil
import subprocess
import time

from review import claude, config, helix
from review.state import load, locked, session_name
from review.util import self_cmd, short_cmd, tmux_out
from review.worktree import code_width

q = shlex.quote

# alt keys need Option as Meta on a Mac; the F keys work everywhere
SWITCH_KEYS = (("M-1", "code"), ("F1", "code"), ("M-2", "panel"), ("M-3", "chat"), ("F3", "chat"))


def version():
    """tmux's version as (major, minor), or None."""
    if not shutil.which("tmux"):
        return None
    m = re.search(r"(\d+)\.(\d+)", tmux_out("-V"))
    return (int(m[1]), int(m[2])) if m else None


def live_window(d, st=None):
    """The tmux target a running review lives in, or None when it is closed."""
    if subprocess.run(["tmux", "has-session", "-t", f"={session_name(d)}"], capture_output=True).returncode == 0:
        return f"={session_name(d)}"
    try:
        t = (st or load(d)).get("tmux")
    except (OSError, ValueError):
        return None
    # window ids restart with the tmux server, so they only count for the server that made them
    if t and t["pid"] == tmux_out("display", "-p", "#{pid}") and t["windows"][0] in tmux_out("list-windows", "-a", "-F", "#{window_id}").split():
        return t["windows"][0]
    return None


def pane_width(cols, code, wanted=0):
    """Columns of the review pane: what the code leaves, at most 38% of the window, at least 52.

    @example pane_width(150, 162)  # Returns: 52
    """
    if wanted:
        return max(30, min(wanted, cols - 40))
    return max(52, min(cols - code, 100, int(cols * 0.38)))


def tmux(*args, check=True):
    return subprocess.run(["tmux", *args], check=check, capture_output=True, text=True).stdout.strip()


def launch(d):
    st = load(d)
    wt = d / "wt"
    first = st["hunks"][st["current"]]
    hx_config = d / "helix.toml"
    helix.write_config(hx_config, short_cmd())
    env = f"cd {q(str(wt))} && REVIEW_DIR={q(str(d))}"
    sysprompt = (
        f"The user is reviewing {st['name']} ({st['base'][:8]}..{st['tip'][:8]}) in the repo {st['repo']}. "
        f"The current directory is a worktree where HEAD is the base and the files are the reviewed version, "
        f"so `git diff HEAD` shows the whole change. The hunk the user is looking at is in {d}/state.json "
        f"under hunks[current]; read it when they say 'this', 'here' or 'tenhle'. Explain briefly, point at file:line. "
        f"Answer in {config.get().language}."
    )
    code_cmd = f"{env} {q(helix.binary())} -c {q(str(hx_config))} {q(first['file'] + ':' + str(first['first']))}; {env} {self_cmd('end')}"
    panel_cmd = f"{env} {self_cmd('panel')}"
    if claude.available():
        chat_cmd = f"{env} claude --append-system-prompt {q(sysprompt)}"
    else:
        chat_cmd = f"{env} printf 'claude CLI not found, see review setup\\n\\n'; exec ${{SHELL:-sh}}"

    inside = bool(os.environ.get("TMUX"))
    size = shutil.get_terminal_size()
    sess = session_name(d)
    if inside:
        w = tmux("new-window", "-P", "-F", "#{window_id}", "-n", "review", code_cmd)
        dims = tmux("display", "-p", "-t", w, "#{window_width} #{window_height}").split()
        cols = int(dims[0]) if len(dims) == 2 else size.columns
    else:
        w = tmux("new-session", "-d", "-P", "-F", "#{window_id}", "-s", sess, "-n", "review",
                 "-x", str(size.columns), "-y", str(size.lines), code_cmd)
        cols = size.columns
    side = pane_width(cols, code_width(st["hunks"], wt), config.get().pane_width)
    tmux("split-window", "-h", "-l", str(side), "-t", f"{w}.0", panel_cmd)
    tmux("select-pane", "-t", f"{w}.0")
    chat = tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-n", "claude", *(() if inside else ("-t", f"{sess}:")), chat_cmd)

    line = config.get().colors["line"]
    title = config.get().colors["title"]
    borders = {"pane-border-style": f"fg={line}", "pane-active-border-style": f"fg={line}",
               "pane-border-lines": "single", "pane-border-status": "top"}
    names = "#{?#{==:#{pane_index},0},code,review}"
    for win, fmt in ((w, f" #[fg={title}#,bold]{names}#[default] "),
                     (chat, f" #[fg={title}#,bold]claude#[default]  F1 or alt-1: back to the code ")):
        for k, v in {**borders, "pane-border-format": fmt}.items():
            tmux("set-option", "-w", "-t", win, k, v, check=False)
        tmux("set-option", "-w", "-t", win, "@review", d.name, check=False)
    # the review pane shows its own keys while it has focus
    tmux("set-option", "-s", "focus-events", "on", check=False)
    for key, where in SWITCH_KEYS:
        tmux("bind-key", "-n", key, "if-shell", "-F", "#{@review}",
             f"run-shell \"{self_cmd('go', where)} #{{@review}}\"", f"send-keys {key}", check=False)

    with locked(d) as st:
        st["tmux"] = {"pid": tmux_out("display", "-p", "#{pid}") if inside else tmux("display", "-p", "-t", w, "#{pid}"),
                      "windows": [w, chat]}
    if not inside:
        tmux("set-option", "-t", sess, "status", "off", check=False)
        tmux("set-option", "-t", sess, "mouse", "on", check=False)
        os.execvp("tmux", ["tmux", "attach", "-t", f"={sess}"])


def open_in_helix(st, h):
    """Make the review's helix open h, as `space r n` would."""
    t = st.get("tmux")
    if t:
        pane = f"{t['windows'][0]}.0"
        tmux("send-keys", "-t", pane, "Escape", check=False)
        # helix reads Escape followed at once by a key as alt-key
        time.sleep(0.2)
        tmux("send-keys", "-t", pane, f":open {h['file']}:{h['first']}", "Enter", check=False)


def send_to_pane(d, key):
    t = load(d).get("tmux")
    if t:
        tmux("send-keys", "-t", f"{t['windows'][0]}.1", key, check=False)


def go(d, where):
    """Switch to the code pane, the review pane or the claude window of a running review."""
    t = load(d).get("tmux")
    if not t:
        return
    code, chat = t["windows"]
    if where == "chat":
        tmux("select-window", "-t", chat, check=False)
    else:
        tmux("select-window", "-t", code, check=False)
        tmux("select-pane", "-t", f"{code}.{0 if where == 'code' else 1}", check=False)


def close(d, st):
    windows = st["tmux"]["windows"] if st and st.get("tmux") and live_window(d, st) else []
    subprocess.run(["tmux", "kill-session", "-t", f"={session_name(d)}"], capture_output=True)
    for w in reversed(windows):
        if w:
            subprocess.run(["tmux", "kill-window", "-t", w], capture_output=True)
