"""Cursor's published binary through the Aegis driver, with no account."""

import os

import pytest

from aegis.cursor.harness import Cursor
from aegis.harness import Launch


@pytest.mark.canary
async def test_cursor_acp_negotiates_and_requests_login(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith(("CURSOR_", "GROK_", "XDG_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NO_OPEN_BROWSER", "1")
    launch = Launch(
        cwd=tmp_path,
        model="",
        effort="",
        permission="read",
        resume_id=None,
        mcp=None,
        system_prompt=None,
        stderr_path=tmp_path / "stderr",
        on_line=lambda line: None,
        on_exit=lambda code, tail: None,
    )
    process = Cursor(os.environ["AEGIS_CANARY_CURSOR"]).process(launch)
    call = process._call
    methods = []

    async def observe(method, *args):
        methods.append(method)
        result = await call(method, *args)
        if method == "initialize":
            assert result["protocolVersion"] == 1
            assert isinstance(result["agentCapabilities"], dict)
            assert result["authMethods"]
        return result

    monkeypatch.setattr(process, "_call", observe)
    try:
        with pytest.raises(
            ConnectionError, match=r"did not open a session: Authentication required"
        ):
            await process.start()
        assert methods == ["initialize", "session/new"]
    finally:
        await process.terminate()
