import json
import re
import subprocess
from pathlib import Path

from review.diff import parse_diff
from review.state import hunk_at
from review.worktree import FIXES


def add(st, file, start, end, text, body):
    """Attach a note to lines start..end of file; the change it belongs to becomes current."""
    h = hunk_at(st, file, start)
    st.setdefault("notes", []).append({"file": file, "line": start, "end": end, "text": text, "body": body,
                                       "hunk": h["id"] if h else None})
    if h:
        st["current"] = h["id"]


def drop_last(st):
    """Remove the newest note of the current change; returns whether one was removed."""
    notes = st.get("notes", [])
    for k in range(len(notes) - 1, -1, -1):
        if notes[k]["hunk"] == st["current"]:
            del notes[k]
            return True
    return False


def where(n):
    """Where a note sits, as file:line or file:first-last.

    @example where({"file": "a.py", "line": 3, "end": 5})  # Returns: "a.py:3-5"
    """
    end = n.get("end", n["line"])
    return f"{n['file']}:{n['line']}" + (f"-{end}" if end != n["line"] else "")


def in_diff(hunks, file, first, last):
    """Whether lines first..last of file sit inside one hunk, where GitHub takes line comments."""
    return any(h["file"] == file and h["start"] <= first and last < h["start"] + max(h["len"], 1) for h in hunks)


def of_hunk(st, i):
    return [n for n in st.get("notes", []) if n["hunk"] == i]


def lang(path):
    """A fenced-code language for a file name.

    @example lang("src/app.tsx")  # Returns: "tsx"
    """
    return Path(path).suffix.lstrip(".") or ""


def markdown(st, patch=""):
    """The notes and the edits of a review, ready to paste into a merge request or a chat."""
    out = [f"## Review of {st['name']}", ""]
    for n in sorted(st.get("notes", []), key=lambda n: (n["file"], n["line"])):
        out.append(f"**{where(n)}**")
        if n["text"].strip():
            out += ["", f"```{lang(n['file'])}", n["text"].rstrip("\n"), "```"]
        out += ["", n["body"], ""]
    if patch.strip():
        out += ["Suggested edits:", "", "```diff", patch.rstrip("\n"), "```", ""]
    return "\n".join(out).rstrip("\n") + "\n"


def saved_patch(d):
    p = d / FIXES
    return p.read_text() if p.is_file() else ""


def suggestions(patch, hunks):
    """GitHub suggestion comments for the edits that touch lines of the reviewed diff, and the rest as a patch.

    A suggestion replaces whole lines of the reviewed version, so an edit hunk only fits when all
    the lines it replaces are inside one hunk of the pull request.
    """
    comments, rest = [], []
    for e in parse_diff(patch):
        lines, first = e["lines"], e["old"]
        a, b = 0, len(lines)
        while a < b and lines[a][:1] == " ":
            a += 1
        while b > a and lines[b - 1][:1] == " ":
            b -= 1
        # a pure insertion keeps its context, the only lines a suggestion can replace
        if any(l[:1] == "-" for l in lines[a:b]):
            lines, first = lines[a:b], first + a
        old_lines = [l[1:] for l in lines if l[:1] in " -"]
        new_lines = [l[1:] for l in lines if l[:1] in " +"]
        last = first + max(len(old_lines), 1) - 1
        if not old_lines or not in_diff(hunks, e["file"], first, last):
            rest.append(e)
            continue
        c = {"path": e["file"], "line": last, "side": "RIGHT",
             "body": "```suggestion\n" + "".join(l + "\n" for l in new_lines) + "```"}
        if first != last:
            c |= {"start_line": first, "start_side": "RIGHT"}
        comments.append(c)
    return comments, rest


def review_payload(st, patch):
    """The body of a GitHub pull request review: notes on diff lines as comments, everything else in the body."""
    hunks = st["hunks"]
    comments, body = [], []
    for n in st.get("notes", []):
        end = n.get("end", n["line"])
        if in_diff(hunks, n["file"], n["line"], end):
            c = {"path": n["file"], "line": end, "side": "RIGHT", "body": n["body"]}
            if end != n["line"]:
                c |= {"start_line": n["line"], "start_side": "RIGHT"}
            comments.append(c)
        else:
            body.append(f"**{where(n)}** {n['body']}")
    sugg, rest = suggestions(patch, hunks)
    comments += sugg
    if rest:
        diff = "\n".join(f"@@ {e['file']}:{e['old']} @@\n" + "\n".join(e["lines"]) for e in rest)
        body += ["Edits outside the diff:", "", "```diff", diff, "```"]
    return {"commit_id": st["tip"], "body": "\n\n".join(body), "comments": comments}


def submit(st, patch, event):
    """Post the review to the pull request with gh; returns gh's error text, or None."""
    m = re.match(r"https://([^/]+)/([^/]+)/([^/]+)/pull/(\d+)", st["pr"]["url"])
    host, owner, repo, n = m.groups()
    payload = review_payload(st, patch) | {"event": event}
    out = subprocess.run(["gh", "api", "--hostname", host, "-X", "POST", f"repos/{owner}/{repo}/pulls/{n}/reviews", "--input", "-"],
                         input=json.dumps(payload), capture_output=True, text=True)
    return None if out.returncode == 0 else (out.stderr or out.stdout).strip()
