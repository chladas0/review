from review import notes
from review.diff import parse_diff

REVIEWED = """\
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1,3 +1,5 @@
 import os
+import math
+
 def f():
     return 1
"""

EDITS = """\
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -2,2 +2,2 @@
-import math
+import math  # for ceil
 
@@ -40,1 +40,1 @@
-x = 1
+x = 2
"""


def state():
    return {"name": "feature", "tip": "abc", "hunks": parse_diff(REVIEWED), "current": 0, "notes": [],
            "pr": {"number": 7, "url": "https://github.com/o/r/pull/7"}}


def test_add_and_drop():
    st = state()
    notes.add(st, "app.py", 2, 3, "import math\n", "why math?")
    notes.add(st, "other.py", 9, 9, "y", "unrelated")
    assert st["notes"][0] | {} == {"file": "app.py", "line": 2, "end": 3, "text": "import math\n", "body": "why math?", "hunk": 0}
    assert st["notes"][1]["hunk"] is None
    assert notes.drop_last(st) and len(st["notes"]) == 1


def test_where():
    assert notes.where({"file": "a.py", "line": 3, "end": 5}) == "a.py:3-5"
    assert notes.where({"file": "a.py", "line": 3}) == "a.py:3"


def test_markdown_has_notes_and_edits():
    st = state()
    notes.add(st, "app.py", 2, 2, "import math", "why math?")
    md = notes.markdown(st, EDITS)
    assert "**app.py:2**" in md and "```py\nimport math\n```" in md and "why math?" in md
    assert "```diff" in md and "+x = 2" in md


def test_review_payload_splits_inside_and_outside_the_diff():
    st = state()
    notes.add(st, "app.py", 2, 3, "import math\n", "why math?")
    notes.add(st, "app.py", 30, 30, "z", "far away")
    p = notes.review_payload(st, EDITS)
    assert p["commit_id"] == "abc"
    assert p["comments"][0] == {"path": "app.py", "line": 3, "side": "RIGHT", "body": "why math?", "start_line": 2, "start_side": "RIGHT"}
    assert p["comments"][1] == {"path": "app.py", "line": 2, "side": "RIGHT", "body": "```suggestion\nimport math  # for ceil\n```"}
    assert len(p["comments"]) == 2
    assert "far away" in p["body"] and "+x = 2" in p["body"]


def test_suggestion_of_a_pure_insertion_keeps_its_context():
    patch = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -2,1 +2,2 @@\n import math\n+import sys\n"
    comments, rest = notes.suggestions(patch, parse_diff(REVIEWED))
    assert comments == [{"path": "app.py", "line": 2, "side": "RIGHT", "body": "```suggestion\nimport math\nimport sys\n```"}]
