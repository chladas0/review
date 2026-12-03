import contextlib
import fcntl
import json
import os
import re
from pathlib import Path

from review.util import die, git


def root():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "review"


def slug_for(top, name):
    """The directory name of a review.

    @example slug_for("/src/nginx", "jc/fix cache")  # Returns: "nginx-jc-fix-cache"
    """
    return re.sub(r"[^A-Za-z0-9._-]+", "-", f"{Path(top).name}-{name}")


def session_name(d):
    """The tmux session of a review run outside tmux; tmux cuts names at 60."""
    return f"review-{Path(d).name}"[:60]


def session_dir(slug=None):
    """The review to act on: the named one, the worktree we are in, this branch's, or the only one."""
    base = root()
    if slug:
        d = base / slug
        return d if d.exists() else die(f"no review named {slug}")
    if os.environ.get("REVIEW_DIR"):
        return Path(os.environ["REVIEW_DIR"])
    cwd = Path.cwd().resolve()
    all_ = [d for d in base.glob("*/") if (d / "state.json").exists()]
    for d in all_:
        if cwd == d / "wt" or (d / "wt") in cwd.parents:
            return d
    top = git("rev-parse", "--show-toplevel", check=False).strip()
    if top:
        name = git("rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
        d = base / slug_for(top, name)
        if d in all_:
            return d
    if len(all_) == 1:
        return all_[0]
    names = ", ".join(d.name for d in all_)
    die(f"which review? pass its name: {names}" if all_ else "no review is open")


def load(d):
    return json.loads((d / "state.json").read_text())


def save(d, st):
    tmp = d / f"state.json.{os.getpid()}"
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(d / "state.json")


@contextlib.contextmanager
def locked(d):
    """Serialize read-modify-write of the state; helix fires `done` and `next` at once."""
    with open(d / "lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        st = load(d)
        yield st
        save(d, st)


def ordered(st):
    """Hunk ids in review order: Claude's groups when present, file order otherwise."""
    if st.get("groups"):
        return [i for g in st["groups"] for i in g["hunks"]]
    return [h["id"] for h in st["hunks"]]


def hunk_at(st, path, line):
    """The hunk of path that covers line, or the nearest one below it."""
    cands = [h for h in st["hunks"] if h["file"] == path]
    if not cands:
        return None
    for h in cands:
        if h["start"] <= line < h["start"] + max(h["len"], 1):
            return h
    return min(cands, key=lambda h: abs(h["start"] - line))


def step(st, delta):
    """Move current to the next open hunk in review order, delta steps at a time."""
    st.pop("ask", None)
    order = ordered(st)
    pos = order.index(st["current"]) if st["current"] in order else -1
    done = set(st["done"])
    for k in range(1, len(order) + 1):
        i = order[(pos + delta * k) % len(order)]
        if i not in done or len(done) == len(order):
            st["current"] = i
            break


def done_and_next(st, h=None):
    """Mark h (or the current change) done and move to the next open one."""
    h = h or st["hunks"][st["current"]]
    if h["id"] not in st["done"]:
        st["done"].append(h["id"])
    st["current"] = h["id"]
    step(st, 1)


def section_done(st):
    """Mark every change of the current section done and move to the next open one."""
    cur = st["current"]
    ids = next((g["hunks"] for g in st["groups"] if cur in g["hunks"]), [cur])
    st["done"] += [i for i in ids if i not in st["done"]]
    step(st, 1)


def undo(st, h=None):
    h = h or st["hunks"][st["current"]]
    st["done"] = [i for i in st["done"] if i != h["id"]]
    st["current"] = h["id"]
