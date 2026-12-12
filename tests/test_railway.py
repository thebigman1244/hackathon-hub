from pathlib import Path

import pytest

from hub.cli import build_parser, settings


@pytest.fixture
def railway(monkeypatch, tmp_path):
    mount = tmp_path / "volume"
    mount.mkdir()
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "production")
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "coordinator.example.test")
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(mount))
    monkeypatch.delenv("HACKATHON_DB", raising=False)
    monkeypatch.delenv("HACKATHON_PUBLIC_URL", raising=False)
    return mount


def test_railway_uses_public_domain_and_mounted_database(railway):
    config = settings(build_parser().parse_args(["serve"]))
    assert config.db_path == railway / "hub.sqlite3"
    assert config.public_url == "https://coordinator.example.test"


def test_railway_requires_mount_and_https(railway, monkeypatch):
    serve = build_parser().parse_args(["serve"])
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH")
    with pytest.raises(ValueError, match="persistent Railway volume"):
        settings(serve)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(railway / "missing"))
    with pytest.raises(ValueError, match="mount is unavailable"):
        settings(serve)
    monkeypatch.delenv("RAILWAY_PUBLIC_DOMAIN")
    with pytest.raises(ValueError, match="HTTPS domain"):
        settings(serve)


def test_railway_rejects_database_outside_volume(railway, monkeypatch):
    outside = railway.parent / "ephemeral.sqlite3"
    monkeypatch.setenv("HACKATHON_DB", str(outside))
    parser = build_parser()
    with pytest.raises(ValueError, match="inside the persistent volume"):
        settings(parser.parse_args(["serve"]))

    link = railway / "escape.sqlite3"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="inside the persistent volume"):
        settings(parser.parse_args(["bootstrap", "--db", str(link)]))

    nested = railway / "restored" / "hub.sqlite3"
    assert settings(parser.parse_args(["serve", "--db", str(nested)])).db_path == nested
    assert not nested.exists()


def test_local_source_can_use_an_arbitrary_database_path(monkeypatch, tmp_path):
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    database = tmp_path / "local.sqlite3"
    config = settings(build_parser().parse_args(["serve", "--db", str(database)]))
    assert config.db_path == Path(database)
