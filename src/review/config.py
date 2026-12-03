import os
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from review.util import die

# ayu dark, matching helix's ayu_dark
DEFAULT_COLORS = {
    "fg": "#bfbdb6", "dim": "#707784", "mute": "#989ea8",
    "acc": "#e6b450", "add": "#aad94c", "del": "#f07178",
    "blue": "#59c2ff", "purple": "#d2a6ff", "note": "#95e6cb",
    "line": "#5c6370", "title": "#e6e1cf", "add_bg": "#18281a", "del_bg": "#30161a", "cur_bg": "#1c212a",
}


@dataclass
class Config:
    language: str = "English"
    model: str = "sonnet"
    claude: bool = True
    helix_theme: str = ""
    pane_width: int = 0
    colors: dict = field(default_factory=lambda: dict(DEFAULT_COLORS))


def config_home():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def config_path():
    return config_home() / "review" / "config.toml"


def hex_rgb(s):
    """Turn "#rrggbb" into an RGB tuple.

    @example hex_rgb("#e6b450")  # Returns: (230, 180, 80)
    """
    s = s.lstrip("#")
    return tuple(int(s[k:k + 2], 16) for k in (0, 2, 4))


def load(path=None):
    path = path or config_path()
    raw = {}
    if path.is_file():
        try:
            with open(path, "rb") as f:
                raw = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            die(f"{path}: {e}")
    cfg = Config()
    for k in ("language", "model", "helix_theme"):
        if isinstance(raw.get(k), str):
            setattr(cfg, k, raw[k])
    if isinstance(raw.get("pane_width"), int):
        cfg.pane_width = raw["pane_width"]
    if isinstance(raw.get("claude"), bool):
        cfg.claude = raw["claude"]
    for k, v in (raw.get("colors") or {}).items():
        if k in cfg.colors and isinstance(v, str):
            try:
                hex_rgb(v)
                cfg.colors[k] = v
            except ValueError:
                pass
    cfg.language = os.environ.get("REVIEW_LANG") or cfg.language
    cfg.model = os.environ.get("REVIEW_CLAUDE_MODEL") or cfg.model
    return cfg


@cache
def get():
    return load()
