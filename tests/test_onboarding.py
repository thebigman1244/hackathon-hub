"""Local acceptance tests for setup. No real devices, model clients or providers."""

import json

import pytest
import test_backend as backend

from hub.store import Store

seeded = backend.seeded
team = backend.team
BASE = "/api/setup"
DEVICES = BASE + "/devices"
HELPER = BASE + "/helper/"
ACTOR = {"X-Hub-Actor": "bryce"}
ANSWERS = {
    "os": "macos",
    "arch": "arm64",
    "workspace": "/Users/local/private-project",
    "interface": "cli",
}


def ok(response):
    assert response.status_code == 200
    return response.json()


def create(client, pid, name="Personal laptop", *, actor=ACTOR):
    project = {"project": pid}
    created = ok(client.post(DEVICES, params=project, headers=actor, json={"name": name}))
    assert not created["paired"] and created["status"] != "verified"
    path = f"{DEVICES}/{created['id']}"
    device = ok(client.patch(path, params=project, headers=actor, json=ANSWERS))
    assert device["answers"]["workspace"] == ANSWERS["workspace"]
    return path


def pair(client, pid, path, *, actor=ACTOR, aid="bryce-backend", native="codex"):
    ticket = ok(client.post(path + "/pair", params={"project": pid}, headers=actor, json={}))
    assert ticket["expires_at"]
    payload = {"code": ticket["code"]}
    paired = ok(client.post(HELPER + "pair", json=payload))
    assert client.post(HELPER + "pair", json=payload).status_code == 401
    headers = backend.auth(paired["token"])
    profile = ok(client.post(HELPER + "profile", headers=headers, json={}))
    assert profile == paired["profile"]
    assert profile["project_id"] == pid and profile["agent_id"] == aid
    assert profile["client"] == native and profile["device_id"] == path.split("/")[-1]
    assert "setup_verify" in profile["tools"]
    return ticket["code"], paired["token"], profile


def provision(client, token):
    result = ok(client.post(HELPER + "provision", headers=backend.auth(token), json={}))
    assert result["expires_at"]
    return result["agent_token"]


def test_setup_separates_dashboard_and_helper_auth(team):
    client, _, pid, accounts = team
    params = {"project": pid}
    for headers in ({}, {"X-Hub-Actor": "nicholas"}):
        assert client.post(
            DEVICES, headers=headers, params=params, json={"name": "Laptop"}
        ).status_code in {403, 409}
    client.cookies.clear()
    assert client.get(BASE, params=params).status_code == 401
    assert client.post(DEVICES, headers=ACTOR, params=params, json={"name": "Laptop"}).status_code == 401
    for role in ("agent", "runner", "human"):
        headers = backend.auth(accounts["bryce"][role])
        assert client.post(HELPER + "profile", headers=headers, json={}).status_code == 401


def test_device_rotation_and_revocation_are_local(team):
    client, path, pid, accounts = team
    params = {"project": pid}
    device = create(client, pid)
    code, token, profile = pair(client, pid, device)
    original = accounts["bryce"]["agent"]
    args = {"device_id": profile["device_id"]}
    assert backend.tool(client, original, "setup_verify", args)["isError"]
    first = provision(client, token)
    assert not backend.tool(client, first, "setup_verify", args)["isError"]
    second = provision(client, token)
    assert first != second
    assert client.get("/mcp", headers=backend.auth(first)).status_code == 401
    center = ok(client.get(BASE, params=params))
    assert center["devices"][0]["paired"]
    activation = next(x for x in center["devices"][0]["requirements"] if x["id"] == "activation")
    assert activation["status"] != "verified"
    assert not backend.tool(client, second, "setup_verify", args)["isError"]
    assert backend.tool(client, second, "whoami", {})["structuredContent"]["project_id"] == pid

    other = create(client, pid, "Second laptop")
    _, other_token, other_profile = pair(client, pid, other)
    sibling = provision(client, other_token)
    assert backend.tool(client, second, "setup_verify", {"device_id": other_profile["device_id"]})[
        "isError"
    ]
    assert client.delete(device, params=params, headers=ACTOR).status_code == 200
    assert client.post(HELPER + "profile", headers=backend.auth(token), json={}).status_code == 401
    assert client.get("/mcp", headers=backend.auth(second)).status_code == 401
    for unaffected in (original, sibling):
        assert not backend.tool(client, unaffected, "whoami", {})["isError"]
    with Store(path).read() as db:
        dump = "\n".join(db.iterdump())
    for secret in (code, token, first, second, other_token, sibling):
        assert secret not in json.dumps(center) and secret not in dump


def test_private_devices_and_redacted_team_summary(team):
    client, _, pid, accounts = team
    params = {"project": pid}
    path = create(client, pid)
    code, token, _ = pair(client, pid, path)
    ok(client.post("/api/login", json={"token": accounts["nicholas"]["human"]}))
    center = ok(client.get(BASE, params=params))
    assert center["profile"]["agent_id"] == "nicholas-frontend"
    assert not center["devices"]
    assert {x["agent_id"] for x in center["team"]} == {"nicholas-frontend"}
    for private in (code, token, path.split("/")[-1], ANSWERS["workspace"], "Personal laptop"):
        assert private not in json.dumps(center)
    for method, suffix, body in (
        ("PATCH", "", {"step": 1}),
        ("POST", "/pair", {}),
        ("POST", "/check", {}),
        ("DELETE", "", None),
    ):
        response = client.request(
            method, path + suffix, headers={"X-Hub-Actor": "nicholas"}, params=params, json=body
        )
        assert response.status_code == 404


def test_report_is_versioned_and_cannot_attest_native_activation(team):
    client, _, pid, _ = team
    params = {"project": pid}
    path = create(client, pid)
    _, token, profile = pair(client, pid, path)
    headers = backend.auth(token)
    report = {k: profile[k] for k in ("os", "arch", "workspace", "version")}
    report["checks"] = {
        key: {"status": "verified"}
        for key in ("python", "git", "repository", "client", "subscription", "registration", "mcp")
    }
    result = ok(client.post(HELPER + "report", headers=headers, json=report))
    assert result["accepted"]
    device = ok(client.get(BASE, params=params))["devices"][0]
    assert device["status"] != "verified"
    assert next(x for x in device["requirements"] if x["id"] == "python")["status"] == "verified"
    for invalid in (
        {"activation": {"status": "verified"}},
        {"python": {"status": "failed", "code": "private error output"}},
    ):
        bad = {**report, "checks": {**report["checks"], **invalid}}
        assert client.post(HELPER + "report", headers=headers, json=bad).status_code == 422
    ok(
        client.patch(
            path, params=params, headers=ACTOR, json={"workspace": "/Users/local/another-project"}
        )
    )
    assert client.post(HELPER + "report", headers=headers, json=report).status_code == 409
    device = ok(client.get(BASE, params=params))["devices"][0]
    assert next(x for x in device["requirements"] if x["id"] == "python")["status"] == "verified"
    assert "private error output" not in json.dumps(device)


def test_jayus_cannot_substitute_browser_checks_for_engineering_readiness(team):
    client, _, pid, accounts = team
    params = {"project": pid}
    headers = {"X-Hub-Actor": "jayus"}
    ok(client.post("/api/login", json={"token": accounts["jayus"]["human"]}))
    center = ok(client.get(BASE, params=params))
    assert center["profile"]["client"] == "claude"
    assert center["profile"]["agent_id"] == "jayus-reviewer"
    assert {"ecc", "saver", "ponytail", "rtk", "graphify", "venice", "caveman"} <= {
        o["id"] for o in center["profile"]["options"]
    }
    device = ok(client.post(DEVICES, headers=headers, params=params, json={"name": "Browser"}))
    assert device["status"] != "verified"
    path = f"{DEVICES}/{device['id']}"
    checked = ok(client.post(path + "/check", headers=headers, params=params, json={}))
    assert not checked["paired"]
    assert not checked["last_verified"] and checked["status"] != "verified"
    assert {
        "collaboration",
        "subscription",
        "client",
        "registration",
        "activation",
        "mcp",
        "repository",
        "python",
        "git",
    } <= {r["id"] for r in checked["requirements"] if r["required"]}
    assert (
        client.patch(path, params=params, headers=headers, json={"interface": "browser"}).status_code
        == 422
    )
    updated = ok(client.patch(path, params=params, headers=headers, json={"options": ["venice"]}))
    assert not next(r for r in updated["requirements"] if r["id"] == "venice")["required"]
    assert updated["status"] != "verified"
    assert checked["diagnostics"] and all(checked["diagnostics"].values())


@pytest.mark.parametrize(
    ("user", "native"),
    [("bryce", "codex"), ("nicholas", "claude"), ("vihaan", "claude"), ("jayus", "claude")],
)
def test_readiness_requires_both_checks_and_paired_call(team, user, native):
    client, _, pid, accounts = team
    params = {"project": pid}
    ok(
        client.patch(
            "/api/project",
            params=params,
            headers=ACTOR,
            json={"repo_url": "https://github.com/example/project"},
        )
    )
    account = accounts[user]
    actor = {"X-Hub-Actor": user}
    ok(client.post("/api/login", json={"token": account["human"]}))
    path = create(client, pid, actor=actor)
    _, token, profile = pair(client, pid, path, actor=actor, aid=account["agent_id"], native=native)
    agent = provision(client, token)
    report = {k: profile[k] for k in ("os", "arch", "workspace", "version")}
    report["checks"] = {
        key: {"status": "verified"}
        for key in ("python", "git", "repository", "client", "subscription", "mcp")
    }
    report["checks"]["registration"] = {"status": "configured"}
    ok(client.post(HELPER + "report", headers=backend.auth(token), json=report))
    pending = ok(client.post(path + "/check", params=params, headers=actor, json={}))
    assert pending["status"] == "pending" and not pending["last_verified"]
    assert not backend.tool(client, agent, "setup_verify", {"device_id": profile["device_id"]})[
        "isError"
    ]
    verified = ok(client.get(BASE, params=params))["devices"][0]
    assert verified["status"] == "verified" and verified["last_verified"]
    stale = ok(client.patch(path, params=params, headers=actor, json={"workspace": "/changed"}))
    assert stale["status"] == "outdated" and stale["last_verified"] == verified["last_verified"]
    assert next(x for x in stale["requirements"] if x["id"] == "git")["status"] == "verified"


def test_expired_pair_code_and_safe_download(team):
    import hashlib
    import io
    import zipfile

    client, database, pid, _ = team
    params = {"project": pid}
    path = create(client, pid)
    code = ok(client.post(path + "/pair", params=params, headers=ACTOR, json={}))["code"]
    with Store(database).transaction() as db:
        db.execute("UPDATE setup_devices SET pair_until='2000-01-01' WHERE id=?", (path.split("/")[-1],))
    assert client.post(HELPER + "pair", json={"code": code}).status_code == 401
    payload = client.get(BASE + "/helper", params=params).content
    assert hashlib.sha256(payload).hexdigest() == ok(client.get(BASE, params=params))["helper_sha256"]
    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        assert set(bundle.namelist()) == {
            "__main__.py",
            "runtime.py",
            "native.py",
            "workspace.py",
            "SKILL.md",
        }
        assert all(code.encode() not in bundle.read(name) for name in bundle.namelist())


def test_upgrade_keeps_jayus_identity_and_settings_but_requires_claude(seeded):
    from hub.store import authenticate, entity, now, save

    path, pid, accounts = seeded
    store = Store(path)
    aid = "jayus-reviewer"
    stamp = now()
    old = {
        "name": "Personal laptop",
        "answers": {"interface": "browser", "options": ["venice"]},
        "step": 5,
        "last_verified": stamp,
        "history": [{"at": stamp, "action": "Hub checks completed"}],
        "checks": {},
    }
    with store.transaction() as db:
        # The old reviewer had no runner credential.
        db.execute("DELETE FROM credentials WHERE subject=? AND role='runner'", (aid,))
        digests = set(db.execute("SELECT digest FROM credentials").fetchall())
        agent = entity(db, pid, "agent", aid)
        save(
            db,
            pid,
            "agent",
            agent
            | {
                "client": "venice",
                "role": "Code review and quality assurance",
                "paused": True,
                "model": "user preference",
            },
        )
        db.execute(
            """INSERT INTO setup_devices(id,project_id,owner,agent_id,data,updated_at)
            VALUES('dev_old',?,'jayus',?,?,?)""",
            (pid, aid, json.dumps(old), stamp),
        )
        db.execute("PRAGMA user_version=6")
    store.initialize()
    store.initialize()
    with store.read() as db:
        assert set(db.execute("SELECT digest FROM credentials").fetchall()) == digests
        assert authenticate(db, accounts["jayus"]["agent"], "agent").project_id == pid
        assert authenticate(db, accounts["jayus"]["human"], "human").role == "member"
        assert db.execute("SELECT COUNT(*) FROM humans WHERE agent_id=?", (aid,)).fetchone()[0] == 1
        agent = entity(db, pid, "agent", aid)
        assert agent["client"] == "claude" and agent["role"] == "Senior Engineer & Code Reviewer"
        assert agent["paused"] and agent["model"] == "user preference"
        updated = json.loads(
            db.execute("SELECT data FROM setup_devices WHERE id='dev_old'").fetchone()[0]
        )
        assert not updated.get("last_verified") and updated["browser_last_verified"] == stamp
        assert updated["step"] == 0 and updated["answers"] == {"interface": "", "options": ["venice"]}
        assert len(updated["history"]) == 2 and updated["history"][-1] == old["history"][0]
