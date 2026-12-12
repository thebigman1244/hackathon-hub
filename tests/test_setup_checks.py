"""Deferred local verification for the isolated onboarding diagnostics."""

import asyncio

import pytest

from hub import setup_checks
from hub.coordination import Coordination, bootstrap
from hub.mcp_server import build_mcp
from hub.saver import Saver
from hub.store import HubError, Store, authenticate


@pytest.fixture
def workspace(tmp_path):
    store = Store(tmp_path / "workspace.sqlite3")
    store.initialize(demo=True)
    with store.transaction() as db:
        project, accounts = bootstrap(db, "Setup test", "Bryce", 1)
        users = {a["user_id"]: authenticate(db, a["human"], "human") for a in accounts}
        users["agent"] = authenticate(db, accounts[0]["agent"], "agent")
    mcp = build_mcp(Coordination(store, demo=True), ["localhost"], ["http://localhost"], Saver(store))
    return store, project["id"], users, mcp


@pytest.mark.parametrize("name", ["bryce", "nicholas", "vihaan", "jayus"])
def test_checks_are_isolated_for_every_role(workspace, name):
    store, project, users, mcp = workspace
    with store.read() as db:
        before = tuple(db.iterdump())
    results = asyncio.run(setup_checks.run_checks(store, users[name], project, mcp))
    with store.read() as db:
        assert tuple(db.iterdump()) == before
    assert set(results) == {
        "identity",
        "project",
        "tools",
        "tasks",
        "messages",
        "files",
        "memory",
        "reviews",
    }
    assert all(results.values()), results


def test_invalid_membership_prevents_discovery(workspace, monkeypatch):
    store, project, users, mcp = workspace

    async def unexpected():
        pytest.fail("Invalid membership should prevent checks")

    monkeypatch.setattr(mcp, "list_tools", unexpected)
    for name, pid in (("agent", project), ("bryce", "absent")):
        with pytest.raises(HubError) as err:
            asyncio.run(setup_checks.run_checks(store, users[name], pid, mcp))
        assert err.value.status in {403, 404}


def test_reports_failed_checks_independently(workspace, monkeypatch):
    store, project, users, mcp = workspace

    async def empty():
        return []

    def failed_share(*args):
        raise HubError(403, "private detail")

    monkeypatch.setattr(mcp, "list_tools", empty)
    monkeypatch.setattr(setup_checks.files, "change", failed_share)
    results = asyncio.run(setup_checks.run_checks(store, users["nicholas"], project, mcp))
    assert {key for key, ok in results.items() if not ok} == {"tools", "files"}
    assert "private detail" not in str(results)
