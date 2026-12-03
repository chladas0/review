from review.claude import apply_order


def test_apply_order_drops_unknown_and_duplicate_ids_and_keeps_the_rest():
    st = {"hunks": [{"id": i} for i in range(4)]}
    data = {"groups": [
        {"title": "Core", "hunks": [{"id": 2, "note": "adds `x`", "explain": "e"}, {"id": 2}, {"id": 9}]},
        {"title": "Empty", "hunks": [{"id": 99}]},
        {"title": "Tests", "hunks": [{"id": 0, "note": "n"}]},
    ]}
    apply_order(st, data)
    assert st["groups"] == [{"title": "Core", "hunks": [2]}, {"title": "Tests", "hunks": [0]}, {"title": "Other", "hunks": [1, 3]}]
    assert st["hunks"][2]["note"] == "adds x"
    assert st["claude"] == "done"
