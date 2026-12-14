import sys

from aegis.signin.recipes import load_recipes
from aegis.signin.status import harness_status

TOKEN = "sk-ant-oat01-" + "A1b2_C3d4-" * 9


def recipes(cmd: str):
    r = load_recipes()
    r["claude-code"].cmd = [cmd, "auth", "login"]
    return r


def claude(rows: list[dict]) -> dict:
    assert [r["harness"] for r in rows] == ["claude-code", "opencode"]
    return rows[0]


async def test_the_sign_in_is_the_harness_own_and_aegis_says_nothing_about_it():
    row = claude(await harness_status(recipes(sys.executable)))
    assert row["harness"] == "claude-code" and row["installed"]
    assert row["signed_in"] is None and row["expires"] is None
    assert row["problem"] is None


async def test_a_file_at_the_old_aegis_path_is_ignored(monkeypatch, tmp_path):
    """aegis no longer reads or keeps a Claude token file: Settings cannot be
    changed by putting one there, and the file is not touched."""
    p = tmp_path / "claude-oauth-token"
    p.write_text(TOKEN + "\n")
    monkeypatch.setenv("AEGIS_CLAUDE_TOKEN_FILE", str(p))
    row = claude(await harness_status(recipes(sys.executable)))
    assert row["signed_in"] is None and row["problem"] is None
    assert p.read_text() == TOKEN + "\n"


async def test_a_harness_not_on_path_is_not_installed():
    row = claude(await harness_status(recipes("no-such-harness-xyz")))
    assert row["installed"] is False and row["version"] is None
