import tomllib

from review import helix


def test_toml_key():
    assert helix.toml_key("C-space") == "C-space"
    assert helix.toml_key(".") == '"."'


def test_keymap_round_trips_through_toml():
    km = helix.keymap("/usr/bin/python3 -m review")
    assert tomllib.loads(helix.dump(km)) == km
    assert km["keys"]["normal"]["space"]["r"]["E"] == "@:pipe-to<space>/usr/bin/python3<space>-m<space>review<space>explain<space>"


def user_config(tmp_path, text):
    p = tmp_path / "config" / "helix" / "config.toml"
    p.parent.mkdir(parents=True)
    p.write_text(text)


def test_write_config_keeps_user_config_and_overrides_space_r(tmp_path):
    user_config(tmp_path, 'theme = "gruvbox"\n[editor]\nline-number = "relative"\n'
                          '[keys.normal]\n";" = "command_mode"\n[keys.normal.space]\nk = "hover"\n'
                          '[keys.normal.space.r]\nq = "old"\nn = "old"\n')
    out = tmp_path / "hx.toml"
    helix.write_config(out, "review")
    cfg = tomllib.loads(out.read_text())
    assert cfg["theme"] == "gruvbox"
    assert cfg["editor"]["line-number"] == "relative"
    assert cfg["keys"]["normal"][";"] == "command_mode"
    assert cfg["keys"]["normal"]["space"]["k"] == "hover"
    assert cfg["keys"]["normal"]["space"]["r"]["n"] == ":open %sh{review next}"
    assert cfg["keys"]["normal"]["space"]["r"]["q"] == "old"


def test_write_config_without_user_config_sets_a_theme(tmp_path):
    out = tmp_path / "hx.toml"
    helix.write_config(out, "review")
    assert tomllib.loads(out.read_text())["theme"] == "ayu_dark"



def test_write_config_wraps_long_lines_unless_the_user_chose(tmp_path):
    out = tmp_path / "hx.toml"
    helix.write_config(out, "review")
    assert tomllib.loads(out.read_text())["editor"]["soft-wrap"] == {"enable": True}
    user_config(tmp_path, "[editor.soft-wrap]\nenable = false\n")
    helix.write_config(out, "review")
    assert tomllib.loads(out.read_text())["editor"]["soft-wrap"] == {"enable": False}
