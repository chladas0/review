import shlex
import shutil
import subprocess
import sys


def git(*args, cwd=None, check=True, input=""):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True, input=input).stdout


def tmux_out(*args):
    return subprocess.run(["tmux", *args], capture_output=True, text=True).stdout.strip()


def die(msg):
    print(f"review: {msg}", file=sys.stderr)
    sys.exit(1)


def self_cmd(*args):
    """A shell command that runs review with this interpreter, whatever PATH holds.

    @example self_cmd("end", "my repo")  # Returns: "/usr/bin/python3 -m review end 'my repo'"
    """
    return " ".join(shlex.quote(a) for a in (sys.executable, "-m", "review", *args))


def short_cmd():
    """`review` when PATH runs this package, so helix menus stay readable; else the full command."""
    exe = shutil.which("review")
    try:
        if exe and "review.cli" in open(exe, errors="replace").read(2000):
            return "review"
    except OSError:
        pass
    return self_cmd()
