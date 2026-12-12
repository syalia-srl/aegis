"""Render a stable crop of an annotated file for the agent.

Annotation messages carry addresses only (normalized region, PDF page, CSS
selector). ``annotation.view`` opens the file at a fixed size, independent of
the person's pane, and returns a PNG path the agent can read. It covers the
same kinds the person can mark: image, PDF and HTML.
"""

from __future__ import annotations

import base64
import mimetypes
import os
import stat
import time
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

from pydantic import BaseModel, Field

from . import attachments, files, pdfjs
from .fs_paths import Place, resolve
from .ops import Caller, OpError

if TYPE_CHECKING:
    from playwright.async_api import Page, Route

    from .app import App

# Fixed render size so a crop does not depend on the person's pane.
VIEW_W, VIEW_H = 1280, 800
PDF_SCALE = 1.25


class Clip(TypedDict):
    x: float
    y: float
    width: float
    height: float


class Region(BaseModel):
    model_config = {"extra": "forbid"}
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(ge=0, le=1)
    height: float = Field(ge=0, le=1)


class AnnotationView(BaseModel):
    model_config = {"extra": "forbid"}
    path: str = Field(description="A file under the config root the person annotated.")
    page: int | None = Field(
        None, ge=1, description="PDF page number; defaults to 1 for a PDF."
    )
    css: str | None = Field(
        None,
        description="CSS selector for an HTML element annotation (locator.css).",
    )
    region: Region | None = Field(
        None,
        description="Normalized 0–1 box on the image, PDF page, or HTML viewport.",
    )


def _clip(box: dict[str, float], region: Region) -> Clip:
    return {
        "x": float(box["x"] + region.x * box["width"]),
        "y": float(box["y"] + region.y * box["height"]),
        "width": float(max(1.0, region.width * box["width"])),
        "height": float(max(1.0, region.height * box["height"])),
    }


HTML_HOST = "annotation.invalid"
HTML_ORIGIN = f"https://{HTML_HOST}"
HTML_CSP = (
    "sandbox allow-same-origin; default-src 'none'; base-uri 'none'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self' data:; media-src 'self' data:"
)
HTML_RESOURCES = {
    "stylesheet": "text/css",
    "image": "image/",
    "font": "font/",
    "media": ("audio/", "video/"),
}
# Routing handles HTTP requests. Disable speculative DNS and send any network
# traffic outside routing to a proxy whose name Chromium cannot resolve.
HTML_BROWSER_ARGS = (
    "--disable-dns-prefetch",
    "--host-resolver-rules=MAP * ~NOTFOUND",
    "--proxy-server=http://annotation-proxy.invalid:9",
    "--proxy-bypass-list=<-loopback>",
)


def _read_html_file(root: Path, path: Path) -> bytes:
    """Open the already resolved path without following replacement symlinks."""
    dirs = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = path.relative_to(root).parts
    with ExitStack() as stack:
        parent = os.open(root, dirs)
        stack.callback(os.close, parent)
        for part in parts[:-1]:
            parent = os.open(part, dirs, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError("HTML rendering requires a regular file")
            return stream.read()


async def _load_html(page: Page, place: Place, rel: str) -> None:
    root = place.root.resolve()
    document = quote(Path(rel).as_posix(), safe="/")
    document_url = f"{HTML_ORIGIN}/{document}"
    body = _read_html_file(root, resolve(root, place.guard, rel))
    document_served = False

    async def serve(route: Route) -> None:
        nonlocal document_served
        request = route.request
        url = urlsplit(request.url)
        if url.scheme != "https" or url.netloc != HTML_HOST or request.method != "GET":
            await route.abort()
            return
        if request.resource_type == "document":
            if document_served or request.url != document_url:
                await route.abort()
                return
            document_served = True
            await route.fulfill(
                content_type="text/html; charset=utf-8",
                headers={"Content-Security-Policy": HTML_CSP},
                body=body.decode("utf-8", errors="replace"),
            )
            return

        allowed_mime = HTML_RESOURCES.get(request.resource_type)
        if allowed_mime is None:
            await route.abort()
            return
        try:
            asset = resolve(root, place.guard, unquote(url.path.removeprefix("/")))
            mime = mimetypes.guess_type(asset.name)[0]
            if mime is None or not mime.startswith(allowed_mime):
                await route.abort()
                return
            data = _read_html_file(root, asset)
        except (OpError, OSError, ValueError, RuntimeError):
            await route.abort()
            return
        await route.fulfill(
            content_type=mime,
            headers={"X-Content-Type-Options": "nosniff"},
            body=data,
        )

    await page.context.route("**/*", serve)
    await page.goto(document_url, wait_until="load")


async def _render_pdf(page: Page, path: Path, p: AnnotationView, dest: Path) -> None:
    # Serve this document and the installed renderer inside Chromium's context.
    # Headless Chromium treats a direct PDF navigation as a download.
    origin = "https://annotation.invalid"
    root = pdfjs.root().resolve()

    async def serve(route: Route) -> None:
        requested = urlsplit(route.request.url)
        if f"{requested.scheme}://{requested.netloc}" != origin:
            await route.abort()
            return
        if requested.path == "/":
            await route.fulfill(
                content_type="text/html",
                body='<body style="margin:0"><canvas style="display:block"></canvas>',
            )
            return
        if requested.path == "/document.pdf":
            await route.fulfill(path=path, content_type="application/pdf")
            return
        asset = (root / unquote(requested.path).lstrip("/")).resolve()
        if not asset.is_relative_to(root) or not asset.is_file():
            await route.fulfill(status=404)
            return
        await route.fulfill(path=asset)

    await page.context.route("**/*", serve)
    await page.goto(origin)
    box = await page.evaluate(
        """async ({number, scale}) => {
            const pdfjs = await import("/build/pdf.mjs");
            pdfjs.GlobalWorkerOptions.workerSrc = "/build/pdf.worker.mjs";
            const pdf = await pdfjs.getDocument({
                url: "/document.pdf",
                cMapUrl: "/web/cmaps/",
                standardFontDataUrl: "/web/standard_fonts/",
                iccUrl: "/web/iccs/",
                wasmUrl: "/web/wasm/",
            }).promise;
            if (number > pdf.numPages) {
                return {pages: pdf.numPages};
            }
            const sheet = await pdf.getPage(number);
            const viewport = sheet.getViewport({scale});
            const canvas = document.querySelector("canvas");
            canvas.width = Math.ceil(viewport.width);
            canvas.height = Math.ceil(viewport.height);
            await sheet.render({canvas, viewport}).promise;
            return {x: 0, y: 0, width: canvas.width, height: canvas.height};
        }""",
        {"number": p.page or 1, "scale": PDF_SCALE},
    )
    if "pages" in box:
        raise OpError("bad_params", f"PDF has {box['pages']} pages")
    await page.set_viewport_size({"width": box["width"], "height": box["height"]})
    await page.screenshot(
        path=str(dest), clip=_clip(box, p.region) if p.region else box
    )


def register_annotation_ops(app: App) -> None:
    r = app.registry

    def out_dir(caller: Caller) -> Path:
        log_id = caller.log_id or ""
        if not log_id:
            raise OpError("no_session", "annotation.view needs a session")
        box = (
            attachments.ensure_inbox(app.roots.state_root, log_id) / "annotation-views"
        )
        box.mkdir(parents=True, exist_ok=True)
        return box

    def file_of(place: Place, rel: str) -> tuple[Path, str]:
        path = resolve(place.root, place.guard, rel)
        if not path.is_file():
            raise OpError("not_found", f"{rel} is not a file")
        _mime, preview = files.classify(path)
        if preview not in ("image", "pdf", "html"):
            raise OpError(
                "unsupported",
                f"{rel} is {preview}; annotation.view takes image, PDF or HTML",
            )
        return path, preview

    async def render(
        place: Place, path: Path, preview: str, p: AnnotationView, dest: Path
    ) -> None:
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise OpError(
                "browser_unavailable",
                "playwright is not installed; install it and run "
                "playwright install chromium",
            ) from e

        async with async_playwright() as pw:
            static_html = preview == "html"
            browser = await pw.chromium.launch(
                args=HTML_BROWSER_ARGS if static_html else None
            )
            try:
                page = await browser.new_page(
                    viewport={"width": VIEW_W, "height": VIEW_H},
                    java_script_enabled=not static_html,
                    offline=static_html,
                    service_workers="block" if static_html else "allow",
                )
                if preview == "image":
                    mime = mimetypes.guess_type(path.name)[0] or "image/png"
                    data = base64.b64encode(path.read_bytes()).decode("ascii")
                    await page.set_content(
                        f'<img id="a" src="data:{mime};base64,{data}" '
                        'style="display:block;max-width:none">'
                    )
                    img = page.locator("#a")
                    await img.wait_for(state="visible", timeout=15_000)
                    box = await img.bounding_box()
                    if not box or box["width"] < 1 or box["height"] < 1:
                        raise OpError("view_failed", "could not measure the image")
                    measured = cast(dict[str, float], box)
                    clip: Clip = (
                        _clip(measured, p.region)
                        if p.region
                        else {
                            "x": float(measured["x"]),
                            "y": float(measured["y"]),
                            "width": float(measured["width"]),
                            "height": float(measured["height"]),
                        }
                    )
                    await page.screenshot(path=str(dest), clip=clip)
                    return
                if preview == "html":
                    await _load_html(page, place, p.path)
                    if p.css:
                        loc = page.locator(p.css).first
                        try:
                            await loc.wait_for(state="visible", timeout=10_000)
                        except Exception as e:
                            raise OpError(
                                "not_found", f"nothing matches {p.css}"
                            ) from e
                        await loc.screenshot(path=str(dest), timeout=10_000)
                        return
                    if p.region:
                        await page.screenshot(
                            path=str(dest),
                            clip={
                                "x": p.region.x * VIEW_W,
                                "y": p.region.y * VIEW_H,
                                "width": max(1.0, p.region.width * VIEW_W),
                                "height": max(1.0, p.region.height * VIEW_H),
                            },
                        )
                        return
                    await page.screenshot(path=str(dest), full_page=False)
                    return
                await _render_pdf(page, path, p, dest)
            finally:
                await browser.close()

    @r.op(
        "annotation.view",
        AnnotationView,
        agent=True,
        read=True,
        access="read",
    )
    async def view(p: AnnotationView, caller: Caller):
        """Save a PNG of an annotated place at a fixed size, independent of
        the person's pane. Pass the file and its region, PDF page, or HTML
        css from the annotation JSON; read the returned path to see it."""
        place = app.place_of(caller)
        path, preview = file_of(place, p.path)
        if p.css and preview != "html":
            raise OpError("bad_params", "css applies only to HTML files")
        if p.page is not None and preview != "pdf":
            raise OpError("bad_params", "page applies only to PDF files")
        if preview == "pdf" and not pdfjs.installed():
            raise OpError(
                "pdfjs_unavailable", "Install PDF rendering with aegis pdfjs install"
            )
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = out_dir(caller) / f"{stamp}-{uuid4().hex}-{path.stem}.png"
        try:
            await render(place, path, preview, p, dest)
        except OpError:
            raise
        except Exception as e:
            raise OpError("view_failed", str(e).splitlines()[0]) from None
        return {"path": str(dest), "kind": preview}
