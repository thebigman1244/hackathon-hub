"""Deferred checks for routing to a single coordinator through multiple TLS origins.

These are in-process ASGI requests. They cannot verify TLS certificates, routing
hardware, installed network clients or remote reachability.
"""

import pytest
import test_backend as backend
from fastapi.testclient import TestClient

from hub.app import Config, create_app

seeded = backend.seeded
PUBLIC = "https://hub.example.test"
PRIVATE = "https://overlay.example.test:8443"
LOCAL = "https://lan.example.test"


def config(path, **changes):
    values = dict(public_url=PUBLIC, cloudflare_url=PUBLIC, zerotier_url=PRIVATE, lan_url=LOCAL)
    return Config(path, **(values | changes))


@pytest.mark.parametrize(
    "bad",
    [
        {"lan_url": "http://lan.example.test"},
        {"lan_url": "https://account@lan.example.test"},
        {"lan_url": "https://lan.example.test/mcp"},
        {"lan_url": "https://lan.example.test?key=unsafe"},
        {"lan_url": PRIVATE},
        {"lan_url": PUBLIC + ":8443"},
        {"public_url": "http://localhost:8000"},
        {"demo": True},
    ],
)
def test_connection_profiles_reject_insecure_or_ambiguous_routes(tmp_path, bad):
    with pytest.raises(ValueError):
        create_app(config(tmp_path / "hub.sqlite3", **bad))


def login(client, origin, user):
    response = client.post(
        origin + "/api/login", headers={"Origin": origin}, json={"token": user["human"]}
    )
    response.raise_for_status()
    assert "secure" in response.headers["set-cookie"].lower()


def test_profile_health_records_only_authenticated_visits_and_uses_one_database(seeded):
    path, project, users = seeded
    with TestClient(create_app(config(path)), base_url=PUBLIC) as client:
        assert client.get("/api/hosting").status_code == 401
        login(client, PUBLIC, users["bryce"])
        assert client.get(LOCAL + "/api/hosting").status_code == 401
        assert client.get(PRIVATE + "/api/health").status_code == 200
        info = client.get("/api/hosting").raise_for_status().json()
        routes = {row["id"]: row for row in info["routes"]}
        assert info["database_ready"]
        assert set(routes) == {"cloudflare", "zerotier", "lan"}
        assert all(row["configured"] for row in routes.values())
        assert routes["cloudflare"]["current"] and routes["cloudflare"]["last_request"]
        for key in ("zerotier", "lan"):
            assert not routes[key]["current"] and routes[key]["last_request"] is None
        assert client.get("/api/hosting", headers={"Origin": PRIVATE}).status_code == 403
        assert client.get("https://overlay.example.test/api/hosting").status_code == 403
        task = backend.create_task(client, owner="jayus-reviewer")
        for origin in (PRIVATE, LOCAL):
            login(client, origin, users["jayus"])
            state = (
                client.get(origin + "/api/state", headers={"Origin": origin}).raise_for_status().json()
            )
            assert state["project"]["id"] == project and state["mcp_url"] == origin + "/mcp"
            assert any(item["id"] == task["id"] for item in state["tasks"])
        info = client.get("/api/hosting").raise_for_status().json()
        assert all(row["last_request"] for row in info["routes"])
        assert [row["id"] for row in info["routes"] if row["current"]] == ["cloudflare"]


def test_route_specific_pairing_uses_matching_origin_without_consuming_on_mismatch(seeded):
    path, pid, users = seeded
    params = {"project": pid}
    headers = {"X-Hub-Actor": "jayus"}
    with TestClient(create_app(config(path)), base_url=LOCAL) as client:
        login(client, LOCAL, users["jayus"])
        login(client, PUBLIC, users["jayus"])
        device = (
            client.post(
                "/api/setup/devices", params=params, headers=headers, json={"name": "Local laptop"}
            )
            .raise_for_status()
            .json()
        )
        ticket = (
            client.post(
                f"/api/setup/devices/{device['id']}/pair", params=params, headers=headers, json={}
            )
            .raise_for_status()
            .json()
        )
        payload = {"code": ticket["code"]}
        helper = "/api/setup/helper"
        assert client.post(PUBLIC + helper + "/pair", json=payload).status_code == 409
        result = client.post(helper + "/pair", json=payload).raise_for_status().json()
        assert result["profile"]["mcp_url"] == LOCAL + "/mcp"
        token = backend.auth(result["token"])
        assert client.post(PUBLIC + helper + "/profile", headers=token, json={}).status_code == 409
        assert client.post(helper + "/profile", headers=token, json={}).status_code == 200
        other = client.get(PUBLIC + "/api/setup", params=params).raise_for_status().json()
        assert other["profile"]["mcp_url"] == PUBLIC + "/mcp"
        assert other["devices"][0]["paired_elsewhere"] and not other["devices"][0]["paired"]
