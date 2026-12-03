from review.state import hunk_at, ordered, slug_for, step


def hunk(i, file, start, n):
    return {"id": i, "file": file, "start": start, "len": n, "first": start}


ST = {"hunks": [hunk(0, "a", 1, 5), hunk(1, "a", 40, 3), hunk(2, "b", 1, 1)], "groups": [], "done": [], "current": 0}


def test_slug_for():
    assert slug_for("/src/nginx", "jc/fix cache") == "nginx-jc-fix-cache"


def test_hunk_at_covers_and_nearest():
    assert hunk_at(ST, "a", 3)["id"] == 0
    assert hunk_at(ST, "a", 30)["id"] == 1
    assert hunk_at(ST, "c", 1) is None


def test_ordered_uses_groups():
    st = dict(ST, groups=[{"title": "x", "hunks": [2, 0]}, {"title": "y", "hunks": [1]}])
    assert ordered(st) == [2, 0, 1]


def test_step_skips_done_and_wraps():
    st = dict(ST, done=[1], current=0, ask={"seq": 1})
    step(st, 1)
    assert st["current"] == 2 and "ask" not in st
    step(st, 1)
    assert st["current"] == 0


def test_step_all_done_still_moves():
    st = dict(ST, done=[0, 1, 2], current=0)
    step(st, -1)
    assert st["current"] == 2


def test_pane_width():
    from review.tmux import pane_width
    assert pane_width(150, 162) == 52
    assert pane_width(300, 162) == 100
    assert pane_width(220, 120) == 83
    assert pane_width(150, 162, 70) == 70
