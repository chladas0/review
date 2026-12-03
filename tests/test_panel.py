import re

import pytest

from review import panel
from review.diff import parse_diff
from test_diff import DIFF


def state(**kw):
    hs = parse_diff(DIFF)
    hs[0]["note"] = "renames two to TWO in a rather long note that has to wrap somewhere"
    hs[0]["explain"] = "A long explanation. " * 20
    st = {"name": "jc/some-branch-with-a-long-name", "hunks": hs, "done": [1], "current": 0, "claude": "done",
          "notes": [{"file": "a.py", "line": 2, "end": 3, "text": "TWO", "body": "a long note " * 12, "hunk": 0}],
          "groups": [{"title": "Core change", "hunks": [0, 1]}, {"title": "Files", "hunks": [2, 3]}]}
    return {**st, **kw}


def width_of(row):
    return len(re.sub(r"\x1b\[[0-9;]*m", "", row))


@pytest.mark.parametrize("width", [40, 80, 120])
@pytest.mark.parametrize("extra", [{}, {"help": True}, {"claude": "running", "groups": []}, {"done": [0, 1, 2, 3]},
                                   {"current": 3}, {"ask": {"file": "a.py", "line": 2, "text": "x = 1\n" * 9, "question": "why?", "answer": "because"}}])
@pytest.mark.parametrize("focused", [False, True])
def test_render_focus_fits(width, extra, focused):
    rows = panel.render_focus(state(**extra), width, 40, focused)
    assert len(rows) == 40
    assert max(width_of(r) for r in rows) <= width


def test_key_bar_shrinks():
    assert "explain" in panel.key_bar(80)
    narrow = panel.key_bar(30)
    assert width_of(narrow) <= 30 and "keys" in narrow


def test_words_keeps_punctuation_with_code():
    assert panel.words("calls `f`, then") == [[("calls", False)], [("f", True), (",", False)], [("then", False)]]


def test_prose_wraps_on_plain_width():
    rows = panel.prose("use `TokenBucket.take` here and `RateLimiter` there", 20)
    assert [re.sub(r"\x1b\[[0-9;]*m", "", r) for r in rows] == [" use", " TokenBucket.take", " here and", " RateLimiter there"]


def test_rows_map_to_changes():
    st = state(current=2)
    panel.render_focus(st, 80, 40)
    assert panel.ROW_HUNK == {1: 0, 3: 2, 4: 3}


def test_new_and_deleted_files_are_marked():
    rows = panel.render_focus(state(current=2), 80, 40)
    assert any("new file" in r for r in rows)
    rows = panel.render_focus(state(current=3), 80, 40)
    assert any("deleted file" in r for r in rows)


def test_scroll_stops_at_the_end():
    st = state()
    panel.render_focus(st, 60, 30, scroll=0)
    end = panel.VIEW["max"]
    assert end > 0
    at_end = panel.render_focus(st, 60, 30, scroll=end)
    assert panel.render_focus(st, 60, 30, scroll=end + 50) == at_end


def test_wheel_and_keys_scroll(tmp_path):
    assert panel.handle_input(tmp_path, b"\x1b[<65;3;4M\x1b[<65;3;4M") == (None, 6)
    assert panel.handle_input(tmp_path, b"K") == (None, -8)
    assert panel.handle_input(tmp_path, b"\x1b[I") == (True, 0)
