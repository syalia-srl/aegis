"""annotation.view: a fixed-size crop of an annotated image, PDF or HTML."""

import json
import zlib
from pathlib import Path
from struct import unpack
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import Browser, BrowserContext

from aegis.app import App
from aegis.ops import Caller, OpError
from aegis.roots import make_roots

from .test_agents import mcp, turn, world  # noqa: F401
from .test_browser import PNG

CONFIG = (
    "default_agent: opus\n"
    "agents:\n"
    "  opus: {harness: claude-code, model: opus, effort: high, permission: full}\n"
)


@pytest.fixture
async def app(tmp_path, fake_claude):
    (tmp_path / ".aegis.yaml").write_text(CONFIG)
    a = App(make_roots(tmp_path, None), claude_bin=fake_claude, interrupt_timeout=0.5)
    await a.boot()
    yield a
    await a.shutdown()


async def spawn(app) -> str:
    return (await app.registry.call("session.spawn", {"agent": "opus"}))["log_id"]


@pytest.mark.slow
async def test_annotation_view_crops_an_image_at_a_fixed_size(app, tmp_path):
    (tmp_path / "chart.png").write_bytes(PNG)
    lid = await spawn(app)
    agent = Caller("agent", log_id=lid)
    out = await app.registry.call(
        "annotation.view",
        {
            "path": "chart.png",
            "region": {"x": 0, "y": 0, "width": 1, "height": 1},
        },
        agent,
    )
    path = Path(out["path"])
    assert out["kind"] == "image"
    assert path.is_file() and path.suffix == ".png"
    assert path.stat().st_size > 20
    assert path.parent.name == "annotation-views"


def _png_corner(path: Path):
    png = path.read_bytes()
    width, height, depth, color = unpack(">IIBB", png[16:26])
    assert depth == 8 and color in (2, 6)
    chunks = []
    offset = 8
    while offset < len(png):
        size, kind = unpack(">I4s", png[offset : offset + 8])
        if kind == b"IDAT":
            chunks.append(png[offset + 8 : offset + 8 + size])
        offset += size + 12
    # The first pixel has no preceding pixel or row for any PNG filter.
    rgb = tuple(zlib.decompress(b"".join(chunks))[1:4])
    return (width, height), rgb


@pytest.mark.slow
async def test_annotation_view_shots_a_static_html_element(
    world,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    docs = tmp_path / "docs"
    docs.mkdir()
    styles = tmp_path / "styles"
    styles.mkdir()
    (styles / "main.css").write_text(
        "#hero { width:73px; height:41px; background: red url(pixel.svg); }"
    )
    (styles / "pixel.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="73" height="41">'
        '<rect width="73" height="41" fill="#1264a2"/></svg>'
    )
    (docs / "page.html").write_text(
        '<!doctype html><link rel="stylesheet" href="../styles/main.css">'
        '<link rel="stylesheet" href="../guard.css"><div id="hero"></div>'
    )
    (tmp_path / "cycle.css").symlink_to("cycle.css")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.css"
    outside.write_text("/* inert */")
    (tmp_path / "outside.css").symlink_to(outside)
    (tmp_path / "guard.css").symlink_to(world.app.roots.state_root / "private.css")
    (world.app.roots.state_root / "private.css").write_text(
        "#hero { width: 10px; height: 10px; }"
    )
    (tmp_path / ".git").mkdir(exist_ok=True)
    (tmp_path / ".git" / "hidden.css").write_text("/* inert */")
    (tmp_path / "git-link.css").symlink_to(".git/hidden.css")

    real_new_page = Browser.new_page
    real_route = BrowserContext.route

    async def new_page(self, **kwargs):
        assert kwargs["java_script_enabled"] is False
        assert kwargs["offline"] is True
        assert kwargs["service_workers"] == "block"
        return await real_new_page(self, **kwargs)

    async def register_route(self, pattern, handler):
        assert pattern == "**/*"
        for url, method, kind in [
            ("https://unrelated.invalid/style.css", "GET", "stylesheet"),
            ("file:///outside.css", "GET", "stylesheet"),
            ("https://annotation.invalid/styles/main.css", "POST", "stylesheet"),
            ("https://annotation.invalid/styles/main.css", "GET", "script"),
            ("https://annotation.invalid/docs/page.html?next", "GET", "document"),
            *[
                (f"https://annotation.invalid/{name}", "GET", "stylesheet")
                for name in (
                    "outside.css",
                    "guard.css",
                    "git-link.css",
                    "cycle.css",
                    "missing.css",
                    "styles%2F..%2Fstyles%2Fmain.css",
                )
            ],
        ]:
            route = SimpleNamespace(
                request=SimpleNamespace(url=url, method=method, resource_type=kind),
                abort=AsyncMock(),
                fulfill=AsyncMock(),
            )
            await handler(route)
            route.abort.assert_awaited_once()
            route.fulfill.assert_not_awaited()
        return await real_route(self, pattern, handler)

    monkeypatch.setattr(Browser, "new_page", new_page)
    monkeypatch.setattr(BrowserContext, "route", register_route)
    reviewer = await world.app.registry.call("session.spawn", {"agent": "reviewer"})
    session = world.session(reviewer["log_id"])

    for crop, size in [
        ({"css": "#hero"}, (73, 41)),
        ({"region": {"x": 0, "y": 0, "width": 0.25, "height": 0.5}}, (320, 400)),
        ({}, (1280, 800)),
    ]:
        reply = await turn(
            session, mcp("annotation_view", path="docs/page.html", **crop)
        )
        assert reply.startswith("mcp ok: "), reply
        out = json.loads(reply.removeprefix("mcp ok: "))
        assert out["kind"] == "html"
        dimensions, corner = _png_corner(Path(out["path"]))
        assert dimensions == size
        if crop.get("css"):
            assert corner == (18, 100, 162)


async def test_annotation_view_refuses_css_on_an_image(app, tmp_path):
    (tmp_path / "chart.png").write_bytes(PNG)
    lid = await spawn(app)
    with pytest.raises(OpError, match="css applies only"):
        await app.registry.call(
            "annotation.view",
            {"path": "chart.png", "css": "#x"},
            Caller("agent", log_id=lid),
        )


async def test_annotation_view_refuses_unsupported_kinds(app, tmp_path):
    (tmp_path / "note.txt").write_text("hi")
    lid = await spawn(app)
    with pytest.raises(OpError, match="unsupported"):
        await app.registry.call(
            "annotation.view",
            {"path": "note.txt"},
            Caller("agent", log_id=lid),
        )


@pytest.mark.slow
async def test_annotation_view_renders_and_crops_a_pdf_page(pdfjs, world, tmp_path):  # noqa: F811
    fixture = Path(__file__).with_name("report-annotation.pdf")
    (tmp_path / fixture.name).write_bytes(fixture.read_bytes())
    reviewer = await world.app.registry.call("session.spawn", {"agent": "reviewer"})
    session = world.session(reviewer["log_id"])

    async def render(page, region=None):
        reply = await turn(
            session, mcp("annotation_view", path=fixture.name, page=page, region=region)
        )
        assert reply.startswith("mcp ok: "), reply
        out = json.loads(reply.removeprefix("mcp ok: "))
        assert out["kind"] == "pdf"
        return Path(out["path"])

    first_path = await render(1)
    first = first_path.read_bytes()
    second_path = await render(2)
    second = second_path.read_bytes()
    assert second != first
    crop = await render(2, {"x": 0, "y": 0, "width": 0.5, "height": 0.5})
    width, height = unpack(">II", second[16:24])
    crop_width, crop_height = unpack(">II", crop.read_bytes()[16:24])
    assert abs(crop_width * 2 - width) <= 2
    assert abs(crop_height * 2 - height) <= 2
    assert first_path.read_bytes() == first
    assert second_path.read_bytes() == second


async def test_annotation_view_explains_how_to_enable_pdf(app, tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_PDFJS_DIR", str(tmp_path / "missing"))
    (tmp_path / "report.pdf").touch()
    with pytest.raises(OpError, match="aegis pdfjs install"):
        await app.registry.call(
            "annotation.view",
            {"path": "report.pdf"},
            Caller("agent", log_id=await spawn(app)),
        )
