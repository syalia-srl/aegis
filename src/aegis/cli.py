"""``aegis serve``, ``aegis init``, ``aegis doctor``, ``aegis link``, ``aegis service``, ``aegis usage``,
``aegis journal``, ``aegis map``, ``aegis call``, ``aegis tools``, ``aegis run``, ``aegis completions``,
``aegis pdfjs``, and ``aegis`` alone, which is ``serve --window``.

This is the only module that reads the process's working directory.

It builds the roots from it once and passes them down (DESIGN.md, "Three
roots, never Path.cwd()").
"""

from __future__ import annotations

import asyncio
import errno
import socket
import sys
import threading
import time
from pathlib import Path

import typer

HELP = "aegis: a web-native workplace for coding agents."
DEFAULT_PORT = 8742

app = typer.Typer(add_completion=False, help=HELP)

from .completions import register as _register_completions  # noqa: E402

_register_completions()

from wayfind.cli import app as map_app  # noqa: E402
from .journal.cli import app as journal_app  # noqa: E402
from .usage.cli import app as usage_app  # noqa: E402

app.add_typer(journal_app, name="journal")
app.add_typer(usage_app, name="usage", help="What the agents' work cost.")
app.add_typer(map_app, name="map")


def _version(value: bool) -> None:
    if value:
        from importlib.metadata import version

        typer.echo(f"aegis {version('aegis-harness')}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def _root(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version,
        is_eager=True,
        help="Print the version and exit.",
    ),
) -> None:
    """aegis: a web-native workplace for coding agents.

    With no command, serves and opens the server in a browser app window
    (`aegis serve --window`); the browser comes from AEGIS_BROWSER if set."""
    if ctx.invoked_subcommand is None:
        import os

        serve(
            root=None,
            port=DEFAULT_PORT,
            host="127.0.0.1",
            claude="claude",
            opencode="opencode",
            codex="codex",
            cursor="cursor-agent",
            devin="devin",
            log_level="warning",
            window=True,
            browser=os.environ.get("AEGIS_BROWSER"),
            origin=[],
            detach=False,
            name=None,
            paused=False,
        )


def roots_here(root: Path | None):
    """The roots for a command run here, for the subcommand groups (usage)."""
    from .roots import make_roots

    return make_roots(start=Path.cwd(), root=root)


def path_here(path: str) -> str:
    """A path typed at this shell, absolute: a relative one is read from the
    shell's directory, as a person means it, not from the config root."""
    return str(Path.cwd() / Path(path).expanduser())


def _port_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                return False
            raise
    return True


def _open_when_listening(host: str, port: int, url: str, browser: str | None) -> None:
    """Open the window once the port accepts, from a thread: uvicorn.run blocks."""
    from .window import open_window

    def wait_then_open() -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                socket.create_connection((host, port), timeout=0.2).close()
            except OSError:
                time.sleep(0.05)
                continue
            open_window(url, browser)
            return

    threading.Thread(target=wait_then_open, daemon=True).start()


def _listening(host: str, port: int) -> bool:
    try:
        socket.create_connection((host, port), timeout=0.2).close()
        return True
    except OSError:
        return False


def _tail(path: Path, lines: int = 20) -> str:
    return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])


DETACH_BOOT_S = 30


def _detach(
    roots,
    host: str,
    local: str,
    port: int,
    claude: str,
    log_level: str,
    origins: list[str],
    urls: list[str],
    opencode: str = "opencode",
    name: str | None = None,
    codex: str = "codex",
    cursor: str = "cursor-agent",
    devin: str = "devin",
) -> None:
    """Run this serve again, undetached, in its own session; return once it listens.

    A re-exec rather than a fork: the parent may already hold threads, and a
    forked asyncio process inherits them half-alive. Its own session keeps it
    clear of the terminal's hangup; its output goes to ``serve.log`` because
    nothing will read its stdout. The parent waits for the port so a boot
    failure is reported here, before the prompt comes back."""
    import subprocess

    from . import launch
    import sys

    log_path = roots.state_root / "serve.log"
    pid_path = roots.state_root / "serve.pid"
    cmd = [
        sys.executable, "-m", "aegis", "serve",
        "--root", str(roots.config_root),
        "--port", str(port),
        "--host", host,
        "--claude", claude,
        "--opencode", opencode,
        "--codex", codex,
        "--cursor", cursor,
        "--devin", devin,
        "--log-level", log_level,
    ]  # fmt: skip
    for o in origins:
        cmd += ["--origin", o]
    if name:
        cmd += ["--name", name]
    with log_path.open("a") as log:
        log.write(f"== {time.strftime('%Y-%m-%dT%H:%M:%S%z')} aegis serve --detach\n")
        log.flush()
        child = launch.detach(
            cmd, cwd=roots.config_root, stdout=log, stderr=subprocess.STDOUT
        )
    pid_path.write_text(f"{child.pid}\n")
    deadline = time.monotonic() + DETACH_BOOT_S
    while not _listening(local, port):
        if child.poll() is not None:
            pid_path.unlink(missing_ok=True)
            typer.echo(
                f"aegis serve exited with {child.returncode} before listening; "
                f"the end of {log_path}:\n{_tail(log_path)}",
                err=True,
            )
            raise typer.Exit(1)
        if time.monotonic() > deadline:
            typer.echo(
                f"aegis serve (pid {child.pid}) is not listening after "
                f"{DETACH_BOOT_S} s; see {log_path}",
                err=True,
            )
            raise typer.Exit(1)
        time.sleep(0.05)
    typer.echo(f"aegis serving {roots.config_root} in the background (pid {child.pid})")
    for url in urls:
        typer.echo(f"open {url}")
    typer.echo(f"log {log_path}; stop it with: kill {child.pid}")


def _origins(values: list[str]) -> list[str]:
    from .web import public_origin

    try:
        return [public_origin(v) for v in values]
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e


@app.command()
def serve(
    root: Path | None = typer.Option(
        None, help="Config root; default: the nearest ancestor holding .aegis.yaml."
    ),
    port: int = typer.Option(DEFAULT_PORT, help="Port to listen on."),
    host: str = typer.Option(
        "127.0.0.1", help="Address to bind; anything but loopback must be asked for."
    ),
    claude: str = typer.Option("claude", help="The claude executable to run."),
    opencode: str = typer.Option("opencode", help="The opencode executable to run."),
    codex: str = typer.Option("codex", help="The codex executable to run."),
    cursor: str = typer.Option(
        "cursor-agent", help="The cursor-agent executable to run."
    ),
    devin: str = typer.Option("devin", help="The devin executable to run."),
    log_level: str = typer.Option(
        "warning", help="debug, info, warning or error; info logs every operation."
    ),
    window: bool = typer.Option(
        False,
        "--window",
        help="Open the server in a browser app window; if this root's server is "
        "already running, just open the window.",
    ),
    browser: str | None = typer.Option(
        None,
        envvar="AEGIS_BROWSER",
        help="The browser for --window; default: the first Chrome, Chromium, "
        "Edge or Brave installed, else the system browser.",
    ),
    origin: list[str] = typer.Option(
        [],
        "--origin",
        callback=_origins,
        help="A public origin a reverse proxy serves aegis at, e.g. "
        "https://dev.example; repeatable. Its browsers' sockets are accepted.",
    ),
    detach: bool = typer.Option(
        False,
        "--detach",
        "-d",
        help="Start in the background and return once it listens; output goes "
        "to <state>/serve.log, the pid to <state>/serve.pid.",
    ),
    name: str | None = typer.Option(
        None,
        "--name",
        help="This server's name, the @server in addresses; default: the hostname.",
    ),
    paused: bool = typer.Option(
        False,
        "--paused",
        help="Start with every session paused: cut turns stay cut and nothing "
        "runs until you resume it (Settings, or a message to one session).",
    ),
) -> None:
    """Serve Claude Code sessions to browser tabs."""
    import logging

    import uvicorn

    logging.basicConfig(
        level=log_level.upper(), format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )

    from .app import App
    from .server import StartError, allowed_hosts, listening, prepare
    from .web import build_web, load_or_create_token, ws_protocol

    try:
        prepared = prepare(Path.cwd(), root)
    except StartError as e:
        for line in e.lines:
            typer.echo(line, err=True)
        raise typer.Exit(1)
    roots = prepared.roots
    local = "127.0.0.1" if host in ("127.0.0.1", "0.0.0.0", "localhost") else host
    if not _port_free(host, port):
        if window and _open_running(roots.state_root, local, port, browser):
            typer.echo(f"aegis already serving {roots.config_root}; opened a window")
            return
        typer.echo(f"port {port} on {host} is taken; pass --port", err=True)
        raise typer.Exit(1)
    if paused:
        from . import pause

        pause.write(roots.state_root, by="aegis serve --paused")
    token = load_or_create_token(roots.state_root)
    shown = "127.0.0.1" if host in ("127.0.0.1", "0.0.0.0") else host
    url = f"http://{shown}:{port}/?token={token}"
    if detach:
        urls = [url, *(f"{o}/?token={token}" for o in origin)]
        _detach(
            roots,
            host,
            local,
            port,
            claude,
            log_level,
            origin,
            urls,
            opencode,
            name,
            codex,
            cursor,
            devin,
        )
        if window:
            from .window import open_window

            open_window(url, browser)
        return
    allowed = allowed_hosts(host, port)
    import socket as _socket

    app = App(
        roots,
        claude_bin=claude,
        opencode_bin=opencode,
        codex_bin=codex,
        cursor_bin=cursor,
        devin_bin=devin,
        base_url=f"http://{local}:{port}",
        server_name=name or _socket.gethostname(),
    )
    web = build_web(app, token, allowed, origin)
    typer.echo(f"aegis serving {roots.config_root}")
    typer.echo(f"open {url}")
    for o in origin:
        typer.echo(f"open {o}/?token={token}")
    # A piped stdout (browser tests) is block-buffered; flush so the waiter
    # sees the URL before uvicorn takes the event loop.
    sys.stdout.flush()
    if window:
        _open_when_listening(local, port, url, browser)
    from . import launch, self_update

    server = uvicorn.Server(
        uvicorn.Config(web, host=host, port=port, log_level="warning", ws=ws_protocol())
    )
    self_update.on_stop(lambda: setattr(server, "should_exit", True))
    # Listening before the lifespan boots, so the harnesses boot resumes reach
    # /mcp (server.listening, #1024); uvicorn would bind after it.
    server.run(sockets=[listening(host, port)])
    if (argv := self_update.pending()) is not None:
        typer.echo("aegis restarting on the updated build")
        sys.stdout.flush()
        launch.replace(argv)


def _bins(
    claude: str, opencode: str, codex: str, cursor: str, devin: str = "devin"
) -> dict[str, str]:
    return {
        "claude-code": claude,
        "opencode": opencode,
        "codex": codex,
        "cursor": cursor,
        "devin": devin,
        "pi": "pi",
    }


def _report(findings) -> int:
    """Print the findings; the number of errors."""
    from .doctor import render

    typer.echo(render(findings))
    return sum(f.level == "error" for f in findings)


@app.command()
def doctor(
    root: Path | None = typer.Option(
        None, help="Config root; default: the nearest ancestor holding .aegis.yaml."
    ),
    claude: str = typer.Option("claude", help="The claude executable to check."),
    opencode: str = typer.Option("opencode", help="The opencode executable to check."),
    codex: str = typer.Option("codex", help="The codex executable to check."),
    cursor: str = typer.Option(
        "cursor-agent", help="The cursor-agent executable to check."
    ),
    devin: str = typer.Option("devin", help="The devin executable to check."),
) -> None:
    """Check .aegis.yaml, the harnesses it names and the state directory."""
    from .doctor import doctor as run_doctor
    from .roots import make_roots
    from .service import check as service_check

    start = Path.cwd()
    roots = make_roots(start=start, root=root)
    findings = asyncio.run(
        run_doctor(
            roots,
            _bins(claude, opencode, codex, cursor, devin),
            start=None if root else start,
        )
    )
    findings += service_check()
    raise typer.Exit(1 if _report(findings) else 0)


@app.command()
def gc(
    root: Path | None = typer.Option(
        None, help="Config root; default: the nearest ancestor holding .aegis.yaml."
    ),
    days: int | None = typer.Option(
        None,
        min=1,
        help="Minimum inactivity: 7 days for archived sessions, 30 for repositories.",
    ),
    apply: bool = typer.Option(
        False,
        "--apply",
        help="Apply session gc, or ask for an interactive repository selection and confirmation.",
    ),
    repos: bool = typer.Option(
        False,
        "--repos",
        help="Inspect rebuildable repository artifacts instead of archived session data.",
    ),
    path: Path | None = typer.Option(
        None, help="Repository or directory of repositories; requires --repos."
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Read-only structured repository inventory; requires --repos.",
    ),
) -> None:
    """Inspect session data or repository artifacts; repository deletion needs user approval."""
    from .gc import run
    from .roots import make_roots

    roots = make_roots(start=Path.cwd(), root=root)
    if not repos:
        if path is not None or json_output:
            raise typer.BadParameter("--path and --json require --repos")
        for line in run(roots.state_root, days=days or 7, apply=apply).lines():
            typer.echo(line)
        return
    import json
    import sys

    from . import repo_gc

    if apply and (json_output or not sys.stdin.isatty()):
        raise typer.BadParameter(
            "repository deletion requires an interactive user selection and confirmation; use /gc in the UI for agent proposals"
        )
    scan_root = (path or roots.config_root).resolve()
    if not scan_root.is_relative_to(roots.config_root):
        raise typer.BadParameter("--path must be under the config root")
    try:
        inventory = repo_gc.scan(scan_root, days=days or 30)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if json_output:
        typer.echo(json.dumps(inventory))
        return
    eligible = [x for x in inventory["rows"] if not x.get("reason")]
    typer.echo("Repository artifacts (read-only proposal):")
    for i, row in enumerate(eligible, 1):
        typer.echo(
            f"{i}. {row['path']}  {row['bytes']} allocated bytes; estimated reclaim {row['reclaimable_bytes']} bytes"
        )
        typer.echo(f"   {row['rebuild']}")
    for row in inventory["rows"]:
        if row.get("reason"):
            typer.echo(f"Excluded: {row['path']}: {row['reason']}")
    typer.echo(
        f"{len(eligible)} eligible directories, {inventory['free_bytes']} bytes free"
    )
    if not apply or not eligible:
        return
    answer = typer.prompt(
        "Select candidate numbers separated by spaces (empty cancels)", default=""
    )
    if not answer.strip():
        return
    try:
        indices = [int(x) for x in answer.split()]
        if len(indices) != len(set(indices)) or any(
            x < 1 or x > len(eligible) for x in indices
        ):
            raise ValueError("invalid candidate selection")
        selected = [eligible[x - 1]["path"] for x in indices]
    except ValueError as exc:
        raise typer.BadParameter(
            "select candidate numbers from the displayed proposal"
        ) from exc
    for name in selected:
        typer.echo(name)
    if typer.confirm("Delete exactly these rebuildable directories?", default=False):
        result = repo_gc.execute(inventory, selected)
        typer.echo(json.dumps(result, indent=2))
        if result["errors"]:
            raise typer.Exit(1)


@app.command("import-legacy")
def import_legacy(
    source: Path = typer.Argument(
        ..., help="The legacy tree's state directory, the one holding sessions/."
    ),
    root: Path | None = typer.Option(
        None, help="Config root; default: the nearest ancestor holding .aegis.yaml."
    ),
) -> None:
    """Copy the sessions of aegis before 2.0 into the archive, to read.

    Sessions already imported are skipped, so it is safe to run again. A running
    server lists the new ones after a restart."""
    from .legacy_import import import_legacy as run
    from .roots import legacy_state, make_roots

    roots = make_roots(start=Path.cwd(), root=root)
    if not (source / "sessions").is_dir():
        typer.echo(f"no sessions/ in {source}: not a legacy state directory")
        raise typer.Exit(2)
    if found := legacy_state(roots.state_root):
        typer.echo(
            f"{roots.state_root} holds legacy state ({', '.join(found)}); "
            "move it aside and import from there"
        )
        raise typer.Exit(2)
    r = run(source, roots.state_root)
    typer.echo(
        f"{r.imported} imported, {r.already} already imported, "
        f"{r.empty} empty skipped, {r.damaged_lines} damaged lines skipped"
    )


def _pick(text: str, default: str | None, choices) -> str:
    """Ask until the answer is one of ``choices``. Typer 0.27 vendors its own
    click, so a click.Choice from the click package escaped its prompt as a
    traceback instead of asking again."""
    while True:
        answer = typer.prompt(f"{text} ({', '.join(choices)})", default=default)
        if answer in choices:
            return answer
        typer.echo(f"{answer!r} is not one of {', '.join(choices)}")


def _count(text: str, default: int, least: int = 1) -> int:
    """Ask until the answer is a whole number of at least ``least``."""
    while True:
        answer = typer.prompt(text, default=str(default))
        if answer.strip().isdigit() and int(answer) >= least:
            return int(answer)
        typer.echo(f"{answer!r} is not a whole number of at least {least}")


def _ask(doc, found):
    """``doc`` as the person answers for it, each value offered as the default."""
    from .agents import EFFORTS, PERMISSION_ORDER
    from .config import DEFAULT_MAX_WORKERS, ConfigDoc, QueueDoc

    agents = []
    for a in doc.agents:
        if not typer.confirm(f"Add agent {a.name!r} ({a.harness})?", default=True):
            continue
        models = next((f.models for f in found if f.harness == a.harness), ())
        if models:
            typer.echo("  models: " + ", ".join(m.value for m in models[:12]))
        if a.models:
            # A cascade is asked as one list, best first.
            typed = typer.prompt("  models", default=", ".join(a.models))
            listed = [x.strip() for x in typed.split(",") if x.strip()] or a.models
            update = {"model": listed[0], "models": listed if len(listed) > 1 else []}
        else:
            update = {"model": typer.prompt("  model", default=a.model)}
        agents.append(
            a.model_copy(
                update={
                    **update,
                    "effort": _pick("  effort", a.effort, EFFORTS),
                    "permission": _pick("  permission", a.permission, PERMISSION_ORDER),
                }
            )
        )
    if not agents:
        return ConfigDoc()
    names = [a.name for a in agents]
    first = doc.default_agent if doc.default_agent in names else names[0]
    default = _pick("Default agent", first, names)
    queues = []
    if typer.confirm(
        f"Add a queue 'general' of workers running {default}?", default=True
    ):
        queues.append(QueueDoc(name="general", agent=default))
    for q in doc.queues:
        if q.name == "general" or q.agent not in names or q.agent == default:
            continue
        if typer.confirm(
            f"Add a queue {q.name!r} of workers running {q.agent}?", default=True
        ):
            queues.append(QueueDoc(name=q.name, agent=q.agent, priority=q.priority))
    workers = (
        _count("Queue workers at a time, every queue together", DEFAULT_MAX_WORKERS)
        if queues
        else None
    )
    return ConfigDoc(
        agents=agents, default_agent=default, queues=queues, max_workers=workers
    )


@app.command()
def init(
    root: Path | None = typer.Option(
        None, help="Where to write .aegis.yaml; default: here."
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Accept every proposal without asking."
    ),
    claude: str = typer.Option("claude", help="The claude executable to look for."),
    opencode: str = typer.Option(
        "opencode", help="The opencode executable to look for."
    ),
    codex: str = typer.Option("codex", help="The codex executable to look for."),
    cursor: str = typer.Option(
        "cursor-agent", help="The cursor-agent executable to look for."
    ),
    devin: str = typer.Option("devin", help="The devin executable to look for."),
) -> None:
    """Write a first .aegis.yaml from the harnesses installed here."""
    from .config import write
    from .doctor import LABELS, detect, propose
    from .doctor import doctor as run_doctor
    from .roots import CONFIG_FILE, find_config_root, make_roots

    target = (root or Path.cwd()).resolve()
    path = target / CONFIG_FILE
    if not target.is_dir():
        typer.echo(f"{target} is not a directory", err=True)
        raise typer.Exit(1)
    if path.exists():
        typer.echo(f"{path} already exists; run `aegis doctor` to check it", err=True)
        raise typer.Exit(1)
    parent = find_config_root(target.parent) / CONFIG_FILE
    if parent.is_file():
        typer.echo(f"{parent} governs {target} now.")
        if not yes and not typer.confirm(
            f"Create a new aegis root at {target}?", default=True
        ):
            raise typer.Exit(1)
    bins = _bins(claude, opencode, codex, cursor, devin)
    found = asyncio.run(detect(target, bins))
    for f in found:
        if f.bin is None:
            typer.echo(f"{LABELS[f.harness]}: not found ({f.error})")
        elif f.error:
            typer.echo(f"{LABELS[f.harness]}: {f.bin}, {f.error}")
        else:
            typer.echo(
                f"{LABELS[f.harness]}: {f.bin}, {f.version}, {len(f.models)} models"
            )
    if not any(f.bin for f in found):
        typer.echo(
            "No harness found. Install Claude Code or OpenCode, then run `aegis init` again.",
            err=True,
        )
        raise typer.Exit(1)
    doc = propose(found)
    if not yes:
        doc = _ask(doc, found)
    if not doc.agents:
        typer.echo("No agents chosen; nothing written.", err=True)
        raise typer.Exit(1)
    if problems := write(path, doc, None):
        _report(problems)
        raise typer.Exit(1)
    typer.echo(f"\nwrote {path}:\n")
    typer.echo(path.read_text())
    errors = _report(asyncio.run(run_doctor(make_roots(target, target), bins)))
    raise typer.Exit(1 if errors else 0)


def _open_running(state_root: Path, host: str, port: int, browser: str | None) -> bool:
    """Open a window on this root's running server; False if the port holds
    anything else."""
    from .window import open_window, serves

    token_file = state_root / "token"
    if not token_file.is_file():
        return False
    token = token_file.read_text().strip()
    if not serves(host, port, token):
        return False
    open_window(f"http://{host}:{port}/?token={token}", browser)
    return True


link_app = typer.Typer(
    add_completion=False,
    help="Link other aegis servers: one link joins two servers both ways, and "
    "agents on each act on the other as at home.",
)
app.add_typer(link_app, name="link")

_ROOT_OPTION = typer.Option(
    None, help="Config root; default: the nearest ancestor holding .aegis.yaml."
)


def _link_store(root: Path | None):
    from .links import LinkStore
    from .roots import make_roots

    return LinkStore(make_roots(start=Path.cwd(), root=root).state_root / "links.json")


@link_app.command("add")
def link_add(
    name: str = typer.Argument(..., help="What the far server calls itself."),
    url: str = typer.Argument(..., help="Its page URL, e.g. https://dev.example"),
    root: Path | None = _ROOT_OPTION,
    server: str | None = typer.Option(
        None, "--as", help="This server's name, if serve runs with --name."
    ),
) -> None:
    """Link the server at URL, both ways. Reads its token from stdin, so it
    stays out of the shell history:
    `ssh far cat .aegis/state/token | aegis link add far URL`."""
    import getpass
    import sys

    from .links import Links, LinkError, probe
    from .ops import OpError

    token = sys.stdin.readline().strip()
    if not token:
        typer.echo("no token on stdin", err=True)
        raise typer.Exit(1)
    store = _link_store(root)
    own = server or socket.gethostname()
    try:
        welcome = asyncio.run(probe(url, token, own, getpass.getuser()))
    except LinkError as e:
        typer.echo(f"not linked: {e.message}", err=True)
        raise typer.Exit(1) from e
    if welcome.get("server") != name:
        typer.echo(
            f"not linked: that server calls itself {welcome.get('server')}, not {name}",
            err=True,
        )
        raise typer.Exit(1)
    links = Links(store.path.parent, own, getpass.getuser(), lambda *_: None)
    try:
        links.check(name, url)
    except OpError as e:
        typer.echo(f"not linked: {e.message}", err=True)
        raise typer.Exit(1) from e
    entries = store.load()
    entries.append(
        {
            "name": name,
            "url": url.rstrip("/"),
            "token": token,
            "added": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )
    store.save(entries)
    typer.echo(
        f"linked {name} at {url}, both ways; a running server picks it up "
        "within a second"
    )


@link_app.command("remove")
def link_remove(
    name: str = typer.Argument(...), root: Path | None = _ROOT_OPTION
) -> None:
    """Forget a link."""
    store = _link_store(root)
    entries = store.load()
    if not any(e["name"] == name for e in entries):
        typer.echo(f"no link named {name}", err=True)
        raise typer.Exit(1)
    store.save([e for e in entries if e["name"] != name])
    typer.echo(f"removed {name}")


@link_app.command("list")
def link_list(root: Path | None = _ROOT_OPTION) -> None:
    """The links this server holds: names and URLs, never tokens."""
    entries = _link_store(root).load()
    for e in entries:
        typer.echo(f"{e['name']:<16} {e['url']}")
    typer.echo(f"{len(entries)} links")


service_app = typer.Typer(
    add_completion=False, help="Run aegis under systemd, with the recommended unit."
)
app.add_typer(service_app, name="service")


def _ask_or(value, label: str, default, yes: bool):
    if value is not None:
        return value
    return default if yes else typer.prompt(label, default=default)


@service_app.command("install")
def service_install(
    user: str | None = typer.Option(None, help="The user the server runs as."),
    port: int | None = typer.Option(
        None, help=f"The port it serves on ({DEFAULT_PORT})."
    ),
    root: Path | None = typer.Option(
        None, help="The directory it serves; default: here."
    ),
    memory_high: str | None = typer.Option(
        None, help="MemoryHigh; default: about 70% of this host's RAM."
    ),
    memory_max: str | None = typer.Option(
        None, help="MemoryMax; default: about 80% of this host's RAM."
    ),
    aegis: str | None = typer.Option(
        None, help="The aegis executable; default: the one on PATH."
    ),
    output: Path = typer.Option(Path("aegis.service"), help="Where to write the unit."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the unit and write nothing."
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Take every default without asking."
    ),
) -> None:
    """Write a systemd unit for `aegis serve` and print the commands that
    install it. Never runs sudo."""
    import getpass
    import os
    import shutil
    import sys

    from . import service
    from .service import Unit, caps, mem_total, parse_size, render

    total = mem_total(service.MEMINFO.read_text())
    high, top = caps(total)
    exe = shutil.which("aegis") or str(Path(sys.argv[0]).resolve())
    unit = Unit(
        user=_ask_or(user, "User", getpass.getuser(), yes),
        root=Path(_ask_or(root, "Root directory", str(Path.cwd()), yes)).resolve(),
        port=int(_ask_or(port, "Port", DEFAULT_PORT, yes)),
        aegis=_ask_or(aegis, "aegis executable", exe, yes),
        path=os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        memory_high=_ask_or(memory_high, "MemoryHigh", high, yes),
        memory_max=_ask_or(memory_max, "MemoryMax", top, yes),
    )
    for key, v in (("MemoryHigh", unit.memory_high), ("MemoryMax", unit.memory_max)):
        if parse_size(v, total) is None:
            typer.echo(f"{key}={v} is not a size systemd reads, such as 5.5G", err=True)
            raise typer.Exit(1)
    text = render(unit)
    if dry_run:
        typer.echo(text, nl=False)
        return
    output.write_text(text)
    path = output.resolve()
    typer.echo(f"wrote {path}. To install and start it:\n")
    typer.echo(f"  sudo install -m 644 {path} /etc/systemd/system/{path.name}")
    typer.echo("  sudo systemctl daemon-reload")
    typer.echo(f"  sudo systemctl enable --now {path.name}")


token_app = typer.Typer(
    add_completion=False,
    help="The server's token. A running server applies a change at its next request.",
)
app.add_typer(token_app, name="token")


def _token_store(root: Path | None):
    import getpass

    from .roots import make_roots
    from .tokens import TokenStore

    roots = make_roots(start=Path.cwd(), root=root)
    return TokenStore(roots.state_root, getpass.getuser())


@token_app.command("revoke")
def token_revoke(
    name: str = typer.Argument(..., help="Whose token to end."),
    root: Path | None = _ROOT_OPTION,
) -> None:
    """Replace the server's token and print the new one."""
    from .ops import OpError

    try:
        new = _token_store(root).revoke(name)
    except OpError as e:
        typer.echo(e.message, err=True)
        raise typer.Exit(1) from e
    typer.echo(new)


async def _lock_request(port: int, token: str, params: dict) -> dict:
    import json

    from websockets.asyncio.client import connect
    from websockets.typing import Origin

    from .links import PROTO
    from .ops import OpError

    host = f"127.0.0.1:{port}"
    async with connect(f"ws://{host}/ws", origin=Origin(f"http://{host}")) as ws:
        await ws.send(json.dumps({"t": "hello", "proto": PROTO, "token": token}))
        async with asyncio.timeout(60):
            welcome = json.loads(await ws.recv())
            if welcome.get("t") != "welcome":
                raise OpError(
                    "connection_failed", "the Aegis server refused the connection"
                )
            await ws.send(
                json.dumps({"t": "call", "id": 1, "op": "fs.lock", "params": params})
            )
            while True:
                message = json.loads(await ws.recv())
                if message.get("t") == "reply" and message.get("id") == 1:
                    if error := message.get("error"):
                        raise OpError(error["code"], error["message"])
                    return message["result"]


def _file_lock_cli(action: str, selector: str, token_file: Path, port: int) -> None:
    from websockets.exceptions import WebSocketException

    from .ops import OpError

    try:
        cwd = str(Path.cwd().resolve())
        token = token_file.read_text(encoding="utf-8").strip()
        result = asyncio.run(
            _lock_request(port, token, {"action": action, "path": selector, "cwd": cwd})
        )
    except (OSError, ValueError, OpError, WebSocketException) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"{'Locked' if action == 'lock' else 'Unlocked'} {result['selector']}")
    for path in result["conflicts"]:
        typer.echo(f"Lock conflict (preserved): {path}", err=True)


@app.command("lock")
def lock(
    selector: str = typer.Argument(..., help="Repository path or quoted glob."),
    token_file: Path = typer.Option(
        ..., help="File containing the browser admin token."
    ),
    port: int = typer.Option(DEFAULT_PORT, help="Local Aegis server port."),
) -> None:
    """Pin current files using the local Aegis server's browser credential."""
    _file_lock_cli("lock", selector, token_file, port)


@app.command("unlock")
def unlock(
    selector: str = typer.Argument(..., help="The selector originally locked."),
    token_file: Path = typer.Option(
        ..., help="File containing the browser admin token."
    ),
    port: int = typer.Option(DEFAULT_PORT, help="Local Aegis server port."),
) -> None:
    """Release a pin using the local Aegis server's browser credential."""
    _file_lock_cli("unlock", selector, token_file, port)


@app.command("call")
def call(
    tool: str = typer.Argument(..., help="The tool, e.g. session_list."),
    args: list[str] = typer.Argument(
        None,
        help="key=value pairs (a value is read as JSON when it parses), "
        "or one JSON object; `-` reads the JSON object from stdin.",
    ),
) -> None:
    """Call one aegis tool as this session; prints its result."""
    from .call import call as run

    run(tool, args or [])


@app.command("tools")
def tools(
    name: str | None = typer.Argument(None, help="Show this tool's parameters."),
) -> None:
    """List the aegis tools, or one tool's description and JSON schema."""
    from .call import tools as run

    run(name)


async def _run_server(port: int, token: str, params: dict, timeout: float):
    """One ``run`` call on the server's websocket, as the admin this root's token is."""
    import json

    from websockets.asyncio.client import connect
    from websockets.exceptions import WebSocketException
    from websockets.typing import Origin

    from .links import PROTO
    from .ops import OpError

    host = f"127.0.0.1:{port}"
    try:
        async with connect(
            f"ws://{host}/ws",
            origin=Origin(f"http://{host}"),
            proxy=None,
        ) as ws:
            await ws.send(json.dumps({"t": "hello", "proto": PROTO, "token": token}))
            try:
                async with asyncio.timeout(30):
                    welcome = json.loads(await ws.recv())
            except TimeoutError as e:
                raise OpError(
                    "connection_failed", f"the aegis server on {host} did not answer"
                ) from e
            if welcome.get("t") != "welcome":
                raise OpError(
                    "connection_failed", "the aegis server refused the connection"
                )
            await ws.send(
                json.dumps({"t": "call", "id": 1, "op": "run", "params": params})
            )
            async with asyncio.timeout(timeout):
                while True:
                    message = json.loads(await ws.recv())
                    if message.get("t") == "reply" and message.get("id") == 1:
                        if error := message.get("error"):
                            raise OpError(error["code"], error["message"])
                        return message["result"]
    except (OSError, WebSocketException) as e:
        raise OpError("connection_failed", f"no aegis server on {host}: {e}") from e


@app.command()
def run(
    agent: str = typer.Option(..., "--agent", help="The agent preset that runs it."),
    prompt: str | None = typer.Option(
        None, "--prompt", help="The first message. `-` reads stdin."
    ),
    prompt_file: Path | None = typer.Option(
        None, "--prompt-file", help="Read the first message from this file."
    ),
    cwd: Path | None = typer.Option(None, "--cwd", help="Where the session starts."),
    schema_file: Path | None = typer.Option(
        None, "--schema", help="A JSON Schema (2020-12) for the final message."
    ),
    timeout_s: int = typer.Option(
        1800, "--timeout", help="Seconds before the run times out; at most 14400."
    ),
    retries: int = typer.Option(
        2, "--retries", help="Schema retries in the same session."
    ),
    permission: str | None = typer.Option(
        None,
        "--permission",
        help="read, write, auto or full; a run gets the lowest of it, the agent's and the caller's.",
    ),
    json_out: bool = typer.Option(
        False,
        "--json",
        help="Print only the value. On with a schema; without one, the message is "
        "parsed as JSON and a non-JSON message exits 11.",
    ),
    meta: Path | None = typer.Option(
        None, "--meta", help="Write the run's metadata here; never the value."
    ),
    keep: bool = typer.Option(
        False, "--keep", help="Leave the session open when the run ends."
    ),
    allow_self: bool = typer.Option(
        False, "--allow-self", help="Let an agent run itself."
    ),
    port: int = typer.Option(DEFAULT_PORT, "--port", help="The server's port."),
    root: Path | None = _ROOT_OPTION,
) -> None:
    """Run one agent, one prompt, one value: a fresh session, an optional schema."""
    import json as _json
    import os

    from .ops import OpError
    from .roots import make_roots
    from .run_ops import FAILED, REFUSALS, REFUSED, RUN_DEPTH

    if (prompt is None) == (prompt_file is None):
        typer.echo("give one of --prompt or --prompt-file", err=True)
        raise typer.Exit(2)
    if not 1 <= timeout_s <= 14400:
        typer.echo("--timeout must be from 1 to 14400 seconds", err=True)
        raise typer.Exit(2)
    if retries < 0:
        typer.echo("--retries cannot be negative", err=True)
        raise typer.Exit(2)
    if permission is not None:
        from .agents import PERMISSION_ORDER

        if permission not in PERMISSION_ORDER:
            typer.echo(f"no permission {permission!r}", err=True)
            raise typer.Exit(2)
    try:
        depth = int(os.environ.get(RUN_DEPTH, "0") or "0")
    except ValueError:
        typer.echo(f"{RUN_DEPTH} is not a number", err=True)
        raise typer.Exit(2) from None

    if prompt_file is not None:
        text = (
            sys.stdin.read()
            if str(prompt_file) == "-"
            else prompt_file.read_text(encoding="utf-8")
        )
    elif prompt == "-":
        text = sys.stdin.read()
    else:
        text = prompt or ""

    schema = None
    if schema_file is not None:
        from jsonschema import Draft202012Validator, SchemaError

        try:
            schema = schema_file.read_text(encoding="utf-8")
            Draft202012Validator.check_schema(_json.loads(schema))
        except (OSError, ValueError, SchemaError) as e:
            typer.echo(f"{schema_file}: not a JSON Schema: {e}", err=True)
            raise typer.Exit(2) from e

    where = Path.cwd() if cwd is None else Path(cwd).expanduser()
    if not where.is_absolute():
        where = Path.cwd() / where
    where = where.resolve()
    state_root = make_roots(start=Path.cwd(), root=root).state_root
    token_file = state_root / "token"
    if not token_file.is_file():
        typer.echo(f"no aegis server for {state_root}", err=True)
        raise typer.Exit(REFUSED)
    token = token_file.read_text(encoding="utf-8").strip()
    params = {
        "agent": agent,
        "prompt": text,
        "cwd": str(where),
        "schema": schema,
        "timeout_s": timeout_s,
        "retries": retries,
        "permission": permission,
        "keep": keep,
        "allow_self": allow_self,
        "depth": depth,
    }
    try:
        result = asyncio.run(_run_server(port, token, params, timeout=timeout_s + 120))
    except TimeoutError:
        typer.echo(f"the run did not answer within {timeout_s + 120} seconds", err=True)
        raise typer.Exit(13) from None
    except OpError as e:
        typer.echo(e.message, err=True)
        raise typer.Exit(REFUSED if e.code in REFUSALS else FAILED) from e

    if meta is not None:
        record = {
            "session": result["session"],
            "agent": result["agent"],
            "model": result["model"],
            "exit": result["exit"],
            "duration_ms": result["duration_ms"],
            "schema_sha256": result["schema_sha256"],
        }
        try:
            meta.write_text(_json.dumps(record, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            typer.echo(f"{meta}: {e}", err=True)
            raise typer.Exit(2) from e

    code = int(result["exit"])
    value = result["value"]
    if code != 0:
        if value not in (None, ""):
            typer.echo(
                value if isinstance(value, str) else _json.dumps(value, sort_keys=True),
                err=True,
            )
        if result.get("error"):
            typer.echo(result["error"], err=True)
        raise typer.Exit(code)

    if schema is not None or json_out:
        if schema is None and isinstance(value, str):
            try:
                value = _json.loads(value)
            except ValueError as e:
                typer.echo(value, err=True)
                typer.echo(f"not JSON: {e}", err=True)
                raise typer.Exit(11) from e
        typer.echo(
            _json.dumps(
                value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
        )
    else:
        typer.echo(value)


def _attest_mcp(url: str, token: str, params: dict, timeout: float):
    """One ``attest`` call over /mcp as the agent whose token this shell carries."""
    import httpx

    from .harness import HEADER, SHELL_HEADER

    try:
        r = httpx.post(
            url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "attest", "arguments": params},
            },
            headers={
                HEADER: token,
                SHELL_HEADER: "1",
                "Accept": "application/json, text/event-stream",
            },
            timeout=timeout,
        )
        r.raise_for_status()
    except httpx.HTTPError as e:
        typer.echo(f"aegis at {url} did not answer: {e}", err=True)
        raise typer.Exit(15) from e
    body = r.json()
    if "error" in body:
        message = body["error"].get("message", str(body["error"]))
        typer.echo(message, err=True)
        raise typer.Exit(15)
    result = body["result"]
    text = "\n".join(c.get("text", "") for c in result.get("content", []))
    if result.get("isError"):
        typer.echo(text, err=True)
        raise typer.Exit(15)
    import json as _json

    return _json.loads(text)


def _attest_ws(port: int, token: str, params: dict, timeout: float):
    """One ``attest`` call on the server's websocket, as the admin of this root."""
    import json as _json

    from websockets.asyncio.client import connect
    from websockets.exceptions import WebSocketException
    from websockets.typing import Origin

    from .links import PROTO
    from .ops import OpError

    host = f"127.0.0.1:{port}"

    async def call():
        try:
            async with connect(
                f"ws://{host}/ws",
                origin=Origin(f"http://{host}"),
                proxy=None,
            ) as ws:
                await ws.send(
                    _json.dumps({"t": "hello", "proto": PROTO, "token": token})
                )
                async with asyncio.timeout(30):
                    welcome = _json.loads(await ws.recv())
                if welcome.get("t") != "welcome":
                    raise OpError(
                        "connection_failed", "the aegis server refused the connection"
                    )
                await ws.send(
                    _json.dumps(
                        {"t": "call", "id": 1, "op": "attest", "params": params}
                    )
                )
                async with asyncio.timeout(timeout):
                    while True:
                        message = _json.loads(await ws.recv())
                        if message.get("t") == "reply" and message.get("id") == 1:
                            if error := message.get("error"):
                                raise OpError(error["code"], error["message"])
                            return message["result"]
        except (OSError, WebSocketException) as e:
            raise OpError("connection_failed", f"no aegis server on {host}: {e}") from e

    return asyncio.run(call())


def _attest_report(result: dict, as_json: bool) -> None:
    import json as _json

    document = result["document"]
    if as_json:
        typer.echo(
            _json.dumps(
                document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
        )
        return
    subject = document.get("subject") or {}
    where = subject.get("commit") or subject.get("path") or "?"
    typer.echo(f"{document['claim']}: {subject.get('kind')} {where}")
    typer.echo(f"verdict: {document['verdict']}")
    typer.echo(
        f"result: exit {document['result']['exit']} in "
        f"{document['result']['duration_ms']} ms"
    )
    typer.echo(f"key: {result['public']}")
    typer.echo(f"fingerprint: {result['fingerprint']}")
    typer.echo(f"wrote: {result['path']}")
    typer.echo(f"signature: {result['signature']}")


@app.command()
def attest(
    ctx: typer.Context,
    alias: str | None = typer.Argument(
        None,
        help="An alias under attest.commands, or verify, key or list.",
    ),
    target: str | None = typer.Argument(
        None, help="verify: the document; key: export or rotate."
    ),
    ref: str | None = typer.Option(None, "--ref", help="A SHA, branch or tag."),
    pr: int | None = typer.Option(None, "--pr", help="A GitHub pull request number."),
    tag: str | None = typer.Option(None, "--tag", help="A tag."),
    file: str | None = typer.Option(
        None, "--file", help="A file inside the repository."
    ),
    verdict: str = typer.Option("pass", "--verdict", help="pass or fail."),
    note: str | None = typer.Option(None, "--note", help="The reviewer's reasoning."),
    out: Path | None = typer.Option(
        None, "--out", help="Where to write the document and its .sig."
    ),
    evidence: list[str] = typer.Option(
        [], "--evidence", help="A file to hash at the subject; repeatable."
    ),
    expires_hours: int = typer.Option(
        72, "--expires-hours", help="How long the document is valid."
    ),
    timeout_s: int | None = typer.Option(
        None, "--timeout", help="Override the alias's timeout, in seconds."
    ),
    cwd: Path | None = typer.Option(
        None, "--cwd", help="The repository to resolve the subject in."
    ),
    signers: Path | None = typer.Option(
        None, "--signers", help="Allowed signers for verify."
    ),
    sig: Path | None = typer.Option(None, "--sig", help="The signature for verify."),
    expect: list[str] = typer.Option(
        [], "--expect", help="A field the document must carry: key=value; repeatable."
    ),
    all_keys: bool = typer.Option(
        False, "--all", help="key export: print the previous line too."
    ),
    json_out: bool = typer.Option(False, "--json", help="Print only JSON."),
    port: int = typer.Option(DEFAULT_PORT, "--port", help="The server's port."),
    root: Path | None = _ROOT_OPTION,
) -> None:
    """Run one attestation alias and sign it, or verify and manage the key.

    `aegis attest <alias> [--ref SHA|BRANCH|TAG | --pr N | --tag NAME |
    --file PATH] [--verdict pass|fail] [--note TEXT] [--out FILE]` runs the
    alias in the server, at one fixed subject, and writes FILE and FILE.sig.

    `aegis attest verify FILE [--signers FILE] [--expect k=v ...]` authenticates
    the signature, requires the fields and refuses an expired document.

    `aegis attest key export [--all]` prints the public line for
    `.constitution/trust/aegis.pub`; `aegis attest key rotate` makes a new one
    and keeps the old line for the overlap. `aegis attest list` prints the
    aliases this server configures.
    """
    import json as _json
    import os

    from . import attest as core
    from .config import Config
    from .ops import OpError
    from .roots import make_roots

    if alias is None:
        typer.echo(ctx.get_help())
        return

    roots = make_roots(start=Path.cwd(), root=root)
    import socket

    snapshot = Config(roots.config_root, host=socket.gethostname()).current()
    cfg = snapshot.attest

    if alias == "key":
        server = cfg.get("server") or f"aegis@{os.uname().nodename}"
        if target == "export":
            lines = core.export_lines(
                roots.state_root, cfg.get("key"), server, previous=all_keys
            )
            for line in lines:
                typer.echo(line)
            return
        if target == "rotate":
            lines, old = core.rotate_key(roots.state_root, cfg.get("key"), server)
            typer.echo(lines[0])
            if old:
                typer.echo(
                    "the previous line stays usable: aegis attest key export --all",
                    err=True,
                )
            return
        typer.echo("aegis attest key export|rotate", err=True)
        raise typer.Exit(2)

    if alias == "list":
        if cfg.get("error"):
            typer.echo(cfg["error"], err=True)
            raise typer.Exit(1)
        commands = cfg.get("commands") or {}
        if not commands:
            typer.echo(f"no attest aliases in {snapshot.path}")
            return
        for name in sorted(commands):
            node = commands[name]
            agents = ", ".join(node["agents"]) or "(person only)"
            independence = " independent" if node["independence"] else ""
            typer.echo(
                f"{name}\t{node['run']}\tagents: {agents}\t"
                f"timeout: {node['timeout']}s{independence}"
            )
        return

    if alias == "verify":
        if target is None:
            typer.echo("aegis attest verify FILE", err=True)
            raise typer.Exit(2)
        path = Path(target).expanduser()
        signers_file = signers
        if signers_file is None:
            try:
                repo = core.repo_root(Path.cwd())
            except core.AttestError:
                repo = Path.cwd()
            candidate = repo / ".constitution" / "trust" / "aegis.pub"
            if not candidate.is_file():
                typer.echo(f"{candidate} does not exist; pass --signers", err=True)
                raise typer.Exit(2)
            signers_file = candidate
        wanted: dict[str, str] = {}
        for pair in expect:
            key, sep, value = pair.partition("=")
            if not sep or not key:
                typer.echo(f"expected key=value, got {pair!r}", err=True)
                raise typer.Exit(2)
            wanted[key] = value
        try:
            report = core.verify(
                path, sig_path=sig, signers=signers_file, expect=wanted
            )
        except core.AttestError as e:
            typer.echo(f"{e.code}: {e.message}", err=True)
            raise typer.Exit(1) from e
        if json_out:
            typer.echo(_json.dumps(report, sort_keys=True, ensure_ascii=False))
        else:
            subject = report["subject"] or {}
            where = subject.get("commit") or subject.get("path") or "?"
            issuer = report["issuer"] or {}
            typer.echo(f"verified {report['claim']}: {subject.get('kind')} {where}")
            typer.echo(
                f"reviewer: {issuer.get('agent') or 'person'}"
                f" ({issuer.get('session') or 'no session'})"
            )
            typer.echo(f"verdict: {report['verdict']}")
            typer.echo(f"checks: {', '.join(report['checks']) or 'none'}")
            typer.echo(
                f"valid until {report['expires_at']} under {report['fingerprint']}"
            )
        return

    if sum(v is not None for v in (ref, pr, tag, file)) != 1:
        typer.echo("name exactly one of --ref, --pr, --tag or --file", err=True)
        raise typer.Exit(2)
    if verdict not in ("pass", "fail"):
        typer.echo("--verdict is pass or fail", err=True)
        raise typer.Exit(2)
    if not 1 <= expires_hours <= 24 * 365:
        typer.echo("--expires-hours is 1 to 8760", err=True)
        raise typer.Exit(2)
    where = Path.cwd() if cwd is None else Path(cwd).expanduser()
    if not where.is_absolute():
        where = Path.cwd() / where
    where = where.resolve()
    out_path = Path.cwd() / f"{alias}.json" if out is None else Path(out).expanduser()
    if not out_path.is_absolute():
        out_path = Path.cwd() / out_path
    params = {
        "alias": alias,
        "cwd": str(where),
        "ref": ref,
        "pr": pr,
        "tag": tag,
        "file": str(Path(file).expanduser()) if file else None,
        "verdict": verdict,
        "note": note,
        "out": str(out_path),
        "evidence": [
            str((Path.cwd() / Path(e).expanduser()).resolve())
            if not Path(e).expanduser().is_absolute()
            else str(Path(e).expanduser())
            for e in evidence
        ],
        "timeout_s": timeout_s,
        "expires_hours": expires_hours,
    }
    url, token = os.environ.get("AEGIS_MCP_URL"), os.environ.get("AEGIS_SESSION_TOKEN")
    try:
        if url and token:
            result = _attest_mcp(url, token, params, timeout=14400 + 120)
        else:
            token_file = roots.state_root / "token"
            if not token_file.is_file():
                typer.echo(f"no aegis server for {roots.state_root}", err=True)
                raise typer.Exit(15)
            result = _attest_ws(
                port,
                token_file.read_text(encoding="utf-8").strip(),
                params,
                timeout=14400 + 120,
            )
    except OpError as e:
        typer.echo(f"{e.code}: {e.message}", err=True)
        raise typer.Exit(15) from e
    except TimeoutError:
        typer.echo("the attestation did not answer before the timeout", err=True)
        raise typer.Exit(13) from None
    _attest_report(result, json_out)
    code = int(result["exit"])
    if code != 0:
        raise typer.Exit(min(code, 125))
    if result["document"]["verdict"] == "fail":
        raise typer.Exit(1)


completions_app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Install tab completions for bash, fish, zsh and nushell.",
)
app.add_typer(completions_app, name="completions")


@completions_app.command("install")
def completions_install(
    shell: str | None = typer.Argument(
        None, help="bash, fish, zsh or nushell. Default: this shell."
    ),
) -> None:
    """Install tab completions for a shell. Open a new shell afterwards."""
    from .completions import install

    install(shell)


@completions_app.command("show")
def completions_show(
    shell: str | None = typer.Argument(
        None, help="bash, fish, zsh or nushell. Default: this shell."
    ),
) -> None:
    """Print a shell's completion script."""
    from .completions import show

    typer.echo(show(shell))


pdfjs_app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Mozilla's PDF viewer, which PDF annotations need.",
)
app.add_typer(pdfjs_app, name="pdfjs")


@pdfjs_app.command("install")
def pdfjs_install() -> None:
    """Download Mozilla's PDF viewer (about 6 MB) and check it against its pinned hash."""
    from . import pdfjs

    if pdfjs.installed():
        typer.echo(f"pdf.js {pdfjs.VERSION} is already in {pdfjs.root()}")
        return
    try:
        where = pdfjs.install()
    except Exception as exc:  # noqa: BLE001 — a network or checksum failure, said plainly
        typer.echo(f"could not install pdf.js: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"installed pdf.js {pdfjs.VERSION} in {where}")
    typer.echo("reload aegis in the browser: PDFs open in it, with annotation tools")


def main() -> None:
    app()
