import platform
import re
import shutil
import subprocess
from dataclasses import dataclass

from review import helix, tmux

CLAUDE_INSTALL = "curl -fsSL https://claude.ai/install.sh | bash"


@dataclass
class Tool:
    name: str
    brew: str
    need: tuple | None
    required: bool
    found: str | None = None
    version: tuple | None = None

    @property
    def ok(self):
        return bool(self.found) and (self.need is None or (self.version is not None and self.version >= self.need))


def git_version():
    if not shutil.which("git"):
        return None
    m = re.search(r"(\d+)\.(\d+)", subprocess.run(["git", "--version"], capture_output=True, text=True).stdout)
    return (int(m[1]), int(m[2])) if m else None


def check():
    tools = [
        Tool("git", "git", (2, 25), True, shutil.which("git"), git_version()),
        Tool("tmux", "tmux", (3, 2), True, shutil.which("tmux"), tmux.version()),
        Tool("helix", "helix", (25, 1), True, helix.binary(), helix.version()),
        Tool("claude", "", None, False, shutil.which("claude")),
    ]
    return tools


def missing_required():
    return [t for t in check() if t.required and not t.ok]


def show(t):
    v = ".".join(map(str, t.version)) if t.version else ""
    if t.ok:
        state = "\x1b[32mok\x1b[0m"
    elif t.found:
        state = f"\x1b[33mtoo old, needs {'.'.join(map(str, t.need))}\x1b[0m"
    else:
        state = "\x1b[31mmissing\x1b[0m" + ("" if t.required else " (optional: no ordering or explanations)")
    print(f"  {t.name:<8} {v:<8} {state}")


def ask(question):
    try:
        return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
    except EOFError:
        return False


def run():
    mac = platform.system() == "Darwin"
    brew = shutil.which("brew")
    tools = check()
    print("review needs:\n")
    for t in tools:
        show(t)
    print()
    for t in tools:
        if t.ok:
            continue
        if t.name == "claude":
            print(f"claude: install it with\n  {CLAUDE_INSTALL}\nthen run `claude` once to sign in.\n")
            continue
        verb = "upgrade" if t.found else "install"
        if mac and brew:
            if ask(f"{verb} {t.name} with brew?"):
                subprocess.run(["brew", verb, t.brew])
        elif mac:
            print(f"{t.name}: install Homebrew (https://brew.sh), then `brew {verb} {t.brew}`")
        else:
            print(f"{t.name}: {verb} it with your package manager (the package is usually `{t.brew}`)")
    if any(not t.ok and t.required for t in check()):
        print("\nsome tools are still missing; run `review setup` again when they are installed")
        return 1
    print("helix reads code with language servers; `hx --health` shows which ones you have.")
    if mac:
        print("For the alt-1/2/3 keys turn on Option as Meta:\n"
              "  Terminal.app: Settings > Profiles > Keyboard > Use Option as Meta key\n"
              "  iTerm2: Settings > Profiles > Keys > Left Option key: Esc+\n"
              "F1 and F3 work without it (fn-F1 on a Mac keyboard).")
    print("\nall set: run `review start` in a git repository on a branch.")
    return 0
