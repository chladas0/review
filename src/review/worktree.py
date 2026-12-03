import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from review.util import git

SKIP_IGNORED = {".cache", ".claude", "compile_commands.json", "__pycache__", ".pytest_cache", ".git"}
FIXES = "fixes.patch"
PATH_FLAGS = ("-I", "-isystem", "-iquote", "-idirafter", "-include", "-imacros")


def create(top, d, base, tip):
    """The worktree of a review: HEAD at base, files at tip, so helix diffs every change against base.

    New files are empty in HEAD, so helix marks every line of them as added.
    """
    wt = d / "wt"
    git("worktree", "add", "--force", "--detach", str(wt), base_with_new_files(top, base, tip), cwd=top)
    git("restore", f"--source={tip}", "--worktree", "--", ":/", cwd=wt)
    link_ignored(Path(top), wt)
    link_compile_commands(Path(top), wt, d)
    fixes = d / FIXES
    if fixes.is_file() and fixes.stat().st_size:
        if subprocess.run(["git", "apply", "--whitespace=nowarn", str(fixes)], cwd=wt, capture_output=True).returncode:
            print(f"review: your earlier edits no longer apply; they are in {fixes}", flush=True)
        else:
            print("review: your earlier edits are back in place", flush=True)
    return wt


def base_with_new_files(top, base, tip):
    """A commit of base plus an empty file for every file tip adds."""
    added = [p for p in git("diff", "--name-only", "-z", "--diff-filter=A", base, tip, cwd=top).split("\0") if p]
    if not added:
        return base
    empty = git("hash-object", "-w", "--stdin", cwd=top).strip()
    gitdir = git("rev-parse", "--absolute-git-dir", cwd=top).strip()
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(gitdir) / f"review-index-{os.getpid()}"))
    try:
        run = lambda *a, **kw: subprocess.run(["git", *a], cwd=top, env=env, check=True, capture_output=True, text=True, **kw).stdout.strip()
        run("read-tree", base)
        run("update-index", "--add", "-z", "--index-info", input="".join(f"100644 {empty}\t{p}\0" for p in added))
        return run("commit-tree", run("write-tree"), "-p", base, "-m", "review: base with empty new files")
    finally:
        Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)


def edits(d, tip):
    """What the user changed in the worktree, as a patch against tip."""
    wt = d / "wt"
    if not wt.is_dir():
        return ""
    gitdir = git("rev-parse", "--absolute-git-dir", cwd=wt).strip()
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(gitdir) / f"review-edits-{os.getpid()}"))
    try:
        run = lambda *a: subprocess.run(["git", *a], cwd=wt, env=env, check=True, capture_output=True, text=True).stdout
        run("read-tree", tip)
        run("add", "-A", "--", ":/", *(f":!{p}" for p in symlinked(wt)))
        return run("diff", "--cached", "--binary", tip)
    finally:
        Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)


def symlinked(wt):
    """The untracked symlinks in the worktree: the ignored files link_ignored put there."""
    out = git("ls-files", "-o", "--exclude-standard", "--directory", cwd=wt, check=False)
    return [p.rstrip("/") for p in out.splitlines() if (wt / p.rstrip("/")).is_symlink()]


def remove(repo, d, forget, tip=None):
    """Remove the worktree; unless forget, the user's edits stay in fixes.patch."""
    if not forget and tip and (d / "wt").is_dir():
        try:
            patch = edits(d, tip)
        except subprocess.CalledProcessError:
            patch = ""
        (d / FIXES).write_text(patch)
    if repo:
        git("worktree", "remove", "--force", str(d / "wt"), cwd=repo, check=False)
    if forget:
        shutil.rmtree(d, ignore_errors=True)
    else:
        shutil.rmtree(d / "wt", ignore_errors=True)
        (d / "compile_commands.json").unlink(missing_ok=True)
    # the ask window's sessions belong to a directory that no longer exists
    shutil.rmtree(Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(d / "wt")), ignore_errors=True)


def link_ignored(top, wt):
    """Symlink what the checkout has but git ignores (vendor/, .venv/, local configs, build output).

    Language servers and linters need those, and being ignored they can neither show up in the
    worktree's status nor be committed from it.
    """
    out = git("ls-files", "-o", "-i", "--exclude-standard", "--directory", cwd=top, check=False)
    for rel in out.split("\n"):
        rel = rel.rstrip("/")
        if not rel or SKIP_IGNORED & set(Path(rel).parts) or rel.endswith(".pyc"):
            continue
        dst = wt / rel
        if dst.exists() or dst.is_symlink() or not dst.parent.is_dir():
            continue
        try:
            dst.symlink_to(top / rel)
        except OSError:
            continue


def link_compile_commands(top, wt, d):
    """Let clangd work in the worktree: one compile_commands.json next to it, outside the tree.

    clangd looks in every parent directory of a source file, so the file never sits in the worktree.
    Every path moves to the worktree, so sources and headers are the reviewed version; a path the
    worktree lacks (generated headers of the built checkout) keeps pointing at the checkout.
    """
    top_s, wt_s = str(top), str(wt)

    def moved(path):
        return wt_s + path[len(top_s):] if path == top_s or path.startswith(top_s + "/") else path

    def fix(path, old_dir):
        """Where a path flag points now: the worktree first, then the checkout for what only it has.

        A directory that exists in both keeps the checkout as a second entry, because generated
        headers live there untracked.
        """
        absolute = path if os.path.isabs(path) else os.path.normpath(os.path.join(old_dir, path))
        new = moved(absolute)
        if new == absolute or not os.path.exists(new):
            return [absolute]
        return [new, absolute] if os.path.isdir(new) else [new]

    # generated headers are untracked, so the worktree lacks them: their directories go last on the include path
    untracked = git("ls-files", "-o", "--", "*.h", "*.hpp", "*.hh", cwd=top, check=False).split("\n")
    extra = sorted({str(top / Path(f).parent) for f in untracked if f})[:64]

    merged = []
    for src in [top / "compile_commands.json", *sorted(top.glob("*/compile_commands.json"))]:
        if not src.is_file():
            continue
        try:
            entries = json.loads(src.read_text())
        except (OSError, ValueError):
            continue
        for e in entries:
            old_dir = e.get("directory", top_s)
            args = e.pop("arguments", None) or shlex.split(e.pop("command", ""))
            out, k = [], 0
            while k < len(args):
                a = args[k]
                flag = next((f for f in PATH_FLAGS if a.startswith(f)), None)
                if a in PATH_FLAGS and k + 1 < len(args):
                    for path in fix(args[k + 1], old_dir):
                        out += [a, path]
                    k += 2
                    continue
                if flag and len(a) > len(flag):
                    out += [flag + path for path in fix(a[len(flag):], old_dir)]
                else:
                    out.append(a)
                k += 1
            e["arguments"] = out + [x for dir_ in extra for x in ("-I", dir_)]
            e["directory"] = moved(old_dir) if os.path.isdir(moved(old_dir)) else old_dir
            if "file" in e:
                f = e["file"] if os.path.isabs(e["file"]) else os.path.normpath(os.path.join(old_dir, e["file"]))
                e["file"] = moved(f)
            e.pop("output", None)
        merged += entries
    if merged:
        (d / "compile_commands.json").write_text(json.dumps(merged))


def code_width(hunks, wt):
    """Columns helix needs for the changed files: their 95th percentile line length plus the gutter."""
    lengths = []
    for f in {h["file"] for h in hunks}:
        try:
            lengths += [len(l.rstrip("\n").expandtabs(4)) for l in open(wt / f, errors="replace")]
        except OSError:
            continue
    lengths = sorted(n for n in lengths if n)
    need = lengths[int(len(lengths) * 0.95)] if lengths else 80
    return max(96, min(need, 150) + 12)
