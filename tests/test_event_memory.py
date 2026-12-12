"""Isolated SQLite checks. Never call a native client or external provider."""

import json

import pytest

from hub import vault
from hub.coordination import bootstrap, create_project
from hub.models import ProjectCreate
from hub.store import HubError, Store, authenticate, emit, save


@pytest.fixture
def memory(tmp_path):
    store = Store(tmp_path / "isolated.sqlite3")
    store.initialize(demo=True)
    with store.transaction() as db:
        p, users = bootstrap(db, "Test session", "Bryce", 1)
        account = next(a for a in users if a["user_id"] == "bryce")
        human = authenticate(db, account["human"], "human")
        agent = authenticate(db, account["agent"], "agent")
        prior = create_project(db, "bryce", ProjectCreate(name="Past session"))
    return store, p["id"], prior["id"], human, agent


def test_checkpoint_provenance_dedup_and_scope(memory):
    store, pid, prior, who, agent = memory
    with store.transaction() as db:
        save(db, pid, "task", dict(id="task_1", title="Integrate list"))
        save(
            db,
            pid,
            "contract",
            dict(
                id="version_1",
                contract_id="interface_1",
                version=1,
                owner=who.agent_id,
                title="List contract",
                summary="Cursor is optional",
                fixture="private sample",
                sha256="a" * 64,
            ),
        )
        emit(db, pid, "contract.published", who.id, version_id="version_1")
        eid = db.execute("SELECT max(id) FROM events").fetchone()[0]
        vault.capture(db, pid, "contract.published", who.id, {"version_id": "version_1"}, eid)
        save(
            db,
            pid,
            "handoff",
            dict(
                id="handoff_1",
                task_id="task_1",
                task_revision=2,
                done="Tested a page",
                changed="List",
                blocked="None",
                need="Review",
                next="Check paging",
                commit="b" * 40,
                attempts="private reproduction",
            ),
        )
        emit(db, pid, "handoff.recorded", who.id, handoff_id="handoff_1")
        emit(
            db,
            pid,
            "event.release",
            who.id,
            revision="b" * 40,
            review_id="review_1",
            release_id="release_1",
            task_id="task_1",
            disposition="hold",
            note="Wait for review",
        )
        emit(db, pid, "event.exception", who.id, task_id="task_1", grant=False, reason="password hidden")
        vault.insert(db, prior, "Decisions", "Other event", "private", who.id, "task/task_1")
        for i in range(5):
            vault.insert(db, pid, "Decisions", f"Decision {i}", "Later", "bryce", "event/1")
        packet = vault.compact(db, pid, "task_1")
        assert len(packet) == 3 and "private" not in json.dumps(packet)
        assert any(x["revision"] == "b" * 40 and "hold" in x["excerpt"] for x in packet)
        assert any("Withdrawn" in x["excerpt"] and "omitted" in x["excerpt"] for x in packet)
        rows = db.execute(
            "SELECT * FROM vault_notes WHERE project_id=? AND category IN ('Contracts','Handoffs') ORDER BY rowid",
            (pid,),
        ).fetchall()
        assert len(rows) == 2
        assert rows[0]["source"] == f"contract/interface_1 v1 event/{eid}"
        assert "a" * 64 in rows[0]["body"] and "private" not in str([dict(r) for r in rows])
        assert rows[1]["revision"] == "b" * 40
    with pytest.raises(HubError, match="original author"):
        vault.record(
            store,
            who,
            pid,
            vault.Lesson(
                category="Handoffs",
                replaces=rows[1]["id"],
                title="Alternate",
                observations="Edit snapshot",
            ),
        )
    assert vault.export(store, pid)["written"] > 0
    assert len(list((store.path.parent / "DemoMemory" / "Contracts" / pid).glob("*.md"))) == 1


def test_briefing_reuse_constraints_and_sharing(memory):
    store, pid, prior, who, agent = memory
    for i in range(6):
        vault.record(
            store,
            who,
            prior,
            vault.Lesson(
                title=f"Paging {i}",
                category="ReusableComponents",
                observations="Page with a stable cursor",
                constraints="Check license first",
            ),
        )

    def briefing():
        return vault.lookup(store, agent, pid, query="Paging", scope="brief", limit=8)

    assert not briefing()["notes"]
    with store.transaction() as db:
        db.execute("INSERT INTO vault_shared VALUES (?)", (prior,))
    result = briefing()
    assert len(result["notes"]) == 3
    assert result["related"][0]["citations"] == [r["id"] for r in result["notes"]]
    assert all(
        r["constraints"] == "Check license first" and "content_sha256" not in r for r in result["notes"]
    )
    detail = vault.lookup(store, agent, pid, note_id=result["notes"][0]["id"])["notes"][0]
    assert len(detail["content_sha256"]) == 64 and detail["content_sha256"] == vault.fingerprint(detail)
    with store.transaction() as db:
        db.execute("DELETE FROM vault_shared WHERE project_id=?", (prior,))
    assert not briefing()["notes"]


def test_suggestions_are_local_and_read_only(memory):
    store, pid, prior, who, agent = memory
    note = vault.Lesson(
        category="Fixes",
        title="Paging",
        observations="Cursor handling",
        verification="Two pages returned",
    )
    with pytest.raises(HubError, match="reported observation"):
        vault.record(store, who, pid, note.model_copy(update={"verification": ""}))
    with pytest.raises(HubError, match="human feedback"):
        vault.record(
            store, agent, pid, vault.Lesson(title="Feedback", observations="Claim", basis="feedback")
        )
    vault.record(store, who, prior, note)
    first = vault.record(store, who, pid, note)
    vault.record(store, who, pid, note.model_copy(update={"replaces": first["id"]}))
    vault.record(store, who, pid, note)
    with store.read() as db:
        before = tuple(db.iterdump())
        items = vault.suggestions(db, pid)["items"]
        assert tuple(db.iterdump()) == before
        assert len(items) == 2 and {r["reason"] for r in items} == {"superseded", "duplicate"}
        assert next(r for r in items if r["reason"] == "superseded")["id"] == first["id"]
