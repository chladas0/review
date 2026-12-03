import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from review import claude, config, helix, notes, panel, setup, tmux, worktree
from review.diff import default_base, diff_hunks, resume, snapshot_working_tree
from review.state import done_and_next, hunk_at, load, locked, ordered, root, save, section_done, session_dir, slug_for, step, undo
from review.util import die, git


def spawn(*args):
    """Run review in the background, detached from the terminal."""
    subprocess.Popen([sys.executable, "-m", "review", *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def start(top, base, tip, name, fresh=False, no_claude=False, pr=None):
    if missing := setup.missing_required():
        die(f"{', '.join(t.name for t in missing)} missing or too old; run `review setup`")
    slug = slug_for(top, name)
    d = root() / slug
    old = None
    if d.exists():
        # a live review is reopened, a closed one continues from its saved state
        target = None if fresh else tmux.live_window(d)
        if target:
            os.execvp("tmux", ["tmux", "select-window" if target.startswith("@") else "attach", "-t", target])
        try:
            old = None if fresh else load(d)
        except (OSError, ValueError):
            pass
        end_review(d, top, forget=fresh)
    hunks = diff_hunks(base, tip, cwd=top)
    if not hunks:
        die(f"no changes between {base[:8]} and {tip[:8]}")

    d.mkdir(parents=True, exist_ok=True)
    worktree.create(top, d, base, tip)
    use_claude = not no_claude and config.get().claude
    st = {
        "repo": top, "name": name, "slug": slug, "base": base, "tip": tip,
        "hunks": hunks, "groups": [], "done": [], "current": None,
        "claude": "skipped" if not use_claude else "running" if claude.available() else "missing",
        "notes": old.get("notes", []) if old else [], "pr": pr,
    }
    st["current"] = ordered(st)[0]
    if old:
        print(f"review: {resume(st, old)}", flush=True)
    save(d, st)
    if st["claude"] == "running":
        spawn("_order", str(d))
    tmux.launch(d)


def end_review(d, repo=None, forget=True):
    """Close the review; its state.json stays unless forget."""
    st = None
    try:
        st = load(d)
        repo = repo or st["repo"]
    except (OSError, ValueError, KeyError):
        pass
    tmux_windows_st = dict(st) if st else None
    if not forget and st:
        with locked(d) as cur:
            cur.pop("tmux", None)
            cur.pop("ask", None)
    worktree.remove(repo, d, forget, st and st.get("tip"))
    tmux.close(d, tmux_windows_st)


def cmd_start(a):
    top = git("rev-parse", "--show-toplevel", check=False).strip() or die("not in a git repository")
    os.chdir(top)
    tip_ref = a.tip or "HEAD"
    tip = git("rev-parse", tip_ref).strip()
    base = git("rev-parse", a.base).strip() if a.base else default_base(tip)
    if not a.tip and git("status", "--porcelain").strip():
        tip = snapshot_working_tree(top, tip)
        print("review: including uncommitted changes", flush=True)
    name = git("rev-parse", "--abbrev-ref", tip_ref, check=False).strip()
    name = name if name and name != "HEAD" else tip[:8]
    start(top, base, tip, name, a.fresh, a.no_claude)


def cmd_pr(a):
    """Review a GitHub pull request without checking it out."""
    shutil.which("gh") or die("`review pr` needs the GitHub CLI: https://cli.github.com")
    top = git("rev-parse", "--show-toplevel", check=False).strip() or die("not in a git repository")
    os.chdir(top)
    out = subprocess.run(["gh", "pr", "view", a.pr, "--json", "number,headRefName,headRefOid,baseRefName,url"],
                         capture_output=True, text=True)
    if out.returncode:
        die(out.stderr.strip() or f"no pull request {a.pr}")
    pr = json.loads(out.stdout)
    n = pr["number"]
    print(f"review: fetching #{n} {pr['headRefName']} into {pr['baseRefName']}", flush=True)
    fetch = subprocess.run(["git", "fetch", "--quiet", "origin", f"refs/pull/{n}/head",
                            f"+refs/heads/{pr['baseRefName']}:refs/remotes/origin/{pr['baseRefName']}"])
    if fetch.returncode:
        die("git fetch failed")
    tip = pr["headRefOid"]
    base = git("merge-base", tip, f"origin/{pr['baseRefName']}").strip()
    start(top, base, tip, f"pr-{n}-{pr['headRefName']}", a.fresh, a.no_claude, {"number": n, "url": pr["url"]})


def cmd_attach(a):
    d = session_dir(a.name)
    target = tmux.live_window(d) or die(f"{d.name} is closed; `review start` in {load(d)['repo']} continues it")
    os.execvp("tmux", ["tmux", "select-window" if target.startswith("@") else "attach", "-t", target])


def cmd_list(_):
    reviews = sorted(root().glob("*/state.json"))
    if not reviews:
        print("no saved reviews")
    for p in reviews:
        st = json.loads(p.read_text())
        live = tmux.live_window(p.parent, st)
        print(f"{st['slug']:<40} {len(st['done']):>3}/{len(st['hunks']):<3} {'open' if live else 'closed':<6}  {st['repo']}")


def cmd_end(a):
    d = session_dir(a.name)
    st = load(d)
    end_review(d, forget=False)
    print(f"review: closed {d.name} at {len(st['done'])}/{len(st['hunks'])}; `review start` continues, `review forget` drops it")
    extra = []
    if st.get("notes"):
        extra.append(f"{len(st['notes'])} note" + ("s" if len(st["notes"]) > 1 else ""))
    if notes.saved_patch(d).strip():
        extra.append("your edits")
    if extra:
        hint = "`review submit` posts them to the pull request" if st.get("pr") else "`review notes` prints them, `review apply` puts the edits into your checkout"
        print(f"review: kept {' and '.join(extra)}; {hint}")


def current_patch(d, st):
    """The user's edits: from the open worktree, or the patch saved when the review closed."""
    return worktree.edits(d, st["tip"]) if (d / "wt").is_dir() else notes.saved_patch(d)


def cmd_note(a):
    """Add a note to the editor selection on stdin; the arguments are the note."""
    body = " ".join(a.body).strip()
    if not body:
        return
    d = session_dir()
    text = sys.stdin.read().strip("\n")
    if len(text.strip()) <= 1:
        text = ""
    end = a.line
    start = max(1, end - text.count("\n")) if text else end
    if not text:
        try:
            text = (d / "wt" / a.file).read_text(errors="replace").splitlines()[end - 1]
        except (OSError, IndexError):
            pass
    with locked(d) as st:
        notes.add(st, a.file, start, end, text, body)


def cmd_unnote(_):
    with locked(session_dir()) as st:
        notes.drop_last(st)


def cmd_notes(a):
    d = session_dir(a.name)
    st = load(d)
    print(notes.markdown(st, current_patch(d, st)), end="")


def cmd_apply(a):
    """Put the edits made during the review into the checkout."""
    d = session_dir(a.name)
    st = load(d)
    patch = current_patch(d, st)
    if not patch.strip():
        die("no edits to apply")
    apply = lambda *flags: subprocess.run(["git", "apply", "--whitespace=nowarn", *flags, "-"], cwd=st["repo"], input=patch,
                                          capture_output=True, text=True)
    if apply().returncode == 0:
        print("review: applied your edits; `git diff` shows them")
        return
    # a checkout that moved on still takes the edits when git can merge them
    out = apply("--3way")
    if out.returncode:
        die(f"the edits do not apply to {st['repo']}:\n{out.stderr.strip()}")
    print("review: merged your edits; `git diff --cached` shows them")


def cmd_submit(a):
    """Post the notes and edits to the GitHub pull request as one review."""
    d = session_dir(a.name)
    st = load(d)
    if not st.get("pr"):
        die("`review submit` works for reviews opened with `review pr`; `review notes` prints the notes")
    patch = current_patch(d, st)
    payload = notes.review_payload(st, patch)
    event = "APPROVE" if a.approve else "REQUEST_CHANGES" if a.request_changes else "COMMENT"
    if not payload["comments"] and not payload["body"] and event == "COMMENT":
        die("nothing to post: no notes and no edits")
    print(f"{st['pr']['url']}\n  {len(payload['comments'])} line comments"
          + (", a summary" if payload["body"] else "") + f", as {event.lower().replace('_', ' ')}")
    if not setup.ask("post it?"):
        return
    err = notes.submit(st, patch, event)
    if err:
        die(f"GitHub refused the review: {err}")
    print("review: posted")


def cmd_forget(a):
    d = session_dir(a.name)
    print(f"review: forgot {d.name}")
    end_review(d)


def cmd_keys(_):
    print(f"# add to {helix.user_config_path()} to use the review keys outside review\n")
    print(helix.dump(helix.keymap("review")))


def print_current(st):
    h = st["hunks"][st["current"]]
    print(f"{h['file']}:{h['first']}")


def cmd_step(delta):
    def run(_):
        with locked(session_dir()) as st:
            step(st, delta)
        print_current(st)
    return run


def cmd_done(a):
    """Mark the hunk under the cursor done and print where the next open one is."""
    with locked(session_dir()) as st:
        h = hunk_at(st, a.file, a.line) if a.file and a.line else None
        done_and_next(st, h)
    print_current(st)


def cmd_done_section(_):
    with locked(session_dir()) as st:
        section_done(st)
    print_current(st)


def cmd_undo(a):
    with locked(session_dir()) as st:
        undo(st, hunk_at(st, a.file, a.line) if a.file and a.line else None)


def cmd_here(a):
    with locked(session_dir()) as st:
        h = hunk_at(st, a.file, a.line)
        if h is not None:
            st["current"] = h["id"]


def cmd_explain(a):
    """Take the editor selection on stdin and let claude explain it in the review pane; the arguments are a question about it."""
    d = session_dir()
    text = sys.stdin.read().strip("\n")
    question = " ".join(a.question).strip()
    with locked(d) as st:
        h = st["hunks"][st["current"]]
        file, line = "", ""
        if len(text.strip()) <= 1:
            # nothing selected: the question is about the current change
            if not question:
                return
            text, file, line = "\n".join(h["lines"]), h["file"], h["first"]
        st["ask_seq"] = st.get("ask_seq", 0) + 1
        answer = "" if claude.available() else "claude CLI not found; `review setup` says how to install it"
        st["ask"] = {"seq": st["ask_seq"], "file": file, "line": line, "text": text, "question": question, "answer": answer}
    if not answer:
        spawn("_ask", str(d))


def cmd_changes(_):
    """Print the whole checklist, for a quick look from the editor."""
    st = load(session_dir())
    done = set(st["done"])
    for g in st["groups"] or [{"title": "", "hunks": ordered(st)}]:
        if g["title"]:
            print(g["title"])
        for i in g["hunks"]:
            h = st["hunks"][i]
            mark = "x" if i in done else (">" if i == st["current"] else " ")
            print(f" {mark} {h.get('note') or h['func']}  ({Path(h['file']).name}:{h['first']})")


def cmd_show_keys(_):
    with locked(session_dir()) as st:
        st["help"] = not st.get("help")


def cmd_scroll(key):
    """Scroll the review pane from helix by sending the pane its own scroll key."""
    return lambda _: tmux.send_to_pane(session_dir(), key)


def cmd_chat(_):
    tmux.go(session_dir(), "chat")


def cmd_go(a):
    tmux.go(session_dir(a.name), a.where)


def parser():
    p = argparse.ArgumentParser(prog="review", description="Walk a git branch in helix, one change at a time.",
                                epilog="inside helix: space r ? shows the keys")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    def add(name, fn, help=None, **kw):
        # a command without help stays out of --help
        sp = sub.add_parser(name, **({"help": help} if help else {}), **kw)
        sp.set_defaults(fn=fn)
        return sp

    s = add("start", cmd_start, "open a review of this branch, or continue the saved one")
    s.add_argument("base", nargs="?", help="where the change starts (default: merge-base with origin)")
    s.add_argument("tip", nargs="?", help="what to review (default: HEAD plus uncommitted changes)")
    s.add_argument("--fresh", action="store_true", help="drop the saved progress and start over")
    s.add_argument("--no-claude", action="store_true", help="file order, no explanations")
    s = add("pr", cmd_pr, "review a GitHub pull request without checking it out")
    s.add_argument("pr", help="number or URL")
    s.add_argument("--fresh", action="store_true")
    s.add_argument("--no-claude", action="store_true")
    for name, fn, h in (("end", cmd_end, "close the review, progress stays (also when you quit helix)"),
                        ("forget", cmd_forget, "delete the saved progress"),
                        ("attach", cmd_attach, "go back to an open review")):
        add(name, fn, h).add_argument("name", nargs="?")
    add("notes", cmd_notes, "print the notes and edits as markdown").add_argument("name", nargs="?")
    add("apply", cmd_apply, "put the edits you made during the review into your checkout").add_argument("name", nargs="?")
    s = add("submit", cmd_submit, "post the notes and edits to the GitHub pull request")
    s.add_argument("name", nargs="?")
    s.add_argument("--approve", action="store_true")
    s.add_argument("--request-changes", action="store_true")
    add("list", cmd_list, "saved reviews")
    add("setup", lambda _: sys.exit(setup.run()), "check and install what review needs")
    add("keys", cmd_keys, "print the helix keys, to put them in your own helix config")

    # called by the helix keys and tmux
    add("next", cmd_step(1))
    add("prev", cmd_step(-1))
    for name, fn in (("done", cmd_done), ("undo", cmd_undo), ("here", cmd_here)):
        s = add(name, fn)
        s.add_argument("file", nargs="?")
        s.add_argument("line", nargs="?", type=int)
    add("done-section", cmd_done_section)
    s = add("note", cmd_note)
    s.add_argument("file")
    s.add_argument("line", type=int)
    s.add_argument("body", nargs="*")
    add("unnote", cmd_unnote)
    add("explain", cmd_explain).add_argument("question", nargs="*")
    add("changes", cmd_changes)
    add("show-keys", cmd_show_keys)
    add("scroll-down", cmd_scroll("J"))
    add("scroll-up", cmd_scroll("K"))
    add("chat", cmd_chat)
    s = add("go", cmd_go)
    s.add_argument("where", choices=("code", "panel", "chat"))
    s.add_argument("name", nargs="?")
    add("panel", lambda _: panel.run(session_dir()))
    add("_order", lambda a: claude.order(Path(a.dir))).add_argument("dir")
    add("_ask", lambda a: claude.answer(Path(a.dir))).add_argument("dir")
    return p


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    if not getattr(a, "fn", None):
        p.print_help()
        return
    a.fn(a)
