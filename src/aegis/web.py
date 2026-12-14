"""HTTP and the one websocket.

Static files are public: they hold no secrets. The websocket is not, because
any page open in the browser can open a socket to localhost and would
otherwise be able to prompt an agent running with full permission. So a
socket must come from an allowed ``Host`` with a matching ``Origin`` (which
also stops DNS rebinding, where the attacker's name resolves to 127.0.0.1),
and must prove it holds the server's token within 5 s: in its ``hello``, or
as the HttpOnly cookie ``GET /?token=`` and ``POST /login`` set, so no script
on the page ever holds the token.

Behind a reverse proxy the browser sends the public name and an https origin,
which the loopback rule refuses. ``serve --origin https://dev.example`` names
one such origin: a socket is accepted when its ``Host`` is that origin's host
and its ``Origin`` is that origin, exactly. The token is still required.

A socket with no ``Origin`` comes from a program, never a browser, which always
sends one; it is accepted only as a link from another aegis server, whose
``hello`` says ``link: {server, user}`` and carries the token (links.py). A link
socket keys its subscriptions by ``sid``, so it can carry several to one
channel, may not open files on this server's desktop, and is not relayed on.

A browser message naming another ``server`` goes down the link to it; what
comes back gets ``server`` stamped on it. Agents' sent files on a linked server
are streamed through ``/via/<server>/files/…``.

The app's routes are relative, so a Python host can mount it under a prefix of
its own (``Server(prefix=...)``: ``srv.asgi``). Only the URLs it generates carry
the prefix: the page's asset links, the manifest, and the redirects. The MCP
routes stay on the Server's own loopback listener, because harness children
reach them at ``<base_url>/mcp``; the app a host mounts leaves them out, so
``<prefix>/mcp`` is not on the host's public origin. That listener serves its
own copy of the app, so a prefixed server's loopback page is not browsable; the
host serves the page under its prefix.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import time
import secrets
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from starlette.applications import Starlette
import httpx
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import exit as exit_
from . import chrome as chrome_
from . import files, fs_paths, pdfjs
from .app import App
from .channels import Sub
from .host_connection import DROP, RUNTIME_PREFIX, HostConnection, LinkedHosts
from .links import BOTH_WAYS_SINCE, PROTO, Backlink
from .ops import Caller, OpError
from .policy import Credential, Refused
from .policy_view import PolicyView
from .version import running
from .tokens import load_or_create_token  # noqa: F401 — cli and tests import it from here

log = logging.getLogger("aegis.web")

HELLO_TIMEOUT_S = 5.0
CLIENT_DIR = Path(__file__).parent / "client"
# The service worker lives outside CLIENT_DIR, so /static never serves it: it is
# served only from the root, where its scope is the whole client.
SERVICE_WORKER = Path(__file__).parent / "sw.js"
# The client's public entry, served at <prefix>/aegis.js. It lives outside
# CLIENT_DIR for the same reason: /static serves files from the URL they sit at,
# and a copy at /static/js/aegis.js would resolve its relative mount.js import
# to /static/js/static/js/mount.js.
ENTRY_MODULE = Path(__file__).parent / "aegis.js"


POINT_TAG = b'<script src="/static/js/pagepoint.js"></script>'


def inject_point(body: bytes) -> bytes:
    """An HTML page with the pointing script (js/pagepoint.js) before its last
    ``</body>``, or at its end. A tag, not the script inline: previews are
    cached as immutable, and a static script follows the client's version.
    Idempotent, so a page that already has it gets no second one."""
    if POINT_TAG in body:
        return body
    low = body.lower()
    at = low.rfind(b"</body>")
    # A "</body>" before the last </script> is inside a script's text (the
    # page left out its own, which HTML allows): the tag goes at the end.
    if at < 0 or at < low.rfind(b"</script>"):
        return body + POINT_TAG
    return body[:at] + POINT_TAG + body[at:]


def _canvas_shortcut() -> bytes:
    return (
        b"<script>"
        + (CLIENT_DIR / "js" / "canvas-shortcut.js").read_bytes()
        + b"</script>"
    )


CANVAS_SHORTCUT = _canvas_shortcut()


def _html_preview(body: bytes, headers: dict, canvas: bool = False) -> Response:
    if canvas:
        # The host accepts a bootstrap only from the first document in a fresh
        # Canvas frame. Its trusted script must execute before any author bytes.
        # A leading doctype stays first for standards mode. Keep a UTF-8 BOM, too.
        opening = body.removeprefix(b"\xef\xbb\xbf").lstrip()
        index = 3 if body.startswith(b"\xef\xbb\xbf") else 0
        if opening.lower().startswith(b"<!doctype") and b">" in opening:
            index = body.index(b">") + 1
        body = body[:index] + CANVAS_SHORTCUT + body[index:]
        headers["Cache-Control"] = "no-store"
    return Response(
        inject_point(body), media_type=headers.pop("Content-Type"), headers=headers
    )


class _FdStream(StreamingResponse):
    """A StreamingResponse that closes its descriptor when the response ends,
    however it ends: a generator that never started has no finally to run."""

    def __init__(self, fd: int, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.fd = fd

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            os.close(self.fd)


def _file_response(
    path: Path, download: bool, extra: dict | None = None, *, canvas: bool = False
):
    """A sent or a Files file: its bytes, under the headers files.py decides.
    An HTML preview gets the pointing script; a download is the file as it is."""
    headers = {**files.headers(path, download), **(extra or {})}
    if not download and files.classify(path)[1] == "html":
        return _html_preview(path.read_bytes(), headers, canvas)
    return FileResponse(path, media_type=headers.pop("Content-Type"), headers=headers)


def ws_protocol():
    """The websocket protocol ``aegis serve`` hands uvicorn: its own, with
    permessage-deflate at the standard 32 KB window. uvicorn's sans-I/O
    protocol, the default since 0.4x, offers a 4 KB window and memLevel 5,
    which compressed an idle client's frames 4 to 1 where 32 KB does 7 to 1
    (#525). The cost is about 300 KB of zlib state per open socket. An uvicorn
    without that protocol keeps its default, whose deflate takes the
    browser's offer."""
    try:
        from uvicorn.protocols.websockets.websockets_sansio_impl import (
            WebSocketsSansIOProtocol,
        )
    except ImportError:
        return "auto"
    from websockets.extensions.permessage_deflate import ServerPerMessageDeflateFactory
    from websockets.server import ServerProtocol

    class Protocol(WebSocketsSansIOProtocol):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            if self.config.ws_per_message_deflate:
                self.conn = ServerProtocol(
                    extensions=[ServerPerMessageDeflateFactory()],
                    max_size=self.config.ws_max_size,
                    logger=self.conn.logger,
                )

    return Protocol


def normalize_prefix(prefix: str) -> str:
    """A mount prefix as the URLs use it: ``""`` or one leading slash and no
    trailing one (``"/aegis"``). ``"/"``, ``""`` and a bare ``"aegis"`` all
    become one of those two forms."""
    path = "/" + str(prefix or "").strip().strip("/")
    return "" if path == "/" else path


# path -> (size, mtime_ns, sha256 of its bytes), so a manifest request re-reads
# only the files that changed. The client is about 4 MB; hashing all of it on
# every request would be waste, and the service worker only needs to know
# whether a file moved.
_hashes: dict[Path, tuple[int, int, str]] = {}


def _file_hash(path: Path, st: os.stat_result) -> str:
    """The content hash of ``path`` as it is now, cached by size and mtime."""
    seen = _hashes.get(path)
    if seen is None or seen[0] != st.st_size or seen[1] != st.st_mtime_ns:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        _hashes[path] = (st.st_size, st.st_mtime_ns, digest)
        return digest
    return seen[2]


def client_files(version: str, prefix: str = "") -> dict:
    """The client as a service worker keeps it: the shell files under CLIENT_DIR by
    the URL the page asks for it, with a content hash each, and a build id
    hashed from each file's path, size and mtime, the worker's own and the
    version, so a change to sw.js alone is a new build with a cache of its
    own. Computed per request: about two hundred ``stat`` calls, and an edit
    to the client while the server runs is a new build at once, which is what
    the browser's byte comparison of ``/sw.js`` needs to see. ``prefix`` is
    written into every URL, so a host mounts the same listing under its own
    path; the mount's default (``""``) is the standalone client."""
    prefix = normalize_prefix(prefix)
    h = hashlib.sha256(version.encode())
    files = []
    for path in sorted(CLIENT_DIR.rglob("*")):
        if (
            not path.is_file()
            or "__pycache__" in path.parts
            or path.name.startswith(".")
        ):
            continue
        rel = path.relative_to(CLIENT_DIR).as_posix()
        st = path.stat()
        h.update(f"{rel}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
        # Canvas apps load the isolated engine on demand. Its assets still
        # contribute to the client build identity.
        if rel.startswith("vendor/quickjs/"):
            continue
        files.append(
            {
                "url": f"{prefix}/"
                if rel == "index.html"
                else f"{prefix}/static/{rel}",
                "bytes": st.st_size,
                "hash": _file_hash(path, st),
            }
        )
    st = SERVICE_WORKER.stat()
    h.update(f"sw.js\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    return {
        "build": h.hexdigest()[:12],
        "version": version,
        "prefix": prefix,
        "files": files,
    }


# Close codes, in the 4000 range websockets leave to applications.
BAD_ORIGIN = 4403
BAD_TOKEN = 4401
NO_HELLO = 4408
BAD_PROTO = 4400

LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
COOKIE_MAX_AGE_S = 365 * 24 * 3600


def cookie_name(state_root: Path) -> str:
    """The session cookie's name. Cookies ignore ports, so two servers on one
    host would overwrite each other's under one name; this one is per state
    root, as the token is."""
    return "aegis_" + hashlib.sha256(str(state_root).encode()).hexdigest()[:8]


def sign_in_cookie(
    response: Response,
    request: Request | None,
    token: str,
    cookie: str,
    origins: Iterable[str] = (),
) -> Response:
    """``response`` carrying the session cookie with ``token``: HttpOnly, so no
    script on the page can read it; Secure behind an https origin.

    The same cookie the page's ``?token=`` sign-in sets (web.py's index), for a
    host whose own page hands the client a token from ``Server.token_for``: an
    HTTP fetch of a sent file or a page's frame cannot carry the websocket
    hello's token, so the browser needs the cookie too. A later token replaces
    it with another call.
    """
    public = {urlsplit(o).netloc: o for o in map(public_origin, origins)}
    if request is None:
        secure = any(o.startswith("https://") for o in public.values())
    else:
        origin = public.get(request.headers.get("host", ""), "")
        secure = origin.startswith("https://")
    response.set_cookie(
        cookie,
        token,
        max_age=COOKIE_MAX_AGE_S,
        path="/",
        httponly=True,
        samesite="strict",
        secure=secure,
    )
    return response


class PdfjsFiles(StaticFiles):
    """Mozilla's viewer, or a 404 that says how to get it. Plain StaticFiles
    answers 500 while its directory does not exist (check_config)."""

    async def __call__(self, scope, receive, send) -> None:
        if not pdfjs.installed():
            response = PlainTextResponse(
                "pdf.js is not installed: run `aegis pdfjs install`", 404
            )
            return await response(scope, receive, send)
        return await super().__call__(scope, receive, send)


class ClientFiles(StaticFiles):
    """The client's files, revalidated on every load (``no-cache`` plus the
    ETag Starlette already sends), so an edit to the client shows on the next
    reload instead of whenever the browser's heuristic cache expires."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


_LOG_FIELD = 200


def _capped(value: object) -> object:
    """``value``, or its first ``_LOG_FIELD`` characters and its size when it
    is longer. A 64 KB artifact submit logged whole could fill a stdout pipe
    nobody drained and block the server on its own log line (#277)."""
    text = value if isinstance(value, str) else repr(value)
    if len(text) <= _LOG_FIELD:
        return value
    return f"{text[:_LOG_FIELD]}… <{len(text)} chars>"


def _loggable(params: object) -> object:
    """Params as the log may see them: a token never reaches a log line, an
    upload's chunk is logged as its length, and every other field is capped."""
    if not isinstance(params, dict):
        return _capped(params)
    out = dict(params)
    data = out.get("data")
    out = {k: _capped(v) for k, v in out.items()}
    for masked in ("token", "secret"):
        if masked in out:
            out[masked] = "***"
    if isinstance(data, str):
        out["data"] = f"<{len(data)} chars>"
    return out


def public_origin(value: str) -> str:
    """``value`` as an origin, ``scheme://host[:port]``; ValueError if it is not one."""
    u = urlsplit(value.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError(f"{value!r} is not an http or https origin")
    if u.path not in ("", "/") or u.query or u.fragment:
        raise ValueError(
            f"{value!r} has a path or query; an origin is a scheme and a host"
        )
    return f"{u.scheme}://{u.netloc}"


def build_web(
    app: App,
    token: str,
    allowed_hosts: set[str],
    origins: Iterable[str] = (),
    prefix: str = "",
    *,
    mcp: bool = True,
) -> Starlette:
    """The web app. ``mcp`` adds the MCP routes harness children reach at
    ``<base_url>/mcp``; a host's public mount leaves them out (#993)."""
    origins = list(origins)
    # Host header -> the one origin a socket naming that host must come from.
    public = {urlsplit(o).netloc: o for o in map(public_origin, origins)}
    app.canvas_runtime.exclude_hosts(allowed_hosts | public.keys())
    app.push.origins = list(public.values())  # the VAPID contact (push.py)
    cookie = cookie_name(app.roots.state_root)
    prefix = normalize_prefix(prefix)

    # ``token`` is the admin's (tokens.py); any token the store knows signs in.
    app.principals.use_admin(token)

    async def valid(given: object) -> bool:
        if not isinstance(given, str) or not given:
            return False
        try:
            await app.identify(Credential(given, "browser"))
        except Refused:
            return False
        return True

    def signed_in(response: Response, request, given: str) -> Response:
        """``response`` carrying the cookie with the token that was presented:
        HttpOnly, so no script on the page can read it; Secure behind an https
        origin. A host's own page uses Server.sign_in for the same cookie."""
        return sign_in_cookie(response, request, given, cookie, origins)

    async def index(request):
        """The page. ``?token=`` from the URL `aegis serve` printed becomes the
        cookie, and the address bar loses it; a wrong one says so. The same
        file serves the standalone at "" and a host under its prefix: the
        prefix fills the asset links, not the routes."""
        given = request.query_params.get("token")
        if given is not None:
            if await valid(given):
                return signed_in(
                    RedirectResponse(f"{prefix}/", status_code=303), request, given
                )
            return RedirectResponse(f"{prefix}/?refused=1", status_code=303)
        # The build the page belongs to, which the welcome repeats: a page
        # older than the server takes the new build by itself (#499).
        html = (CLIENT_DIR / "index.html").read_text()
        return HTMLResponse(
            html.replace("__AEGIS_PREFIX__", prefix).replace(
                "__AEGIS_BUILD__", listing()["build"]
            ),
            headers={"Cache-Control": "no-cache"},
        )

    async def login(request):
        """A pasted token, for a browser that never opened the printed URL."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        given = body.get("token") if isinstance(body, dict) else None
        if not isinstance(given, str) or not await valid(given):
            return JSONResponse({"error": "bad_token"}, status_code=401)
        return signed_in(Response(status_code=204), request, given)

    manifest = {
        "name": f"aegis · {app.server_name}",
        "short_name": "aegis",
        "start_url": f"{prefix}/",
        "scope": f"{prefix}/",
        "display": "standalone",
        "background_color": "#11100e",
        "theme_color": "#0b0a09",
        # Android lists the installed app as a share target (#735). The service
        # worker takes the POST (sw.js stash); share_fallback below when none runs.
        "share_target": {
            "action": f"{prefix}/share",
            "method": "POST",
            "enctype": "multipart/form-data",
            "params": {
                "title": "title",
                "text": "text",
                "url": "url",
                "files": [{"name": "files", "accept": ["*/*"]}],
            },
        },
        "icons": [
            {
                "src": f"{prefix}/static/icons/aegis-192.png",
                "sizes": "192x192",
                "type": "image/png",
            },
            {
                "src": f"{prefix}/static/icons/aegis-512.png",
                "sizes": "512x512",
                "type": "image/png",
            },
            {
                "src": f"{prefix}/static/icons/aegis-maskable-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }

    version = running()["version"] or "dev"

    def listing(with_entry: bool = False) -> dict:
        doc = client_files(version, prefix)
        body = json.dumps(manifest)
        doc["files"].append(
            {
                "url": f"{prefix}/manifest.webmanifest",
                "bytes": len(body),
                "hash": hashlib.sha256(body.encode()).hexdigest(),
            }
        )
        if with_entry:
            # The public entry is not under /static, so client_files cannot
            # name it: a host's worker caches it from here (life#101).
            st = ENTRY_MODULE.stat()
            doc["files"].append(
                {
                    "url": f"{prefix}/aegis.js",
                    "bytes": st.st_size,
                    "hash": _file_hash(ENTRY_MODULE, st),
                }
            )
        doc["bytes"] = sum(f["bytes"] for f in doc["files"])
        return doc

    async def share_fallback(request):
        """A share that reached the server: no service worker took it, as when
        the one running predates share targets. The body is never read, since
        the route takes no token; the person gets an empty New session form."""
        return RedirectResponse(f"{prefix}/#new", status_code=303)

    async def files_list(request):
        """What the service worker downloads to open the client offline (sw.js)."""
        return JSONResponse(listing(), headers={"Cache-Control": "no-cache"})

    async def manifest_json(request):
        """The client's files for a host's own service worker: the same hashed
        listing, with the build, the version and the mount prefix, so the
        host knows what to cache and when it moved. It also names the public
        entry at <prefix>/aegis.js, which /static does not serve. aegis
        installs no worker in an embed; the page's is the host's."""
        return JSONResponse(
            listing(with_entry=True), headers={"Cache-Control": "no-cache"}
        )

    async def webmanifest(request):
        """What Chrome installs: the server's name, so two servers differ on a
        home screen. The service worker is ``sw.js``, and it keeps this
        manifest with the build it belongs to."""
        return JSONResponse(manifest, media_type="application/manifest+json")

    async def entry_module(request):
        """The client's public entry, ``<prefix>/aegis.js``: a host imports
        ``mount`` from it (a2). Read on every request so an edit shows at
        once, like the rest of the client."""
        return Response(
            ENTRY_MODULE.read_text(),
            media_type="text/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    async def service_worker(request):
        """The service worker, from the root so its scope is the whole client,
        with this build's id written in: a new build changes the worker's
        bytes, which is how the browser finds it. ``no-cache`` makes the
        browser revalidate it on every update check."""
        text = SERVICE_WORKER.read_text().replace("__AEGIS_BUILD__", listing()["build"])
        return Response(
            text, media_type="text/javascript", headers={"Cache-Control": "no-cache"}
        )

    async def may_read_file(request, file_id: str) -> bool:
        """Under a policy that hides sessions, a sent file is served to who may
        read the session that sent it; one sent before aegis 3.0 records no
        session and is the server's own caller's alone."""
        if not app.narrows():
            return True
        given = request.cookies.get(cookie)
        scheme, _, bearer = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and bearer:
            given = bearer
        if not isinstance(given, str) or not given:
            return False
        try:
            principal = await app.identify(Credential(given, "http"))
        except Refused:
            return False
        log_id = files.session_of(app.roots.state_root, file_id)
        if log_id is None:
            return principal.name == app.user and principal.who is None
        return app.sees(principal, log_id, "read")

    async def sent_file(request):
        """A file an agent sent. The id is the secret (files.py); a Host the
        websocket would refuse, local or a proxy's public name, gets the same
        404 as a wrong id."""
        p = request.path_params
        host = request.headers.get("host", "")
        path = (
            files.find(app.roots.state_root, p["file_id"], p["name"])
            if host in allowed_hosts or host in public
            else None
        )
        if path is None or not await may_read_file(request, p["file_id"]):
            return PlainTextResponse("Not Found", status_code=404)
        return _file_response(
            path,
            request.query_params.get("download") == "1",
            canvas=request.query_params.get("canvas_keyboard") == "1",
        )

    async def fs_file(request):
        """A file under the root, through a ticket fs.ticket or fs.read issued
        (fs_ops.py). The path is resolved again now, so a file replaced by a
        symlink out of the root since the ticket was issued is refused, and
        the bytes are the file's as it is now, never cached."""
        host = request.headers.get("host", "")
        found = app.fs_tickets.find(request.path_params["ticket"])
        if found is None or not (host in allowed_hosts or host in public):
            return PlainTextResponse("Not Found", status_code=404)
        rel, place = found
        download = request.query_params.get("download") == "1"
        try:
            path = fs_paths.resolve(app.roots.config_root, app.roots.state_root, rel)
        except OpError:
            return PlainTextResponse("Not Found", status_code=404)
        if not path.is_file():
            return PlainTextResponse("Not Found", status_code=404)
        return _file_response(path, download, {"Cache-Control": "no-store"})

    async def dictation_file(request):
        """The pinned dictation files. The path changes with the pin, so a
        browser may keep them forever (dictation.py)."""
        p = request.path_params
        path = app.dictation.file(p["pin"], p["name"])
        if path is None:
            return PlainTextResponse("Not Found", status_code=404)
        return FileResponse(
            path, headers={"Cache-Control": "public, max-age=31536000, immutable"}
        )

    async def speech_file(request):
        """Phonon's pinned files (speech.py), kept forever like dictation's."""
        p = request.path_params
        path = app.speech.file(p["pin"], p["name"])
        if path is None:
            return PlainTextResponse("Not Found", status_code=404)
        return FileResponse(
            path, headers={"Cache-Control": "public, max-age=31536000, immutable"}
        )

    async def far_file(base: str, file_id: str, name: str, download: bool):
        """A linked server's file over HTTP from its URL: the body's chunks, or
        the response to give instead."""
        # A download asks the far server for one too: its preview of a page
        # carries the pointing script, and a download is the file's own bytes.
        url = f"{base}{files.url(file_id, name)}"
        if download:
            url += "?download=1"
        client = httpx.AsyncClient(timeout=httpx.Timeout(30, read=None))
        try:
            # Identity: the bytes go out as they arrive, under this server's
            # own Content-Type, so they must not be compressed on the way in.
            upstream = await client.send(
                client.build_request(
                    "GET", url, headers={"accept-encoding": "identity"}
                ),
                stream=True,
            )
        except httpx.HTTPError:
            await client.aclose()
            return PlainTextResponse("Bad Gateway", status_code=502)
        if upstream.status_code != 200:
            await upstream.aclose()
            await client.aclose()
            return PlainTextResponse("Not Found", status_code=404)

        async def body():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return body

    async def back_file(link, file_id: str, name: str):
        """A file of a server that linked this one, which has no route to it,
        read down that server's socket with file.fetch (#1103): the body's
        chunks, or None when the server has no such file."""
        params = {"file_id": file_id, "name": name}
        try:
            first = await link.call("file.fetch", params)
        except OpError:
            return None

        async def body():
            got, reply = 0, first
            while True:
                data = base64.b64decode(reply["data"])
                got += len(data)
                yield data
                if not data or got >= reply["size"]:
                    return
                reply = await link.call("file.fetch", {**params, "offset": got})

        return body

    async def via_file(request):
        """A sent file on a linked server, streamed from it. The id stays the
        secret; the headers are this server's own, from the file's name
        (files.via_headers), because the far server is not trusted to say how
        its bytes may run on this origin."""
        p = request.path_params
        host = request.headers.get("host", "")
        link = app.links.get(p["server"])
        if link is None or not (host in allowed_hosts or host in public):
            return PlainTextResponse("Not Found", status_code=404)
        download = request.query_params.get("download") == "1"
        if link.url is None:
            body = await back_file(link, p["file_id"], p["name"])
            if body is None:
                return PlainTextResponse("Not Found", status_code=404)
        else:
            body = await far_file(link.url, p["file_id"], p["name"], download)
            if isinstance(body, Response):
                return body

        headers = files.via_headers(p["name"], download)
        if not download and files.classify_name(p["name"])[1] == "html":
            # The script here too, once: a far server older than it sends none.
            page = b"".join([chunk async for chunk in body()])
            return _html_preview(
                page, headers, request.query_params.get("canvas_keyboard") == "1"
            )
        return StreamingResponse(body(), headers=headers)

    async def tunnel(websocket: WebSocket) -> None:
        """One stream of a link's exit (exit.py). A program's, like a
        link's socket: a browser always sends an ``Origin``."""
        host = websocket.headers.get("host", "")
        if websocket.headers.get("origin") is not None or (
            host not in allowed_hosts and host not in public
        ):
            await websocket.close(code=BAD_ORIGIN)
            return
        scheme, _, given = websocket.headers.get("authorization", "").partition(" ")
        via = websocket.headers.get(exit_.LINK_HEADER, "")

        def refusal() -> str | None:
            principal = (
                app.principals.resolve(given) if scheme.lower() == "bearer" else None
            )
            if principal is None:
                return "bad token"
            return None if via else "no link named"

        await exit_.relay(
            websocket,
            websocket.headers.get(exit_.TARGET_HEADER, ""),
            refusal,
            lambda n: app.count_exit(via, n),
        )

    async def ws(websocket: WebSocket) -> None:
        host = websocket.headers.get("host", "")
        origin = websocket.headers.get("origin")
        local = host in allowed_hosts and origin == f"http://{host}"
        program = origin is None and (host in allowed_hosts or host in public)
        if not local and not program and public.get(host) != origin:
            await websocket.close(code=BAD_ORIGIN)
            return
        await websocket.accept()
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), HELLO_TIMEOUT_S)
        except (TimeoutError, ValueError, WebSocketDisconnect):
            with contextlib.suppress(Exception):
                await websocket.close(code=NO_HELLO)
            return
        if not isinstance(hello, dict):
            hello = {}
        # Only a program (no Origin) can be a link: a browser saying so is not.
        link = hello.get("link") if program else None
        via = link.get("server") if isinstance(link, dict) else None
        if program and not isinstance(via, str):
            await websocket.close(code=BAD_ORIGIN)  # a program that is not a link
            return
        given = hello.get("token")
        if not isinstance(given, str) and not program:
            given = websocket.cookies.get(cookie)
        principal = None
        if hello.get("t") == "hello" and isinstance(given, str) and given:
            try:
                principal = await app.identify(
                    Credential(
                        given, "link" if isinstance(via, str) else "browser", via
                    )
                )
            except Refused:
                principal = None
        if principal is None:
            await websocket.close(code=BAD_TOKEN)
            return
        if hello.get("proto") != PROTO:
            await websocket.send_json(
                {
                    "t": "error",
                    "message": f"this server speaks protocol {PROTO}, the client {hello.get('proto')}",
                }
            )
            await websocket.close(code=BAD_PROTO)
            return
        if isinstance(via, str):
            # A link goes both ways from 2.23 (links.py); one per pair of servers.
            code, why = (
                ("too_old", f"{via} runs an aegis from before 2.23; a link needs "
                 f"aegis {BOTH_WAYS_SINCE} or newer on both servers")
                if not isinstance(link, dict) or link.get("both_ways") is not True
                else ("refused", app.link_refusal(via))
            )  # fmt: skip
            if why is not None:
                await websocket.send_json({"t": "error", "code": code, "message": why})
                await websocket.close(code=BAD_PROTO)
                return

        # On the server's desktop: a loopback socket (a proxy's public name
        # is a browser elsewhere) on a server with somewhere to open a file.
        desktop = (
            local and host.rpartition(":")[0] in LOOPBACK and files.opener() is not None
        )
        caller = Caller(
            "user",
            desktop=desktop,
            link=via if isinstance(via, str) else None,
            principal=principal,
        )
        # A host's raw token was checked at the hello; the server's own and a
        # minted one are checked again at each message (App.checks_itself).
        recheck = app.checks_itself(given)

        def valid_host() -> bool:
            return not recheck or app.still_valid(given, principal)

        browser_host = HostConnection(valid_host)
        scope = secrets.token_hex(16)
        host_links = set()
        # A policy that hides sessions narrows every subscription (#959).
        narrows = app.narrows()
        out: asyncio.Queue[dict] = asyncio.Queue()
        # This socket's subscriptions forwarded down links: <bid>:<channel>.
        bid = secrets.token_hex(6)
        # A link is also this server's way back to the server that opened it
        # (links.Backlink).
        back: Backlink | None = None
        if isinstance(via, str):

            def still() -> str | None:
                if recheck and not app.still_valid(given, principal):
                    return "the link's token was revoked"
                return None

            back = Backlink(via, out.put_nowait, still, app.links.detach)

        linked_hosts = LinkedHosts(
            lambda: back is not None and back.state == "linked" and valid_host()
        )

        async def writer() -> None:
            while True:
                msg = await out.get()
                # A revoked token reads nothing more, even on a socket that
                # sends nothing (the reader checks the ones that do).
                if recheck and not app.still_valid(given, principal):
                    await websocket.close(code=BAD_TOKEN)
                    return
                await websocket.send_text(json.dumps(msg, ensure_ascii=False))

        def far(server: object):
            """The link a message names, or None when it is for this server."""
            if server is None or server == app.server_name:
                return None
            if caller.link is not None:
                raise OpError("not_relayed", "a link is not relayed to another server")
            found = app.links.get(str(server))
            if found is None:
                raise OpError(
                    "unknown_server", f"this server links no server named {server}"
                )
            return found

        async def handle_call(msg: dict, host_context: HostConnection | None) -> None:
            reply: dict = {"t": "reply", "id": msg.get("id")}
            server = msg.get("server")
            if server is not None:
                reply["server"] = server
            op = str(msg.get("op"))
            t0 = time.monotonic()
            runtime = op.startswith(RUNTIME_PREFIX)
            log.info(
                "call %s %s",
                op,
                "<runtime parameters>" if runtime else _loggable(msg.get("params")),
            )
            try:
                link = far(server)
                if link is not None:
                    # A link acts on the far server as its own token.
                    if runtime:
                        if not browser_host.live():
                            raise OpError("host_required", "The host connection ended")
                        host_links.add(link)
                        reply.update(
                            await link.call_raw(op, msg.get("params"), host_scope=scope)
                        )
                    else:
                        reply.update(await link.call_raw(op, msg.get("params")))
                else:
                    reply["result"] = await app.registry.call(
                        op, msg.get("params"), replace(caller, host=host_context)
                    )
            except OpError as e:
                reply["error"] = {"code": e.code, "message": e.message}
                if e.data is not None:
                    reply["error"]["data"] = e.data
            except Exception as e:  # an operation bug must not kill the socket
                log.exception("call %s failed", op)
                reply["error"] = {
                    "code": "internal",
                    "message": f"{type(e).__name__}: {e}",
                }
            ms = (time.monotonic() - t0) * 1000
            log.info(
                "call %s done in %.0f ms %s",
                op,
                ms,
                reply.get("error", {}).get("code", "ok"),
            )
            out.put_nowait(reply)

        out.put_nowait(
            {
                "t": "welcome",
                "proto": PROTO,
                "server": app.server_name,
                "build": listing()["build"],
                # The client measures ages on this clock, not its own (#924).
                "now": time.time(),
                # A spawn through a link may say its group (#586): a link
                # sends it only to a server that says this.
                "groups": True,
                "native": desktop,
                # Whether PDFs open in Mozilla's viewer, with annotations (pdfjs.py).
                "pdfjs": pdfjs.installed(),
                "me": {
                    "name": principal.name,
                },
                # Whose a session with no owner is: the admin's (tokens.py).
                "owner": app.principals.owner,
            }
            | ({"both_ways": True} if back is not None else {})
        )
        if back is not None:
            app.links.attach(back)
        write_task = asyncio.create_task(writer())
        subs: dict[str, Sub] = {}
        forwarded: dict[str, tuple] = {}  # sid -> (link, server, channel)
        watched_far: set[str] = set()  # servers told this socket watches there
        calls: set[asyncio.Task] = set()

        def restamp(server: str, channel: str):
            def send(m: dict) -> None:
                m = {k: v for k, v in m.items() if k != "sid"}
                out.put_nowait({**m, "server": server, "channel": channel})

            return send

        try:
            while True:
                msg = await websocket.receive_json()
                # A token revoked while this socket was open stops here, at its
                # next message, not at its next connection.
                if recheck and not app.still_valid(given, principal):
                    await websocket.close(code=BAD_TOKEN)
                    break
                t = msg.get("t") if isinstance(msg, dict) else None
                if t == "call":
                    if caller.link:
                        host_context = linked_hosts.receive(msg)
                        if msg.get("op") == DROP:
                            continue
                    else:
                        host_context = browser_host
                    task = asyncio.create_task(handle_call(msg, host_context))
                    calls.add(task)
                    task.add_done_callback(calls.discard)
                elif t == "rreply" and back is not None:
                    back.resolve(msg)
                elif t == "rframe" and back is not None:
                    back.deliver(msg)
                elif t in ("sub", "unsub"):
                    ch = str(msg.get("channel"))
                    server = msg.get("server")
                    # A link names each subscription; a browser's is its channel.
                    key = str(msg.get("sid") or ch) if caller.link else ch
                    try:
                        link = far(server)
                    except OpError as e:
                        out.put_nowait(
                            {
                                "t": "error",
                                "channel": ch,
                                "server": server,
                                "error": {"code": e.code, "message": e.message},
                            }
                        )
                        continue
                    if link is not None:
                        sid = f"{bid}:{server}:{ch}"
                        if sid in forwarded:
                            forwarded.pop(sid)[0].unsub(sid)
                        if t == "sub":
                            since = msg.get("since")
                            if not isinstance(since, int) or isinstance(since, bool):
                                since = None
                            forwarded[sid] = (link, server, ch)
                            link.sub(
                                sid,
                                ch,
                                since,
                                restamp(str(server), ch),
                                merge=msg.get("merge") is True,
                            )
                        continue
                    if key in subs:
                        app.channels.unsubscribe(subs.pop(key))
                    if t == "unsub":
                        continue
                    since = msg.get("since")
                    if not isinstance(since, int) or isinstance(since, bool):
                        since = None
                    send = out.put_nowait
                    if caller.link and msg.get("sid"):
                        sid = msg["sid"]

                        def send(m: dict, sid=sid) -> None:
                            out.put_nowait({**m, "sid": sid})

                    try:
                        subs[key] = app.channels.subscribe(
                            ch,
                            send,
                            since,
                            merge=msg.get("merge") is True,
                            view=PolicyView(app, principal) if narrows else None,
                        )
                    except OpError as e:
                        send(
                            {
                                "t": "error",
                                "channel": ch,
                                "error": {"code": e.code, "message": e.message},
                            }
                        )
                elif t == "watch":
                    # Which session this page shows while it is visible (park.py).
                    sess = msg.get("session")
                    log_id = (
                        sess if isinstance(sess, str) and msg.get("visible") else None
                    )
                    server = msg.get("server")
                    try:
                        link = far(server)
                    except OpError:
                        continue
                    if link is not None:
                        link.watch(f"{bid}:{server}", log_id)
                        watched_far.add(server)
                    elif caller.link and isinstance(msg.get("sid"), str):
                        app.watchers.watch(f"{bid}:{msg['sid']}", log_id)
                    else:
                        app.watchers.watch(bid, log_id)
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            browser_host.close()
            linked_hosts.close()
            for link in host_links:
                link.drop_host(scope)
            for sub in subs.values():
                app.channels.unsubscribe(sub)
            for sid, (link, _, _) in forwarded.items():
                link.unsub(sid)
            app.watchers.drop(bid)
            for server in watched_far:
                try:
                    link = far(server)
                except OpError:
                    continue
                if link is not None:
                    link.watch(f"{bid}:{server}", None)
            if back is not None:
                back.lost()
                app.links.detach(back)
            write_task.cancel()

    @contextlib.asynccontextmanager
    async def lifespan(_):
        if not mcp:
            # The host's app has no MCP routes; there is no session manager to
            # keep running.
            await app.boot()
            yield
            await app.shutdown()
            return
        # The MCP app keeps its own session manager running for the server's life.
        async with app.mcp_app.router.lifespan_context(app.mcp_app):
            await app.boot()
            yield
            await app.shutdown()

    def chrome_cors(request, response: Response) -> Response:
        """The extension's popup fetches from a chrome-extension:// origin."""
        origin = request.headers.get("origin", "")
        if origin.startswith("chrome-extension://"):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "POST"
            response.headers["Access-Control-Allow-Headers"] = "content-type"
            response.headers["Vary"] = "Origin"
        return response

    async def chrome_pair(request):
        """Trade a pairing code for the extension's device token (chrome.py)."""
        if request.method == "OPTIONS":
            return chrome_cors(request, Response(status_code=204))
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("code"), str):
            return chrome_cors(
                request, JSONResponse({"error": "bad_request"}, status_code=400)
            )
        try:
            token, dev = app.chrome.pair(
                body["code"],
                str(body.get("name") or ""),
                str(body.get("browser") or ""),
            )
        except chrome_.PairError as e:
            return chrome_cors(
                request,
                JSONResponse({"error": e.code, "message": e.message}, status_code=403),
            )
        return chrome_cors(
            request,
            JSONResponse({"token": token, "id": dev["id"], "server": app.server_name}),
        )

    async def chrome_socket(websocket: WebSocket) -> None:
        """The paired extension's one socket. Its device token opens this and
        nothing else."""
        host = websocket.headers.get("host", "")
        origin = websocket.headers.get("origin") or ""
        if not origin.startswith("chrome-extension://") or (
            host not in allowed_hosts and host not in public
        ):
            await websocket.close(code=BAD_ORIGIN)
            return
        await websocket.accept()
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), HELLO_TIMEOUT_S)
        except (TimeoutError, ValueError, WebSocketDisconnect):
            with contextlib.suppress(Exception):
                await websocket.close(code=NO_HELLO)
            return
        given = hello.get("token") if isinstance(hello, dict) else None
        dev = app.chrome.device_for(given) if isinstance(given, str) else None
        if dev is None or hello.get("t") != "hello":
            await websocket.close(code=BAD_TOKEN)
            return
        did = dev["id"]

        async def send(msg: dict) -> None:
            await websocket.send_json(msg)

        async def close() -> None:
            with contextlib.suppress(Exception):
                await websocket.close(code=BAD_TOKEN)

        await send(
            {
                "t": "welcome",
                "server": app.server_name,
                "id": did,
                "name": dev["name"],
                "theme": app.chrome.theme,
                "requests": list(app.chrome.requests.values()),
            }
        )
        app.chrome.connected(did, send, close, str(hello.get("version") or ""))
        app.chrome.sync_tabs(did, hello.get("tabs"))
        try:
            while True:
                msg = await websocket.receive_json()
                if not isinstance(msg, dict):
                    continue
                if msg.get("t") == "unpair":
                    await app.chrome.unpair(did)
                    return
                if (reply := await app.chrome.handle(did, msg)) is not None:
                    await send(reply)
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            app.chrome.disconnected(did, send)

    async def chrome_extension(request):
        """The unpacked extension, zipped, to load in chrome://extensions."""
        return Response(
            chrome_.extension_zip(),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="aegis-chrome.zip"'},
        )

    routes = [
        Route("/", index),
        Route("/login", login, methods=["POST"]),
        Route("/share", share_fallback, methods=["POST"]),
        Route("/manifest.webmanifest", webmanifest),
        Route("/manifest.json", manifest_json),
        Route("/aegis.js", entry_module),
        Route("/sw.js", service_worker),
        Route("/client-files.json", files_list),
        Mount("/static", ClientFiles(directory=CLIENT_DIR)),
        # Mozilla's viewer, once `aegis pdfjs install` put it there (pdfjs.py).
        # Outside /static, so the service worker does not cache it with the app
        # shell. Checked per request: an install needs no restart.
        Mount("/pdfjs", PdfjsFiles(directory=pdfjs.root(), check_dir=False)),
        Route("/files/{file_id}/{name}", sent_file),
        Route("/fs/{ticket}/{name}", fs_file),
        Route("/via/{server}/files/{file_id}/{name}", via_file),
        Route("/dictation/{pin}/{name}", dictation_file),
        Route("/speech/{pin}/{name:path}", speech_file),
        WebSocketRoute("/ws", ws),
        WebSocketRoute("/tunnel", tunnel),
        Route("/chrome/pair", chrome_pair, methods=["POST", "OPTIONS"]),
        Route("/chrome/extension.zip", chrome_extension),
        WebSocketRoute("/chrome/socket", chrome_socket),
    ]
    if mcp:
        # Only the Server's own loopback listener serves these; a host's
        # public mount does not put /mcp on its origin (#993).
        routes.extend(app.mcp_app.routes)
    web = Starlette(routes=routes, lifespan=lifespan)
    web.state.aegis = app
    return web
