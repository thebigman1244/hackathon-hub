from task import first_ready

rows = [{"id": "a", "status": "ready"}, {"id": "b", "status": "blocked"}, {"id": "c", "status": "ready"}]
assert first_ready(rows, 0) == "a"
assert first_ready(rows, 1) == "c"
assert first_ready(rows, 2) == "c"
assert first_ready(rows, 3) is None
assert first_ready([], 0) is None
assert [row["id"] for row in rows] == ["a", "b", "c"]
print("dispatch acceptance passed")
