import pytest

from hub.app import Config
from hub.cli import build_parser, credential_command
from hub.coordination import bootstrap
from hub.native import native_env
from hub.store import HubError, Store, authenticate


def test_extension_credential_lifecycle_leaves_agent_identity_usable(tmp_path, capsys):
    path = tmp_path / "hub.sqlite3"
    store = Store(path)
    store.initialize()
    with store.transaction() as db:
        project, users = bootstrap(db, "Credential exercise", "Bryce", 1)
    parser = build_parser()
    config = Config(path, public_url="http://testserver")
    required = ["saver-companion", "--kind", "extension"]
    with pytest.raises(HubError, match="explicit project"):
        credential_command(parser.parse_args(["credential", "issue", *required]), config)

    scoped = [*required, "--project", project["id"]]
    credential_command(parser.parse_args(["credential", "issue", *scoped]), config)
    first = capsys.readouterr().out.split()[-1]
    credential_command(parser.parse_args(["credential", "rotate", *scoped]), config)
    second = capsys.readouterr().out.split()[-1]
    assert second != first
    with store.read() as db:
        with pytest.raises(HubError):
            authenticate(db, first, "extension")
        assert authenticate(db, second, "extension").project_id == project["id"]
    credential_command(parser.parse_args(["credential", "revoke", *scoped]), config)
    assert second not in capsys.readouterr().out
    with store.read() as db:
        with pytest.raises(HubError):
            authenticate(db, second, "extension")
        assert all(
            authenticate(db, user["agent"], "agent").project_id == project["id"] for user in users
        )


def test_native_environment_drops_all_companion_credentials(monkeypatch):
    reserved = {"OPENROUTER_API_KEY", "TYPESAFE_API_KEY", "HACKATHON_EXTENSION_TOKEN"}
    for name in reserved:
        monkeypatch.setenv(name, "fixture")
    monkeypatch.setenv("HACKATHON_MCP_TOKEN", "existing-agent-token")
    assert reserved.isdisjoint(native_env(include_mcp=True))
    assert native_env(include_mcp=True)["HACKATHON_MCP_TOKEN"] == "existing-agent-token"
    assert "HACKATHON_MCP_TOKEN" not in native_env()
