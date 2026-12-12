from copy import deepcopy

from task import unread_for

rows = [
    {"id": "b", "recipient": "nicholas", "acknowledged": False},
    {"id": "c", "recipient": "nicholas", "acknowledged": True},
    {"id": "d", "recipient": "bryce", "acknowledged": False},
    {"id": "a", "recipient": "nicholas", "acknowledged": False},
]
original = deepcopy(rows)
assert unread_for(rows, "nicholas") == ["b", "a"]
assert unread_for(rows, "bryce") == ["d"]
assert unread_for(rows, "vihaan") == []
assert unread_for([], "nicholas") == []
assert original == rows
print("inbox acceptance passed")
