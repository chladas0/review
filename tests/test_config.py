from review import config


def write(tmp_path, text):
    p = tmp_path / "config" / "review" / "config.toml"
    p.parent.mkdir(parents=True)
    p.write_text(text)


def test_defaults():
    cfg = config.load()
    assert (cfg.language, cfg.model, cfg.claude) == ("English", "sonnet", True)
    assert cfg.colors["acc"] == "#e6b450"


def test_file_and_env(tmp_path, monkeypatch):
    write(tmp_path, 'language = "Czech"\nmodel = "opus"\nclaude = false\n[colors]\nacc = "#ff0000"\nfg = "nope"\nbogus = "#000000"\n')
    monkeypatch.setenv("REVIEW_CLAUDE_MODEL", "haiku")
    cfg = config.load()
    assert (cfg.language, cfg.model, cfg.claude) == ("Czech", "haiku", False)
    assert cfg.colors["acc"] == "#ff0000"
    assert cfg.colors["fg"] == config.DEFAULT_COLORS["fg"]
    assert "bogus" not in cfg.colors


def test_hex_rgb():
    assert config.hex_rgb("#e6b450") == (230, 180, 80)
