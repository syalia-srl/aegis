"""annotation.view: a fixed-size crop of an annotated image, PDF or HTML."""

import json
from pathlib import Path
from struct import unpack

import pytest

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

HTML = """<!doctype html><title>t</title>
<body><h1 id="hero">Hello</h1><p class="note">body</p></body>
"""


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


@pytest.mark.slow
async def test_annotation_view_shots_an_html_element(app, tmp_path):
    (tmp_path / "page.html").write_text(HTML)
    lid = await spawn(app)
    agent = Caller("agent", log_id=lid)
    out = await app.registry.call(
        "annotation.view",
        {"path": "page.html", "css": "#hero"},
        agent,
    )
    assert out["kind"] == "html"
    assert Path(out["path"]).is_file()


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
