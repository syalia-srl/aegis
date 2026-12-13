"""Drive the installed Pi RPC client and observe the local model endpoint."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from aegis.claude.process import ControlError
from aegis.harness import Launch
from aegis.pi.process import PiProcess

from .conftest import _free_port, _serve, bin_of
from .fakemodel import MODEL, FakeModel

pytestmark = pytest.mark.canary


@pytest.mark.parametrize(
    ("source", "allowed"),
    [
        ("saved-key", True),
        ("env-key", True),
        ("saved-oauth", False),
        ("env-oauth", False),
        ("oauth-as-key", False),
        ("bearer-header", False),
        ("empty", False),
        ("direct-alias-key", True),
        ("direct-alias-oauth", False),
    ],
)
async def test_anthropic_auth_in_pi(source, allowed, tmp_path, monkeypatch):
    fake = FakeModel()
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    bin_path = bin_of("pi")
    home = tmp_path / "home"
    own = home / ".pi" / "agent"
    own.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PI_OFFLINE", "1")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    key = "sk-ant-api03-test-only"
    token = "sk-ant-oat01-test-only"
    alias = source.startswith("direct-alias-")
    provider = "company" if alias else "anthropic"
    base = "http://api.anthropic.com:0" if alias else url
    config = {"baseUrl": base, "models": [{"id": MODEL}]}
    if alias:
        # The catalogue needs the real DNS name. Give it port zero and
        # substitute loopback at TCP connect, below both SDK fetch clients.
        shim = tmp_path / "loopback.cjs"
        shim.write_text(
            "const net = require('node:net'); const connect = net.Socket.prototype.connect;"
            "net.Socket.prototype.connect = function(...args) {"
            "const opt = Array.isArray(args[0]) ? args[0][0] : args[0];"
            "if (!opt || typeof opt !== 'object') throw Error('Expected TCP options');"
            f"if (opt.host === 'api.anthropic.com' && Number(opt.port) === 0) opt.port = {port};"
            f"if (Number(opt.port) !== {port}) throw Error('Nonlocal test connection');"
            "opt.host = '127.0.0.1'; return connect.apply(this, args); };"
        )
        for variable in ("http_proxy", "https_proxy", "all_proxy"):
            monkeypatch.delenv(variable, raising=False)
            monkeypatch.delenv(variable.upper(), raising=False)
        monkeypatch.setenv("NODE_OPTIONS", f"--require={shim}")
        config["apiKey"] = key if allowed else token
    if source == "saved-key":
        cred = {"type": "api_key", "key": key}
    elif source == "saved-oauth":
        cred = {
            "type": "oauth",
            "refresh": "unused",
            "access": token,
            "expires": 4102444800000,
        }
    else:
        cred = None
    if source in ("env-key", "bearer-header"):
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    if source == "env-oauth":
        monkeypatch.setenv("ANTHROPIC_OAUTH_TOKEN", token)
    if source == "oauth-as-key":
        monkeypatch.setenv("ANTHROPIC_API_KEY", token)
    if source == "bearer-header":
        config["headers"] = {"Authorization": "Bearer synthetic"}
    (own / "auth.json").write_text(json.dumps({"anthropic": cred} if cred else {}))
    (own / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    provider: {**config, "api": "anthropic-messages"},
                    "canary": {
                        "api": "openai-completions",
                        "baseUrl": url + "/v1",
                        "apiKey": "canary",
                        "models": [{"id": MODEL}],
                    },
                }
            }
        )
    )
    # Record only whether Pi used the expected API-key header.
    headers = []
    original = FakeModel._messages

    async def record(self, request):
        headers.append(
            request.headers.get("x-api-key") == key
            and "authorization" not in request.headers
        )
        return await original(self, request)

    monkeypatch.setattr(FakeModel, "_messages", record)
    server, serving = await _serve(fake.app(), port)
    end = asyncio.Event()
    turns = []

    def observe(line):
        event = json.loads(line)
        if event.get("method") == "aegis/turn_done":
            turns.append(event["params"])
            end.set()

    launch = Launch(
        cwd=tmp_path,
        model=f"canary/{MODEL}",
        effort="",
        permission="read",
        resume_id=None,
        mcp=None,
        system_prompt=None,
        stderr_path=tmp_path / "state/stderr/pi.log",
        on_line=observe,
        on_exit=lambda *_: None,
    )
    proc = PiProcess(bin_path, launch)
    try:
        await proc.start()
        await proc.send("test other provider")
        await asyncio.wait_for(end.wait(), 30)
        assert turns[-1]["stop_reason"] != "error" and fake.log
        end.clear()
        try:
            await proc.set("model", f"{provider}/{MODEL}")
        except ControlError:
            assert not allowed
        else:
            await proc.send("test Anthropic")
            await asyncio.wait_for(end.wait(), 30)
            assert (turns[-1]["stop_reason"] != "error") == allowed, turns[-1]
        assert headers == ([True] if allowed else [])
        if source == "saved-key":
            (own / "auth.json").write_text(
                json.dumps(
                    {
                        "anthropic": {
                            "type": "oauth",
                            "access": token,
                            "refresh": "unused",
                            "expires": 4102444800000,
                        }
                    }
                )
            )
            end.clear()
            await proc.send("test credential change")
            await asyncio.wait_for(end.wait(), 30)
            assert turns[-1]["stop_reason"] == "error" and headers == [True]
        if source == "env-key":
            await proc.set("permission", "write")
            end.clear()
            await proc.send("test restarted Anthropic model")
            await asyncio.wait_for(end.wait(), 30)
            assert turns[-1]["stop_reason"] != "error" and headers == [True, True]

            # Start without --model, then reopen the real Pi session file.
            await proc.terminate()
            (own / "settings.json").write_text(
                json.dumps(
                    {
                        "defaultProvider": "anthropic",
                        "defaultModel": MODEL,
                    }
                )
            )
            launch = replace(launch, model="", log_id="default-anthropic")
            proc = PiProcess(bin_path, launch)
            await proc.start()
            assert proc.model == f"anthropic/{MODEL}"
            end.clear()
            await proc.send("test default Anthropic model")
            await asyncio.wait_for(end.wait(), 30)
            assert turns[-1]["stop_reason"] != "error" and headers == [True] * 3
            assert proc.session_id and Path(proc.session_id).is_file()
            launch = replace(launch, resume_id=proc.session_id)
            await proc.terminate()

            proc = PiProcess(bin_path, launch)
            await proc.start()
            assert (
                proc.session_id == launch.resume_id
                and proc.model == f"anthropic/{MODEL}"
            )
            end.clear()
            await proc.send("test resumed key")
            await asyncio.wait_for(end.wait(), 30)
            assert turns[-1]["stop_reason"] != "error" and headers == [True] * 4
            await proc.terminate()

            monkeypatch.delenv("ANTHROPIC_API_KEY")
            monkeypatch.setenv("ANTHROPIC_OAUTH_TOKEN", token)
            # With an implicit model, newer Pi can select the other configured
            # provider when the saved provider loses its key. Explicitly request
            # Anthropic to exercise the rejected turn against this session file.
            proc = PiProcess(bin_path, replace(launch, model=f"anthropic/{MODEL}"))
            await proc.start()
            assert (
                proc.session_id == launch.resume_id
                and proc.model == f"anthropic/{MODEL}"
            )
            end.clear()
            await proc.send("test resumed OAuth refusal")
            await asyncio.wait_for(end.wait(), 30)
            assert turns[-1]["stop_reason"] == "error" and headers == [True] * 4
    finally:
        await proc.terminate()
        server.should_exit = server.force_exit = True
        await serving
