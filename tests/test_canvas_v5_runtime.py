# ruff: noqa: F811  (pytest fixtures imported from other test modules)
"""Canvas runtime authority through the served WebSocket and fake harness MCP."""

import asyncio
import base64
import json
import ssl
import subprocess
from collections import Counter
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from aegis import canvas_https, canvas_v5

from .conftest import until
from .policies import Named
from .test_agents import CONFIG, World, mcp, turn
from .test_artifacts_e2e import world  # noqa: F401
from .test_canvas_v5_document import browser_node, request, tool, value, write
from .test_links import Browser, pair  # noqa: F401

pytestmark = pytest.mark.slow
PREFIX = "canvas.runtime."


@pytest.fixture
async def origins(tmp_path):
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=first.invalid",
            "-addext",
            "subjectAltName=DNS:first.invalid,DNS:second.invalid",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(cert, key)
    client_tls = ssl.create_default_context(cafile=str(cert))
    observed = Counter()
    captured = []
    waiting = asyncio.Event()
    release = asyncio.Event()

    async def serve(reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("ascii").split("\r\n")
            method, path, _ = head[0].split()
            headers = dict(line.lower().split(": ", 1) for line in head[1:] if line)
            data = await reader.readexactly(int(headers.get("content-length", "0")))
            port = writer.get_extra_info("sockname")[1]
            observed[port, method, path] += 1
            captured.append((port, headers, data))
            status, body, mime, extra = "200 OK", b"fixture", "text/plain", ""
            if path == "/redirect":
                status, body = "307 Temporary Redirect", b""
                extra = f"Location: {second_url}/landing\r\nSet-Cookie: synthetic=1\r\n"
            if path == "/style":
                body, mime = b"p { color: red }", "text/css"
            if path == "/image":
                body, mime = b"synthetic-image", "image/png"
            if path == "/font":
                body, mime = b"synthetic-font", "font/woff2"
            if path == "/large":
                body = b"x" * (canvas_https.MAX_RESPONSE + 1)
            if path == "/waiting":
                waiting.set()
                await release.wait()
            writer.write(
                f"HTTP/1.1 {status}\r\nContent-Type: {mime}\r\n{extra}"
                f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + (b"" if method == "HEAD" else body)
            )
            await writer.drain()
        except ConnectionResetError:
            # Replacing a mount closes its in-flight request.
            pass
        finally:
            writer.close()
            with suppress(ConnectionResetError):
                await writer.wait_closed()

    first = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=server_tls)
    second = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=server_tls)
    first_port, second_port = (s.sockets[0].getsockname()[1] for s in (first, second))
    first_url = f"https://first.invalid:{first_port}"
    second_url = f"https://second.invalid:{second_port}"

    async def resolve(name, port):
        if (name, port) not in {
            ("first.invalid", first_port),
            ("second.invalid", second_port),
            ("wrong-name.invalid", first_port),
        }:
            raise ValueError("outside the test origins")
        return ["127.0.0.1"]

    def inject(app):
        broker = app.canvas_runtime.https
        broker.resolve = resolve
        broker.verify = client_tls

    async with first, second:
        try:
            yield SimpleNamespace(
                first=first_url,
                second=second_url,
                first_port=first_port,
                second_port=second_port,
                counts=observed,
                captured=captured,
                waiting=waiting,
                release=release,
                inject=inject,
            )
        finally:
            release.set()


async def publish(agent, title):
    draft = await tool(agent, "create", title=title)
    sent = await tool(agent, "send", id=draft["id"], request_id=request())
    return {"log_id": agent.log_id, "artifact_id": draft["id"]}, sent


async def call(browser, op, address, **params):
    return await browser.call(PREFIX + op, **address, **params)


async def start(browser, address, view=None, **routing):
    mounted = value(
        await call(browser, "mount", address, view_id=str(view or uuid4()), **routing)
    )
    return {**address, "mount_id": mounted["mount_id"]}, mounted


async def fetch(browser, mount, url, **options):
    return await call(browser, "https", mount, request={"url": url, **options})


async def grant(browser, address, origin, enabled=True):
    return value(await call(browser, "grant", address, origin=origin, enabled=enabled))


def error(reply, code):
    assert reply.get("error", {}).get("code") == code, reply


async def test_https_grants_isolate_artifacts_and_revoke_live_windows(world, origins):
    origins.inject(world.app)
    agent = await world.spawn()
    a, _ = await publish(agent, "First document")
    b, _ = await publish(agent, "Second document")
    async with (
        Browser(browser_node(world)) as left,
        Browser(browser_node(world)) as right,
    ):
        left_a, snapshot = await start(left, a)
        right_a, _ = await start(right, a)
        right_b, _ = await start(right, b)
        assert snapshot["network_origins"] == []
        for browser, mount in ((left, left_a), (right, right_a), (right, right_b)):
            for origin in (origins.first, origins.second):
                error(await fetch(browser, mount, origin), "https_denied")
        assert sum(origins.counts.values()) == 0
        assert await grant(left, a, origins.first) == {"origins": [origins.first]}
        error(await fetch(right, right_b, origins.first), "https_denied")
        error(await fetch(right, left_a, origins.first), "stale_mount")
        error(await fetch(right, {**right_a, **b}, origins.first), "stale_mount")
        for browser, mount in ((left, left_a), (right, right_a)):
            assert (
                base64.b64decode(
                    value(await fetch(browser, mount, origins.first))["body_base64"]
                )
                == b"fixture"
            )
        error(await fetch(left, left_a, origins.first + "/redirect"), "https_denied")
        assert sum(origins.counts.values()) == 3
        assert await grant(right, b, origins.second) == {"origins": [origins.second]}
        error(await fetch(left, left_a, origins.first + "/redirect"), "https_denied")
        assert sum(origins.counts.values()) == 4
        assert value(await fetch(right, right_b, origins.second))["status"] == 200
        await grant(right, a, origins.second)
        payload = base64.b64encode(b"synthetic payload").decode()
        redirected = value(
            await fetch(
                left,
                left_a,
                origins.first + "/redirect",
                method="POST",
                body_base64=payload,
                content_type="text/plain",
            )
        )
        assert redirected["url"] == origins.second + "/landing"
        assert origins.counts[origins.second_port, "POST", "/landing"] == 1
        for port, headers, data in origins.captured[-2:]:
            assert data == b"synthetic payload"
            assert headers["host"].endswith(f":{port}")
            assert not headers.keys() & {"cookie", "authorization", "origin", "referer"}
        for kind in ("style", "image", "font"):
            assert (
                value(
                    await fetch(right, right_a, origins.first + "/" + kind, kind=kind)
                )["status"]
                == 200
            )
        error(await fetch(right, right_a, origins.first, kind="style"), "bad_resource")
        error(
            await fetch(right, right_a, origins.first + "/large"), "response_too_large"
        )
        assert (
            value(await fetch(right, right_a, origins.first, method="HEAD"))[
                "body_base64"
            ]
            == ""
        )
        wrong_name = origins.first.replace("first.invalid", "wrong-name.invalid")
        await grant(left, a, wrong_name)
        before = origins.counts.copy()
        error(await fetch(left, left_a, wrong_name), "network_error")
        await grant(left, a, wrong_name, False)
        await grant(right, a, origins.first, False)
        for browser, mount in ((left, left_a), (right, right_a)):
            error(
                await fetch(
                    browser, mount, origins.first, method="POST", body_base64=payload
                ),
                "https_denied",
            )
        assert origins.counts == before

    await world.restart()
    origins.inject(world.app)
    async with Browser(browser_node(world)) as reconnected:
        error(await fetch(reconnected, right_a, origins.second), "stale_mount")
        new_a, snapshot = await start(reconnected, a)
        assert snapshot["network_origins"] == [origins.second]
        assert value(await call(reconnected, "grants", b)) == {
            "origins": [origins.second]
        }
        error(await fetch(reconnected, new_a, origins.first), "https_denied")
        assert value(await fetch(reconnected, new_a, origins.second))["status"] == 200


async def test_mount_revision_replacement_and_message_isolation(world, origins):
    origins.inject(world.app)
    agent = await world.spawn()
    address, first = await publish(agent, "Revision")
    view = uuid4()
    async with (
        Browser(browser_node(world)) as browser,
        Browser(browser_node(world)) as other,
    ):
        mounted, initial = await start(browser, address, view)
        peer, _ = await start(other, address, view)
        assert initial["files"] == first["files"]
        assert initial["executing_revision"] == initial["published_revision"] == 1
        revised_script = "document.body.textContent = 'revision two';"
        write(first["copy"], "artifact.js", revised_script)
        second = await tool(
            agent, "update", id=address["artifact_id"], base=1, request_id=request()
        )
        assert second["revision"] == 2
        deferred = value(await call(browser, "status", mounted))
        assert (deferred["executing_revision"], deferred["published_revision"]) == (
            1,
            2,
        )
        assert (await turn(agent, mcp("canvas_runtime_grant", **address))).startswith(
            "mcp error: Unknown tool"
        )
        for op, data in (
            ("artifact.emit", {"name": "escape", "data": {}}),
            ("artifact.submit", {"data": {}, "label": "Escape"}),
            ("artifact.error", {"message": "escape"}),
        ):
            error(await browser.call(op, **address, **data), "canvas_host_only")
        error(await call(browser, "send", mounted), "unknown_op")

        await grant(browser, address, origins.first)
        ongoing = asyncio.create_task(
            fetch(browser, mounted, origins.first + "/waiting")
        )
        await asyncio.wait_for(origins.waiting.wait(), 5)
        fresh, latest = await start(browser, address, view)
        error(await ongoing, "stale_mount")
        origins.release.set()
        assert latest["files"] == {**first["files"], "artifact.js": revised_script}
        assert latest["executing_revision"] == latest["published_revision"] == 2
        error(await call(browser, "status", mounted), "stale_mount")
        assert value(await call(other, "status", peer))["executing_revision"] == 1
        assert value(await call(browser, "unmount", fresh)) == {"closed": True}
        error(await fetch(browser, fresh, origins.first), "stale_mount")
        assert (
            await turn(agent, mcp("artifact_close", id=address["artifact_id"]))
            == "mcp ok: closed"
        )
        error(await fetch(other, peer, origins.first), "stale_mount")
    await until(
        lambda: not world.app.canvas_runtime.windows, what="discarded browser mounts"
    )


async def test_production_destination_policy_blocks_local_and_invalid_urls(world):
    agent = await world.spawn()
    address, _ = await publish(agent, "Production policy")
    async with Browser(browser_node(world)) as browser:
        mounted, _ = await start(browser, address)
        local = "https://127.0.0.2"
        await grant(browser, address, local)
        error(await fetch(browser, mounted, local), "bad_destination")
        error(
            await call(
                browser,
                "grant",
                address,
                origin=f"https://127.0.0.1:{world.port}",
                enabled=True,
            ),
            "bad_destination",
        )
        for url in ("http://127.0.0.1", "file:///etc/hosts", "https://u@127.0.0.2"):
            error(await fetch(browser, mounted, url), "bad_destination")


@pytest.mark.parametrize("reverse", [False, True])
async def test_linked_canvas_mounts_use_originating_browser_scope(
    pair, reverse, origins
):
    near, far = pair[::-1] if reverse else pair
    origins.inject(far.app)
    address, _ = await publish(await far.spawn(), "Linked")
    async with Browser(near) as left, Browser(near) as right, Browser(far) as local:
        mounted, initial = await start(left, address, server=far.name)
        assert initial["owner"] == address["log_id"]
        other, _ = await start(right, address, server=far.name)
        error(await call(right, "status", mounted, server=far.name), "stale_mount")
        error(await call(local, "status", mounted), "stale_mount")
        assert (
            value(await call(right, "status", other, server=far.name))[
                "published_revision"
            ]
            == 1
        )
        assert value(
            await call(
                left,
                "grant",
                address,
                server=far.name,
                origin=origins.first,
                enabled=True,
            )
        ) == {"origins": [origins.first]}
        assert (
            value(
                await call(
                    right,
                    "https",
                    other,
                    server=far.name,
                    request={"url": origins.first},
                )
            )["status"]
            == 200
        )
        assert sum(origins.counts.values()) == 1
        await left.ws.close()
        await until(
            lambda: len(far.app.canvas_runtime.windows) == 1,
            what="only the connected linked browser mount remains",
        )
        assert (
            value(await call(right, "status", other, server=far.name))["mount_id"]
            == other["mount_id"]
        )


async def test_host_policy_scopes_grants_and_outbound_requests(
    tmp_path, fake_claude, origins
):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    served = World(tmp_path, fake_claude)
    policy = served.policy = Named()
    await served.start()
    try:
        assert served.app is not None
        origins.inject(served.app)
        agent = await served.spawn()
        address, _ = await publish(agent, "Host policy")
        view = served.app.view_of(address["log_id"])
        assert view is not None
        owner = view.owner
        policy.hidden["hidden"] = {owner}
        policy.read_only["reader"] = {owner}
        async with (
            Browser(browser_node(served)) as admin,
            Browser(browser_node(served), token="tok-reader") as reader,
            Browser(browser_node(served), token="tok-hidden") as hidden,
        ):
            assert reader.welcome["me"]["name"] == "reader"
            assert hidden.welcome["me"]["name"] == "hidden"
            await grant(admin, address, origins.first)
            error(
                await call(hidden, "mount", address, view_id=str(uuid4())), "no_session"
            )
            error(await call(hidden, "grants", address), "no_session")
            mounted, _ = await start(reader, address)
            assert (
                value(await call(reader, "state.status", mounted, after=0))[
                    "published_revision"
                ]
                == 1
            )
            error(await call(admin, "state.status", mounted, after=0), "stale_mount")
            error(await call(hidden, "state.status", mounted, after=0), "no_session")
            error(await call(reader, "state", mounted, base=0, data=None), "refused")
            assert value(await call(reader, "messages", address))["version"] == 0
            error(await call(hidden, "messages", address), "no_session")
            error(
                await call(
                    reader,
                    "message.settings",
                    address,
                    version=0,
                    permission="disabled",
                ),
                "refused",
            )
            notice = {"request_id": request(), "recipient": address["log_id"]}
            assert value(await call(reader, "notice.receipt", address, **notice)) == {
                "status": "rejected",
                "reason": "no_receipt",
            }
            error(await call(hidden, "notice.receipt", address, **notice), "no_session")
            error(
                await call(
                    reader,
                    "notice.send",
                    address,
                    **notice,
                    cutoff=1,
                    local_unpublished=False,
                ),
                "refused",
            )
            error(
                await call(
                    reader, "grant", address, origin=origins.first, enabled=False
                ),
                "refused",
            )
            error(await fetch(reader, mounted, origins.first, method="POST"), "refused")
            assert sum(origins.counts.values()) == 0
            policy.read_only.clear()
            assert value(await fetch(reader, mounted, origins.first))["status"] == 200
            policy.hidden["reader"] = {owner}
            error(await fetch(reader, mounted, origins.first), "no_session")
            assert sum(origins.counts.values()) == 1
    finally:
        await served.stop()


async def test_state_cas_order_and_stale_activation(world):
    agent = await world.spawn()
    address, first = await publish(agent, "Shared value")
    async with (
        Browser(browser_node(world)) as left,
        Browser(browser_node(world)) as right,
    ):
        a, _ = await start(left, address)
        b, _ = await start(right, address)
        for browser, mount in ((left, a), (right, b)):
            assert value(await call(browser, "activate", mount, outcome="ready")) == {
                "status": "ok"
            }
        assert "error" in await call(left, "state", a, data=None)
        assert "error" in await call(left, "state", a, data=None, base=False)
        error(await call(left, "state", a, data="x" * 65537, base=0), "bad_state")
        replies = await asyncio.gather(
            call(left, "state", a, data=False, base=0),
            call(right, "state", b, data=0, base=0),
        )
        results = [value(reply) for reply in replies]
        winner = results.index({"status": "ok", "version": 1})
        expected = [False, 0][winner]
        conflict = results[1 - winner]
        assert conflict == {"status": "conflict", "data": expected, "version": 1}
        assert type(conflict["data"]) is type(expected)
        assert value(await call(right, "state", b, data=None, base=1)) == {
            "status": "ok",
            "version": 2,
        }
        events = value(await call(left, "state.status", a, after=0))["events"]
        assert events == [
            {"data": expected, "version": 1, "external": winner == 1},
            {"data": None, "version": 2, "external": True},
        ]
        pending, _ = await start(left, address)
        write(first["copy"], "artifact.js", "aegis.ready(() => {});")
        updated = await tool(
            agent, "update", id=address["artifact_id"], base=1, request_id=request()
        )
        assert updated["revision"] == 2
        fresh, mounted = await start(right, address)
        assert mounted["state_data"] is None and mounted["state_version"] == 2
        assert (
            value(await call(right, "activate", fresh, outcome="ready"))["status"]
            == "ok"
        )
        assert value(await call(left, "activate", pending, outcome="failed")) == {
            "status": "reload_required"
        }
        assert value(await call(left, "state", a, data=123, base=2)) == {
            "status": "reload_required"
        }
        await call(left, "unmount", a)
        error(await call(left, "state", a, data=123, base=2), "stale_mount")


async def test_reset_fences_an_old_mount_of_the_same_revision(world):
    agent = await world.spawn()
    address, _ = await publish(agent, "Reset fencing")
    async with Browser(browser_node(world)) as browser:
        old, _ = await start(browser, address)
        assert (
            value(await call(browser, "activate", old, outcome="ready"))["status"]
            == "ok"
        )
        failed, _ = await start(browser, address)
        assert value(await call(browser, "activate", failed, outcome="failed")) == {
            "status": "recovery_required"
        }
        assert (
            value(await call(browser, "recover", failed, action="reset"))["status"]
            == "ok"
        )
        fresh, mounted = await start(browser, address)
        assert mounted["executing_revision"] == 1
        assert mounted["state_version"] == 1
        assert (
            value(await call(browser, "activate", fresh, outcome="ready"))["status"]
            == "ok"
        )
        assert value(await call(browser, "state", old, data=0, base=1)) == {
            "status": "reload_required"
        }
        assert value(await call(browser, "state", fresh, data=0, base=1)) == {
            "status": "ok",
            "version": 2,
        }


@pytest.mark.parametrize(
    ("before", "after", "file", "renew"),
    [
        ("# Old\n\nText.\n", "# New\n\nFixed.\n", "artifact.md", False),
        (
            "--- \r\nstyles: extend\n---\t\r\n# Old\n",
            "--- \r\nstyles: extend\n---\t\r\n# New\n",
            "artifact.md",
            False,
        ),
        (
            "---\nstyles: extend\n---\n\n# Old",
            "---\nstyles: extend # same style\n---\n\n# New",
            "artifact.md",
            True,
        ),
        ("---\nstyles: extend\n---\n# Old", "# New", "artifact.md", True),
        (
            "---\nstyles: [\n---\n\n# Old",
            "---\nstyles: [\n---\n\n# New",
            "artifact.md",
            True,
        ),
        (
            "---\nstyles: extend\n---\n\n<button>Old</button>",
            "---\nstyles: extend\n---\n\n<button>New</button>",
            "artifact.md",
            True,
        ),
        (
            "<div><input id=x></div>\n\nOld.\n",
            "<div><input id=x></div>\n\nNew.\n",
            "artifact.md",
            False,
        ),
        ("<button>Old</button>", "<button>New</button>", "artifact.md", True),
        ("<textarea>\n\nOld", "<textarea>\n\nNew", "artifact.md", True),
        ("```\n\nOld", "```\n\nNew", "artifact.md", True),
        ("Plain", "Plain [link](https://example.invalid)", "artifact.md", True),
        ("", "aegis.ready(() => {});", "artifact.js", True),
        ("", "input { display: none }", "artifact.css", True),
    ],
)
def test_trusted_behavior_comparison(before, after, file, renew):
    old = dict.fromkeys(canvas_v5.NAMES, "")
    old[file] = before
    assert canvas_v5.behavior_changed(old, {**old, file: after}) is renew


async def test_exact_adoption_preserves_owner_identity_across_publications(world):
    agent = await world.spawn()
    draft = await tool(agent, "create", title="Exact adoption")
    write(draft, "artifact.md", "Original text.")
    sent = await tool(agent, "send", id=draft["id"], request_id=request())
    copy = sent["copy"]
    address = {"log_id": agent.log_id, "artifact_id": draft["id"]}

    async def publish_text(base, markdown):
        nonlocal copy
        write(copy, "artifact.md", markdown)
        updated = await tool(
            agent, "update", id=address["artifact_id"], base=base, request_id=request()
        )
        assert updated["revision"] == base + 1
        copy = updated["copy"]

    async def adopt(browser, mount, base, target, phase):
        return value(
            await call(browser, "adopt", mount, base=base, target=target, phase=phase)
        )

    async with (
        Browser(browser_node(world)) as left,
        Browser(browser_node(world)) as right,
    ):
        a, _ = await start(left, address)
        b, _ = await start(right, address)
        for browser, mount in ((left, a), (right, b)):
            assert value(await call(browser, "activate", mount, outcome="ready")) == {
                "status": "ok"
            }
        await publish_text(1, "Second text.")
        assert (await adopt(left, a, 1, 2, "prepare"))["markdown"] == "Second text."
        assert value(await call(left, "status", a))["executing_revision"] == 1
        await publish_text(2, "Third text.")
        assert await adopt(right, b, 1, 2, "prepare") == {"status": "reload_required"}
        assert (await adopt(right, b, 1, 3, "prepare"))["markdown"] == "Third text."
        assert (await adopt(right, b, 1, 3, "confirm"))["executing_revision"] == 3
        confirmed = await adopt(left, a, 1, 2, "confirm")
        assert (confirmed["executing_revision"], confirmed["published_revision"]) == (
            2,
            3,
        )
        assert await adopt(left, a, 1, 2, "confirm") == confirmed
        status = value(await call(left, "state.status", a, after=0))
        assert status["active_revision"] == 3 and status["compatible"]
        assert (await adopt(left, a, 2, 3, "prepare"))["markdown"] == "Third text."
        assert await adopt(left, a, 2, 3, "cancel") == {"status": "ok"}
        assert value(await call(left, "status", a))["executing_revision"] == 2
        assert (await adopt(left, a, 2, 3, "prepare"))["status"] == "ok"
        assert (await adopt(left, a, 2, 3, "confirm"))["executing_revision"] == 3


@pytest.mark.parametrize(
    ("header", "body", "old_text", "new_text", "renew"),
    [
        pytest.param(
            "default", "# Original heading", "Original", "Changed", False, id="heading"
        ),
        pytest.param(
            "none",
            "# Original heading",
            "Original",
            "Changed",
            False,
            id="heading-no-yaml",
        ),
        pytest.param(
            "crlf",
            "# Original heading",
            "Original",
            "Changed",
            False,
            id="heading-crlf",
        ),
        pytest.param(
            "default", "Original title here.", "Original", "Changed", False, id="plain"
        ),
        pytest.param(
            "default",
            "Original **title** here.",
            "Original",
            "Changed",
            False,
            id="strong",
        ),
        pytest.param(
            "default",
            "Original canción aquí.\nOtra línea común.",
            "Original",
            "Changed",
            False,
            id="multiline",
        ),
        pytest.param(
            "crlf",
            "Original canción aquí.\nOtra línea común.",
            "línea",
            "frase",
            False,
            id="multiline-crlf-unicode",
        ),
        pytest.param(
            "crlf",
            "## Original **title** here.",
            "Original",
            "Changed",
            False,
            id="strong-heading-crlf",
        ),
        pytest.param(
            "default",
            "Original **title** here.",
            "**title**",
            "*title*",
            True,
            id="syntax",
        ),
        pytest.param(
            "default",
            "Original [title](https://first.invalid).",
            "first",
            "second",
            True,
            id="link-target",
        ),
        pytest.param(
            "default",
            "Original **title** here.",
            "Original",
            "<button>Changed</button>",
            True,
            id="active-html",
        ),
        pytest.param(
            "default",
            "Original title here.\nOther prose.",
            "here.",
            "here.  ",
            True,
            id="hard-break",
        ),
    ],
)
async def test_source_heading_edit_preserves_automatic_permission(
    world, header, body, old_text, new_text, renew
):
    publisher = await world.spawn()
    recipient = await world.spawn() if body.startswith("#") else publisher
    draft = await tool(publisher, "create", title="Original heading")
    path = Path(draft["paths"]["artifact.md"])
    original = path.read_bytes()
    assert original == b"---\nstyles: extend\n---\n\n# Original heading\n"
    yaml = original[: original.index(b"# Original")] if header != "none" else b""
    original = yaml + (body + "\n").encode()
    if header == "crlf":
        original = original.replace(b"\n", b"\r\n")
    path.write_bytes(original)
    sent = await tool(publisher, "send", id=draft["id"], request_id=request())
    address = {"log_id": publisher.log_id, "artifact_id": draft["id"]}

    async with Browser(browser_node(world)) as browser:
        initial = value(await call(browser, "messages", address))
        selected = initial
        if recipient is not publisher:
            selected = value(
                await call(
                    browser,
                    "message.settings",
                    address,
                    version=initial["version"],
                    recipient=recipient.log_id,
                )
            )
        automatic = value(
            await call(
                browser,
                "message.settings",
                address,
                version=selected["version"],
                permission="automatic",
            )
        )
        assert automatic["permission"] == "automatic"
        assert automatic["recipient"] == recipient.log_id
        start = original.index(old_text.encode())
        end = start + len(old_text.encode())
        edited = value(
            await browser.call(
                "canvas.source.edit",
                **address,
                base=sent["revision"],
                request_id=request(),
                patches=[
                    {
                        "file": "artifact.md",
                        "start_byte": start,
                        "end_byte": end,
                        "text": new_text,
                    }
                ],
            )
        )
        assert edited["revision"] == sent["revision"] + 1
        source = value(await browser.call("canvas.source.read", **address))
        expected = original[:start] + new_text.encode() + original[end:]
        after = value(await call(browser, "messages", address))
        print(
            json.dumps(
                {
                    "range": [start, end],
                    "before_bytes": repr(original),
                    "after_bytes": repr(source["files"]["artifact.md"].encode()),
                    "revision": source["revision"],
                    "before": automatic,
                    "after": after,
                },
                ensure_ascii=False,
            )
        )
        assert source["revision"] == edited["revision"]
        assert source["files"]["artifact.md"].encode() == expected
        expected_policy = automatic
        if renew:
            expected_policy = {
                **automatic,
                "permission": "manual",
                "version": automatic["version"] + 1,
                "behavior": edited["revision"],
            }
        assert after == expected_policy


async def test_script_message_owner_acceptance_and_revision_fencing(world):
    await exercise_script_message_fencing(world)


@pytest.mark.parametrize("failure", ["lost-ack", "lost-ack-replay", "before-accept"])
async def test_automatic_rate_after_inbox_error(world, monkeypatch, failure):
    from aegis import canvas_messages

    clock = [1000.0]
    monkeypatch.setattr(canvas_messages, "time", SimpleNamespace(time=lambda: clock[0]))
    owner, recipient = await world.spawn(), await world.spawn()
    recipient_id = recipient.log_id
    address, _ = await publish(owner, "Automatic inbox errors")
    accepted_mounts = {}

    async def activate(host):
        mount, _ = await start(host, address)
        assert (
            value(await call(host, "activate", mount, outcome="ready"))["status"]
            == "ok"
        )
        return mount

    async def send(host, mount, key):
        result = value(
            await call(
                host,
                "message.send",
                mount,
                request_id=key,
                data={"sample": key},
                gesture="none",
                recipient=recipient_id,
                version=settings["version"],
                revision=1,
            )
        )
        print(failure, clock[0], mount["mount_id"], key, result)
        return result

    async def receipt(host, key):
        return value(
            await call(
                host, "message.receipt", address, request_id=key, recipient=recipient_id
            )
        )

    def verify_receipt(saved, key, mount):
        assert saved == {
            "id": key,
            "owner": owner.log_id,
            "artifact_id": address["artifact_id"],
            "mount_id": mount,
            "recipient": recipient_id,
            "executing_revision": 1,
            "published_revision": 1,
        }

    def limited(seconds):
        return {"status": "rejected", "reason": "rate_limited", "retryAfter": seconds}

    async def verify_deliveries():
        def rows():
            return [row for row in recipient.entries() if row["kind"] == "inbox"]

        await until(lambda: len(rows()) >= len(accepted_mounts))
        await until(lambda: not recipient.in_turn)
        assert not recipient.held
        assert len(rows()) == len(accepted_mounts)
        for row, (key, mount) in zip(rows(), accepted_mounts.items(), strict=True):
            header, saved, body = row["md"].splitlines()
            assert header == f"> from canvas:{address['artifact_id']} · {key} · script"
            verify_receipt(json.loads(saved), key, mount)
            assert json.loads(body) == {"sample": key}
            print("delivered", row["md"])

    async with (
        Browser(browser_node(world)) as left,
        Browser(browser_node(world)) as right,
    ):
        first, second = await activate(left), await activate(right)
        settings = value(await call(left, "messages", address))
        settings = value(
            await call(
                left,
                "message.settings",
                address,
                version=settings["version"],
                recipient=recipient_id,
            )
        )
        settings = value(
            await call(
                left,
                "message.settings",
                address,
                version=settings["version"],
                permission="automatic",
            )
        )
        original = recipient.accept_durable_inbox

        def fail(header, body, **kwargs):
            if failure != "before-accept":
                original(header, body, **kwargs)
            raise OSError("synthetic inbox error")

        key = request()
        with monkeypatch.context() as fault:
            fault.setattr(recipient, "accept_durable_inbox", fail)
            assert await send(left, first, key) == {
                "status": "rejected",
                "reason": "inbox_unavailable",
            }
        if failure == "before-accept":
            missing = await receipt(left, key)
            assert missing == {"status": "rejected", "reason": "no_receipt"}
            assert not recipient.held
            key = request()
            assert await send(right, second, key) == {
                "status": "accepted",
                "receipt": key,
            }
            accepted_mounts[key] = second["mount_id"]
        else:
            accepted_mounts[key] = first["mount_id"]
            if failure == "lost-ack-replay":
                clock[0] += 30
                found = await receipt(left, key)
                assert found["status"] == "accepted"
                verify_receipt(found["receipt"], key, first["mount_id"])
                print("recovered receipt", found)
                assert await send(left, first, key) == {
                    "status": "accepted",
                    "receipt": key,
                }
        excess = request()
        assert await send(right, second, excess) == limited(1060 - int(clock[0]))
        assert await receipt(right, excess) == {
            "status": "rejected",
            "reason": "no_receipt",
        }
        await verify_deliveries()

    await world.restart()
    recipient = world.app.sessions.open(recipient_id)
    async with Browser(browser_node(world)) as reopened:
        mount = await activate(reopened)
        clock[0] = 1059.0
        assert await send(reopened, mount, request()) == limited(1)
        await verify_deliveries()
        clock[0] = 1060.0
        next_key = request()
        assert await send(reopened, mount, next_key) == {
            "status": "accepted",
            "receipt": next_key,
        }
        accepted_mounts[next_key] = mount["mount_id"]
        assert await send(reopened, mount, request()) == limited(60)
        await verify_deliveries()


async def exercise_script_message_fencing(world, *, clock=None):
    publisher = await world.spawn()
    destination = await world.spawn()
    address, _ = await publish(publisher, "Script delivery")

    async with (
        Browser(browser_node(world)) as left,
        Browser(browser_node(world)) as right,
    ):

        async def edit(base, file, text, end=0):
            return value(
                await left.call(
                    "canvas.source.edit",
                    **address,
                    base=base,
                    request_id=request(),
                    patches=[
                        {"file": file, "start_byte": 0, "end_byte": end, "text": text}
                    ],
                )
            )["revision"]

        old = "---\nstyles: extend\n---\n\n# Script delivery\n"
        for revision in range(1, 20):
            new = f"# Revision {revision + 1}."
            assert await edit(revision, "artifact.md", new, len(old)) == revision + 1
            old = new

        a, _ = await start(left, address)
        b, _ = await start(right, address)
        for browser, mount in ((left, a), (right, b)):
            assert (
                value(await call(browser, "activate", mount, outcome="ready"))["status"]
                == "ok"
            )

        async def settings(browser=left):
            return value(await call(browser, "messages", address))

        async def change(**options):
            return value(
                await call(
                    left,
                    "message.settings",
                    address,
                    version=(await settings())["version"],
                    **options,
                )
            )

        async def send(browser, mount, settings, revision=20, **options):
            params = {
                "request_id": request(),
                "data": {"sample": False},
                "gesture": "none",
                "recipient": settings["recipient"],
                "version": settings["version"],
                "revision": revision,
                **options,
            }
            return value(await call(browser, "message.send", mount, **params))

        initial = await settings()
        assert initial["recipient"] == publisher.log_id
        assert initial["permission"] == "manual"
        assert (await send(left, a, initial))["reason"] == "gesture_required"
        selected = await change(recipient=destination.log_id)
        assert (await send(left, a, initial, gesture="verified"))[
            "reason"
        ] == "recipient_changed"
        assert await edit(20, "artifact.js", "/* changed behavior */") == 21
        automatic = await change(permission="automatic")
        assert (await send(left, a, automatic))["reason"] == "gesture_required"
        delayed = await send(left, a, automatic, gesture="verified")
        assert delayed["status"] == "accepted"
        actual = value(
            await call(
                left,
                "message.receipt",
                address,
                request_id=delayed["receipt"],
                recipient=selected["recipient"],
            )
        )["receipt"]
        assert (actual["executing_revision"], actual["published_revision"]) == (20, 21)
        print("Deferred receipt", actual)

        fresh, _ = await start(right, address)
        assert (
            value(await call(right, "activate", fresh, outcome="ready"))["status"]
            == "ok"
        )
        key = request()
        reply, excess = await asyncio.gather(
            send(right, fresh, automatic, 21, request_id=key),
            send(right, fresh, automatic, 21),
        )
        assert reply["status"] == "accepted"
        current_receipt = value(
            await call(
                right,
                "message.receipt",
                address,
                request_id=key,
                recipient=destination.log_id,
            )
        )["receipt"]
        assert (
            current_receipt["executing_revision"],
            current_receipt["published_revision"],
        ) == (21, 21)
        print("Reloaded receipt", current_receipt)
        assert excess["reason"] == "rate_limited" and 0 < excess["retryAfter"] <= 60
        assert await send(right, fresh, automatic, 21, request_id=key) == reply
        await until(
            lambda: sum(row["kind"] == "inbox" for row in destination.entries()) == 2
        )
        assert not any(row["kind"] == "inbox" for row in publisher.entries())

        assert await edit(21, "artifact.md", "# Revised prose.", len(old)) == 22
        assert (await settings(right))["permission"] == "automatic"
        pair = {"base": 21, "target": 22}
        assert (
            value(await call(right, "adopt", fresh, phase="prepare", **pair))["status"]
            == "ok"
        )
        assert (await send(right, fresh, automatic, 21))[
            "reason"
        ] == "revision_transition"
        assert (
            value(await call(right, "adopt", fresh, phase="cancel", **pair))["status"]
            == "ok"
        )
        if clock is not None:
            clock[0] += 59
        still_limited = await send(right, fresh, automatic, 21)
        assert still_limited["reason"] == "rate_limited"
        if clock is not None:
            assert still_limited["retryAfter"] == 1
            clock[0] += 1
            assert sum(row["kind"] == "inbox" for row in destination.entries()) == 2
            recovery = await send(right, fresh, automatic, 21)
            assert recovery["status"] == "accepted"
            assert recovery["receipt"] != reply["receipt"]
            await until(
                lambda: (
                    sum(row["kind"] == "inbox" for row in destination.entries()) == 3
                )
            )
            print(
                "Automatic limit at 59 seconds and fresh receipt at 60",
                still_limited,
                recovery,
            )
        assert (
            value(await call(right, "adopt", fresh, phase="prepare", **pair))["status"]
            == "ok"
        )
        assert (
            value(await call(right, "adopt", fresh, phase="confirm", **pair))[
                "executing_revision"
            ]
            == 22
        )

        assert (
            await edit(
                22,
                "artifact.md",
                "<button>New control</button>",
                len("# Revised prose."),
            )
            == 23
        )
        assert (await settings(right))["permission"] == "manual"
        await change(permission="automatic")
        assert await edit(23, "artifact.css", "button { display: none; }") == 24
        assert (await settings(right))["permission"] == "manual"
        await change(permission="automatic")
        assert (await change(recipient=publisher.log_id))["permission"] == "manual"
        await change(permission="disabled")
        assert (
            await edit(
                24, "artifact.js", "/* more behavior */", len("/* changed behavior */")
            )
            == 25
        )
        assert (await send(right, fresh, await settings(), 22, gesture="verified"))[
            "reason"
        ] == "disabled"
        assert (await settings(right))["permission"] == "disabled"
        await change(permission="automatic")
        restored = value(
            await left.call(
                "canvas.source.restore",
                **address,
                base=25,
                revision=20,
                request_id=request(),
            )
        )
        assert (
            restored["revision"] == 26
            and (await settings(right))["permission"] == "manual"
        )
        await change(recipient=destination.log_id)
        await world.app.sessions.close(destination.log_id)
        # Reconstruct a lost owner checkpoint after the recipient accepted.
        ledger = canvas_v5.path_for(
            publisher.state_root, publisher.log_id, address["artifact_id"]
        )
        stored = json.loads(ledger.read_text())
        del stored["script_messages"][delayed["receipt"]]["accepted"]
        canvas_v5.save(ledger, stored)
        assert (await send(right, fresh, await settings(), 22, gesture="verified"))[
            "reason"
        ] == "recipient_unavailable"
        assert (
            value(
                await call(
                    left,
                    "message.receipt",
                    address,
                    request_id=delayed["receipt"],
                    recipient=destination.log_id,
                )
            )["receipt"]
            == actual
        )
        await call(right, "unmount", fresh)
        assert (await send(right, fresh, await settings(), 22))[
            "reason"
        ] == "stale_mount"
        print(
            "Accepted inbox rows",
            [row["title"] for row in destination.entries() if row["kind"] == "inbox"],
        )


async def test_source_manifest_excludes_current_host_policy(world, origins):
    origins.inject(world.app)
    publisher, destination = await world.spawn(), await world.spawn()
    draft = await tool(publisher, "create", title="Policy metadata")
    send = {"id": draft["id"], "request_id": request()}
    first = await tool(publisher, "send", **send)
    address = {"log_id": publisher.log_id, "artifact_id": draft["id"]}
    agent_address = {"owner": publisher.log_id, "id": draft["id"]}
    fields = {"recipient", "message_permission", "network_origins"}

    async with Browser(browser_node(world)) as host:
        initial = value(await call(host, "messages", address))
        assert (initial["recipient"], initial["permission"]) == (
            publisher.log_id,
            "manual",
        )
        assert value(await call(host, "grants", address))["origins"] == []
        changed = value(
            await call(
                host,
                "message.settings",
                address,
                version=initial["version"],
                recipient=destination.log_id,
                permission="disabled",
            )
        )
        await grant(host, address, origins.first)
        restored = await tool(
            publisher,
            "restore",
            **agent_address,
            base=1,
            revision=1,
            request_id=request(),
        )
        assert restored["revision"] == 2
        old = value(await host.call("canvas.source.read", **address, revision=1))
        peer = await tool(destination, "read", **agent_address)
        _, mounted = await start(host, address)
        assert value(await call(host, "messages", address)) == changed
        assert changed["recipient"] == destination.log_id
        assert changed["permission"] == "disabled"
        assert value(await call(host, "grants", address))["origins"] == [origins.first]
        assert mounted["network_origins"] == [origins.first]
        assert (old["revision"], old["published_revision"]) == (1, 2)
        assert old["files"] == first["files"] == peer["files"]
        assert await tool(publisher, "send", **send) == first
        print(
            "Current host policy",
            changed["recipient"],
            changed["permission"],
            mounted["network_origins"],
        )
        print(
            "Historical source policy fields",
            {key: old[key] for key in fields & old.keys()},
        )
        print(
            "Peer source policy fields",
            {key: peer[key] for key in fields & peer.keys()},
        )
        assert fields.isdisjoint(old)
        assert fields.isdisjoint(peer)
        assert {"recipient", "message_permission"}.isdisjoint(mounted)


async def test_restore_requires_the_displayed_published_revision(world):
    agent = await world.spawn()
    address, first = await publish(agent, "Recovery after repair")
    aid = address["artifact_id"]
    async with Browser(browser_node(world)) as browser:
        ready, original = await start(browser, address)
        assert (
            value(await call(browser, "activate", ready, outcome="ready"))["status"]
            == "ok"
        )
        write(first["copy"], "artifact.js", "throw Error('failed');")
        broken = await tool(agent, "update", id=aid, base=1, request_id=request())
        failed, displayed = await start(browser, address)
        assert (
            value(await call(browser, "activate", failed, outcome="failed"))["status"]
            == "recovery_required"
        )
        write(broken["copy"], "artifact.js", "// repaired")
        write(broken["copy"], "artifact.md", "Repaired text")
        repaired = await tool(agent, "update", id=aid, base=2, request_id=request())
        assert repaired["revision"] == 3

        for params in ({}, {"expected_revision": displayed["published_revision"]}):
            stale = value(
                await call(browser, "recover", failed, action="restore", **params)
            )
            assert stale == {"status": "stale_revision", "published_revision": 3}
        fresh, latest = await start(browser, address)
        assert latest["recovery"]["revision"] == 2
        assert latest["state_version"] == displayed["state_version"]
        current = value(await browser.call("canvas.source.read", **address))
        assert current["revision"] == latest["published_revision"] == 3
        assert current["files"]["artifact.js"] == "// repaired"
        assert current["files"]["artifact.md"] == "Repaired text"

        restored = value(
            await call(
                browser,
                "recover",
                fresh,
                action="restore",
                expected_revision=latest["published_revision"],
            )
        )
        assert restored == {"status": "ok", "published_revision": 4}
        current = value(await browser.call("canvas.source.read", **address))
        assert current["files"] == original["files"]
        assert current["history"][-1]["restored_from"] == 1


@pytest.mark.parametrize(
    "fields",
    [
        "%YAML 1.3",
        'styles: replace\nbad: "\\U00110000"',
        "key: " + "[" * 1200,
        "? [[a]]\n: foo",
    ],
    ids=["unsupported-version", "invalid-escape", "excessive-nesting", "nested-key"],
)
async def test_unsupported_header_is_literal_and_correctable(world, fields):
    owner = await world.spawn()
    draft = await tool(owner, "create", title="Unsupported header")
    md = "artifact.md"
    original = f"---\n{fields}\n---\nHello"
    write(draft, md, original)
    sent = await tool(owner, "send", id=draft["id"], request_id=request())
    assert sent["revision"] == 1
    address = {"log_id": owner.log_id, "artifact_id": draft["id"]}
    async with Browser(browser_node(world)) as browser:
        source = value(await browser.call("canvas.source.read", **address))
        assert source["files"][md] == original
        assert source["presentation"] == {"start_byte": 0, "styles": "extend"}
        _, mounted = await start(browser, address)
        assert mounted["presentation"] == {"markdown": original, "styles": "extend"}
        initial = value(await call(browser, "messages", address))
        automatic = value(
            await call(
                browser,
                "message.settings",
                address,
                version=initial["version"],
                permission="automatic",
            )
        )
        assert automatic["permission"] == "automatic"
        edited = value(
            await browser.call(
                "canvas.source.edit",
                **address,
                base=1,
                request_id=request(),
                patches=[
                    dict(
                        file=md,
                        start_byte=0,
                        end_byte=len(original.encode()),
                        text="Hello",
                    )
                ],
            )
        )
        assert edited == {"status": "ok", "revision": 2}
        current = value(await browser.call("canvas.source.read", **address))
        assert current["files"][md] == "Hello"
        after = value(await call(browser, "messages", address))
        assert after["permission"] == "manual" and after["behavior"] == 2
