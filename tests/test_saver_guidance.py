import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts/setup_saver_guidance.py"


def setup(command, project, client):
    return subprocess.run(
        [sys.executable, str(INSTALLER), command, "--project", str(project), "--client", client],
        capture_output=True,
        text=True,
        timeout=10,
    )


@pytest.mark.parametrize(("client", "directory"), [("codex", ".agents"), ("claude", ".claude")])
def test_project_guidance_round_trip_preserves_role_files_and_mcp(tmp_path, client, directory):
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, timeout=10)
    role = tmp_path / ".hackathon/ROLE.md"
    role.parent.mkdir()
    role.write_text("Role instructions\n")
    mcp = tmp_path / ".mcp.json"
    mcp.write_text('{"mcpServers":{"fixture":{}}}\n')
    skill = tmp_path / directory / "skills/hackathon-hub-saver/SKILL.md"

    installed = setup("install-skill", tmp_path, client)
    assert installed.returncode == 0, installed.stderr
    assert "saver_context" in skill.read_text()
    customized = skill.read_text() + "\nLocal addition\n"
    skill.write_text(customized)
    assert setup("install-skill", tmp_path, client).returncode != 0
    assert setup("remove-skill", tmp_path, client).returncode != 0
    assert skill.read_text() == customized

    shipped = ROOT / "guidance/hackathon-hub-saver/SKILL.md"
    skill.write_bytes(shipped.read_bytes())
    assert setup("remove-skill", tmp_path, client).returncode == 0
    assert not skill.exists()
    assert role.read_text() == "Role instructions\n"
    assert mcp.read_text() == '{"mcpServers":{"fixture":{}}}\n'


def test_project_guidance_does_not_follow_skill_symlink(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "--quiet", str(project)], check=True, timeout=10)
    outside = tmp_path / "other"
    outside.mkdir()
    (project / ".agents").symlink_to(outside, target_is_directory=True)

    result = setup("install-skill", project, "codex")

    assert result.returncode != 0
    assert "symbolic links" in result.stderr
    assert not list(outside.iterdir())
