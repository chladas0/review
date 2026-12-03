import re
import shutil
import subprocess
import tomllib

from review import config
from review.util import die


def binary():
    """helix's executable: hx on most systems, helix on Arch."""
    return shutil.which("hx") or shutil.which("helix")


def keymap(review):
    """The `space r` keys; review is the shell command that runs review."""
    r = review.replace(" ", "<space>")
    normal = {
        "d": f":open %sh{{{review} done}}",
        "D": f":open %sh{{{review} done-section}}",
        "n": f":open %sh{{{review} next}}",
        "p": f":open %sh{{{review} prev}}",
        "u": f":noop %sh{{{review} undo}}",
        ".": f":noop %sh{{{review} here %{{buffer_name}} %{{cursor_line}}}}",
        "e": f":pipe-to {review} explain",
        "E": f"@:pipe-to<space>{r}<space>explain<space>",
        "j": f":noop %sh{{{review} scroll-down}}",
        "k": f":noop %sh{{{review} scroll-up}}",
        "l": f":sh {review} changes",
        "m": f"@:pipe-to<space>{r}<space>note<space>%{{buffer_name}}<space>%{{cursor_line}}<space>",
        "M": f":noop %sh{{{review} unnote}}",
        "c": f":noop %sh{{{review} chat}}",
        "?": f":noop %sh{{{review} show-keys}}",
    }
    select = {
        "e": [f":pipe-to {review} explain", "normal_mode"],
        "E": f"@:pipe-to<space>{r}<space>explain<space>",
        "m": f"@:pipe-to<space>{r}<space>note<space>%{{buffer_name}}<space>%{{cursor_line}}<space>",
    }
    return {"keys": {"normal": {"space": {"r": normal}}, "select": {"space": {"r": select}}}}


def merge(base, extra):
    """Deep-merge extra into a copy of base; a table in extra replaces a plain value in base."""
    out = dict(base)
    for k, v in extra.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def toml_key(k):
    """A TOML key, quoted when it is not bare.

    @example toml_key("C-space")  # Returns: "C-space"
    @example toml_key(".")  # Returns: '"."'
    """
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else toml_value(k)


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{toml_key(k)} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise TypeError(f"cannot write {type(v).__name__} to TOML")


def dump(data, prefix=()):
    """Write a dict as TOML, plain values first, then one [table] per nested dict."""
    lines = [f"{toml_key(k)} = {toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for k, v in data.items():
        if isinstance(v, dict):
            path = (*prefix, k)
            sub = dump(v, path)
            if any(not isinstance(x, dict) for x in v.values()) or not v:
                lines += ["", "[" + ".".join(toml_key(p) for p in path) + "]"]
            lines += [sub] if sub else []
    return "\n".join(lines).strip("\n")


def user_config_path():
    return config.config_home() / "helix" / "config.toml"


def write_config(path, review):
    """The helix config of a review: the user's own, with the review keys and a theme."""
    user, src = {}, user_config_path()
    if src.is_file():
        try:
            user = tomllib.loads(src.read_text())
        except tomllib.TOMLDecodeError as e:
            die(f"{src}: {e}")
    merged = merge(user, keymap(review))
    # a cut-off line can hide a change, so long lines wrap unless the user chose otherwise
    editor = merged.setdefault("editor", {})
    if "soft-wrap" not in editor:
        editor["soft-wrap"] = {"enable": True}
    theme = config.get().helix_theme
    if theme:
        merged["theme"] = theme
    elif "theme" not in user:
        merged["theme"] = "ayu_dark"
    path.write_text(dump(merged) + "\n")


def version(exe=None):
    """helix's version as (year, month), or None."""
    exe = exe or binary()
    if not exe:
        return None
    out = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout
    m = re.search(r"(\d+)\.(\d+)", out)
    return (int(m[1]), int(m[2])) if m else None

