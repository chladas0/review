import os
import re
import subprocess
from pathlib import Path

from review.util import die, git

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")


def parse_diff(text):
    """Split a unified diff into hunks with the new-side range and the first changed line."""
    hunks, cur, path, old_path = [], None, None, None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            cur, path, old_path = None, None, None
        elif line.startswith("--- ") and cur is None:
            p = line[4:]
            old_path = p[2:] if p.startswith("a/") else None
        elif line.startswith("+++ ") and cur is None:
            p = line[4:]
            # a deleted file keeps its old name
            path = p[2:] if p.startswith("b/") else old_path
        elif (m := HUNK_RE.match(line)) and path:
            cur = {
                "id": len(hunks), "file": path,
                "old": int(m[1]), "start": int(m[3]), "len": int(m[4] or 1),
                "func": m[5].strip(), "lines": [], "first": None,
            }
            hunks.append(cur)
        elif cur is not None and line[:1] in (" ", "+", "-", "\\"):
            cur["lines"].append(line)
    for h in hunks:
        n = h["start"]
        for l in h["lines"]:
            if l[:1] in "+-" and h["first"] is None:
                h["first"] = max(n, 1)
            if l[:1] in " +":
                n += 1
        h["first"] = h["first"] or h["start"]
        h["add"] = sum(l[:1] == "+" for l in h["lines"])
        h["rm"] = sum(l[:1] == "-" for l in h["lines"])
    return hunks


def diff_hunks(base, tip, cwd=None):
    return parse_diff(git("diff", "-U3", "--no-color", "--no-ext-diff", base, tip, cwd=cwd))


def default_base(tip):
    for ref in ("origin/HEAD", "origin/master", "origin/main"):
        if git("rev-parse", "-q", "--verify", ref, check=False).strip():
            base = git("merge-base", tip, ref).strip()
            if base == tip:
                die(f"this branch is already in {ref}; pass a base, e.g. `review start HEAD~1` for the last commit")
            return base
    die("no origin/HEAD, origin/master or origin/main; pass a base: review start <base>")


def snapshot_working_tree(top, head):
    """A commit of the working tree as it is now (untracked files too), made without touching index or files."""
    gitdir = git("rev-parse", "--absolute-git-dir", cwd=top).strip()
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(gitdir) / f"review-index-{os.getpid()}"))
    try:
        run = lambda *a: subprocess.run(["git", *a], cwd=top, env=env, check=True, capture_output=True, text=True).stdout.strip()
        run("read-tree", head)
        run("add", "-A")
        tree = run("write-tree")
        return run("commit-tree", tree, "-p", head, "-m", "review: working tree")
    finally:
        Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)


def hunk_key(h):
    return h["file"] + "\n" + "\n".join(l for l in h["lines"] if l[:1] in "+-")


def resume(st, old):
    """Carry progress over from a saved review: all of it for the same diff, done marks for changes that did not move."""
    same = [(h["file"], h["lines"]) for h in old["hunks"]] == [(h["file"], h["lines"]) for h in st["hunks"]]
    if same:
        for k in ("hunks", "groups", "done", "current"):
            st[k] = old[k]
        if old.get("claude") == "done":
            st["claude"] = "done"
        return f"continuing, {len(st['done'])}/{len(st['hunks'])} done"
    was_done = {hunk_key(old["hunks"][i]) for i in old["done"]}
    st["done"] = [h["id"] for h in st["hunks"] if hunk_key(h) in was_done]
    return f"the branch changed, {len(st['done'])}/{len(st['hunks'])} changes kept as done"
