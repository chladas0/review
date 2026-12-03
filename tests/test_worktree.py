import json
import subprocess

from review import worktree
from review.diff import diff_hunks, snapshot_working_tree


def sh(*args, cwd):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def repo(tmp_path):
    top = tmp_path / "repo"
    top.mkdir()
    sh("git", "init", "-q", "-b", "main", cwd=top)
    sh("git", "config", "user.email", "t@t", cwd=top)
    sh("git", "config", "user.name", "t", cwd=top)
    (top / "a.c").write_text("int a;\n")
    (top / ".gitignore").write_text("build/\n")
    sh("git", "add", "-A", cwd=top)
    sh("git", "commit", "-qm", "base", cwd=top)
    return top


def test_create_worktree_with_uncommitted_changes(tmp_path):
    top = repo(tmp_path)
    base = sh("git", "rev-parse", "HEAD", cwd=top)
    (top / "a.c").write_text("int a;\nint b;\n")
    (top / "new.c").write_text("int c;\n")
    (top / "build").mkdir()
    tip = snapshot_working_tree(top, base)
    assert sh("git", "status", "--porcelain", cwd=top)  # the checkout is untouched
    hunks = diff_hunks(base, tip, cwd=top)
    assert [(h["file"], h["add"]) for h in hunks] == [("a.c", 1), ("new.c", 1)]
    d = tmp_path / "review"
    d.mkdir()
    wt = worktree.create(top, d, base, tip)
    assert (wt / "a.c").read_text() == "int a;\nint b;\n"
    assert sh("git", "rev-parse", "HEAD^", cwd=wt) == base
    assert sh("git", "show", "HEAD:new.c", cwd=wt) == ""  # helix marks every line of a new file as added
    assert (wt / "build").is_symlink()

    (wt / "a.c").write_text("int a;\nint bb;\n")
    (wt / "extra.c").write_text("int x;\n")
    patch = worktree.edits(d, tip)
    assert "+int bb;" in patch and "extra.c" in patch and "build" not in patch

    worktree.remove(str(top), d, forget=False, tip=tip)
    assert not wt.exists() and (d / worktree.FIXES).read_text() == patch
    worktree.create(top, d, base, tip)
    assert (wt / "a.c").read_text() == "int a;\nint bb;\n"  # the edits come back
    worktree.remove(str(top), d, forget=True)
    assert not d.exists()


def test_link_compile_commands_moves_paths(tmp_path):
    top = repo(tmp_path)
    wt = tmp_path / "wt"
    (wt / "inc").mkdir(parents=True)
    (top / "inc").mkdir()
    (top / "compile_commands.json").write_text(json.dumps([
        {"directory": str(top), "command": f"cc -Iinc -I {top}/gen -isystem /usr/include -c a.c", "file": "a.c", "output": "a.o"},
    ]))
    d = tmp_path / "d"
    d.mkdir()
    worktree.link_compile_commands(top, wt, d)
    [e] = json.loads((d / "compile_commands.json").read_text())
    assert e["arguments"] == ["cc", f"-I{wt}/inc", f"-I{top}/inc", "-I", f"{top}/gen", "-isystem", "/usr/include", "-c", "a.c"]
    assert e["file"] == f"{wt}/a.c"
    assert e["directory"] == str(wt)
    assert "output" not in e
