from review.diff import parse_diff, resume

DIFF = """\
diff --git a/a.py b/a.py
index 1..2 100644
--- a/a.py
+++ b/a.py
@@ -1,4 +1,4 @@ def f():
 one
-two
+TWO
 three
 four
@@ -10,2 +10,3 @@
 ten
+eleven
 twelve
diff --git a/new.txt b/new.txt
new file mode 100644
--- /dev/null
+++ b/new.txt
@@ -0,0 +1,2 @@
+hello
+world
\\ No newline at end of file
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
--- a/gone.txt
+++ /dev/null
@@ -1,2 +0,0 @@
-bye
-now
diff --git a/img.png b/img.png
Binary files a/img.png and b/img.png differ
"""


def test_parse_diff_hunks():
    hs = parse_diff(DIFF)
    assert [(h["file"], h["start"], h["first"], h["add"], h["rm"]) for h in hs] == [
        ("a.py", 1, 2, 1, 1),
        ("a.py", 10, 11, 1, 0),
        ("new.txt", 1, 1, 2, 0),
        ("gone.txt", 0, 1, 0, 2),
    ]
    assert hs[0]["func"] == "def f():"
    assert [h["id"] for h in hs] == [0, 1, 2, 3]


def test_resume_same_diff_keeps_everything():
    hs = parse_diff(DIFF)
    old = {"hunks": hs, "groups": [{"title": "x", "hunks": [3, 2, 1, 0]}], "done": [1], "current": 2, "claude": "done"}
    st = {"hunks": parse_diff(DIFF), "groups": [], "done": [], "current": 0, "claude": "running"}
    assert resume(st, old) == "continuing, 1/4 done"
    assert (st["groups"], st["done"], st["current"], st["claude"]) == (old["groups"], [1], 2, "done")


def test_resume_changed_diff_keeps_unmoved_done():
    old = {"hunks": parse_diff(DIFF), "done": [0, 2]}
    st = {"hunks": parse_diff(DIFF.replace("+TWO", "+Two")), "done": [], "claude": "running"}
    assert resume(st, old) == "the branch changed, 1/4 changes kept as done"
    assert st["done"] == [2]
    assert st["claude"] == "running"
