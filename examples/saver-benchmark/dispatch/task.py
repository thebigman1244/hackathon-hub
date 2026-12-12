def first_ready(tasks, cursor):
    """Return the first ready task at or after the cursor."""
    for index in range(cursor + 1, len(tasks)):
        task = tasks[index]
        if task["status"] == "ready":
            return task["id"]
    return None
