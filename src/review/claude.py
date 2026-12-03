import json
import shutil
import subprocess

from review import config
from review.state import load, locked, ordered
from review.util import git

ORDER_PROMPT = """You are preparing a code review: order the hunks so a reviewer reads them in the order that makes the change easiest to understand, and explain each one.
Put definitions and data structures before the code that uses them, the core change before its callers, config and docs after code, tests last.
Group related hunks under short titles (2-4 words).
For every hunk write:
- "note": what it changes, at most 8 words, like a commit subject.
- "explain": one or two short sentences, at most 40 words. Say why the hunk exists and what it changes in behaviour, from the commit messages and the other hunks. Do not retell the code line by line; the reviewer sees it. No advice, no "the reviewer should check", no judgement of whether it is correct.
Wrap identifiers in backticks, exactly as in the code. No other markdown.
Write titles, notes and explanations in %s.
Return only JSON: {"groups": [{"title": "...", "hunks": [{"id": 0, "note": "...", "explain": "..."}]}]}. Use every id exactly once.

Commits:
%s

Hunks:
%s"""

ASK_PROMPT = """The user is reviewing the change %s in a git worktree (the current directory; `git diff HEAD` shows the whole change).
They selected this code in %s near line %s:

%s

%s Read the surrounding code and `git log` if you need to.
Answer in %s. Start with the answer itself, then at most two sentences of context; 60 words at most. No lists, no headings. Wrap identifiers in backticks, exactly as in the code. Only explain; do not tell the reviewer what to check."""
ASK_EXPLAIN = "Explain what the selected code does and how it fits the change under review."
ASK_QUESTION = "Their question about it: %s\nAnswer that question."


def available():
    return shutil.which("claude") is not None


def run(prompt, timeout, cwd=None):
    out = subprocess.run(
        ["claude", "-p", "--no-session-persistence", "--model", config.get().model, "--output-format", "json"],
        input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd,
    ).stdout
    return json.loads(out)["result"]


def order(d):
    st = load(d)
    parts = []
    for h in st["hunks"]:
        body = "\n".join(h["lines"][:150])
        parts.append(f"### id {h['id']} {h['file']}:{h['first']} {h['func']}\n{body}")
    log = git("log", "--format=%s%n%b", f"{st['base']}..{st['tip']}", cwd=st["repo"], check=False)
    prompt = ORDER_PROMPT % (config.get().language, log.strip() or "(none)", "\n\n".join(parts))
    try:
        result = run(prompt, 600)
        data = json.loads(result[result.index("{"): result.rindex("}") + 1])
    except Exception as e:  # ordering is optional; the queue keeps file order
        with locked(d) as st:
            st["claude"] = f"failed: {e}"
        return
    with locked(d) as st:
        first_in_file_order = st["current"] == st["hunks"][0]["id"]
        apply_order(st, data)
        # helix still shows the first change in file order; move both only while the review has not begun
        jump = not st["done"] and first_in_file_order and st["current"] != ordered(st)[0]
        if jump:
            st["current"] = ordered(st)[0]
    if jump:
        from review import tmux
        tmux.open_in_helix(st, st["hunks"][st["current"]])


def apply_order(st, data):
    ids = {h["id"] for h in st["hunks"]}
    groups, seen = [], set()
    for g in data.get("groups", []):
        hs = []
        for item in g.get("hunks", []):
            i = item.get("id")
            if i in ids and i not in seen:
                seen.add(i)
                hs.append(i)
                st["hunks"][i]["note"] = item.get("note", "").replace("`", "")
                st["hunks"][i]["explain"] = item.get("explain", "")
        if hs:
            groups.append({"title": g.get("title", ""), "hunks": hs})
    rest = [i for i in sorted(ids) if i not in seen]
    if rest:
        groups.append({"title": "Other", "hunks": rest})
    st["groups"] = groups
    st["claude"] = "done"


def answer(d):
    st = load(d)
    ask = st.get("ask")
    if not ask:
        return
    q = ask.get("question")
    cur = st["hunks"][st["current"]]
    prompt = ASK_PROMPT % (st["name"], ask["file"] or cur["file"], ask["line"] or cur["first"], ask["text"][:6000],
                           ASK_QUESTION % q if q else ASK_EXPLAIN, config.get().language)
    try:
        text = run(prompt, 240, cwd=d / "wt").strip()
    except Exception as e:
        text = f"claude failed: {e}"
    with locked(d) as st:
        if st.get("ask", {}).get("seq") == ask["seq"]:
            st["ask"]["answer"] = text
