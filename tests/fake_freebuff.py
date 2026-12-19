"""A stand-in for the interactive Freebuff CLI on a PTY.

It emulates Freebuff 0.2.38's observed contract: a session-scoped config dir
under ``FREEBUFF_CONFIG_DIR``, a chat directory under
``projects/<cwd-basename>/chats/<id>/chat-messages.json``, a ready prompt,
bracketed-paste multiline input, a busy screen, and the saved user, text,
reasoning, tool and interrupted records. ``FAKE_FREEBUFF_LOG`` records every
turn and argv if set; ``FAKE_FREEBUFF_MODE`` selects login, takeover, hours or
normal screens.
"""

import datetime
import json
import os
import pathlib
import select
import signal
import sys
import time
import tty

READY = "Enter a coding task or / for commands"
BUSY = "Add to the current task (/ for commands)"


def log(event: str, **fields) -> None:
    path = os.environ.get("FAKE_FREEBUFF_LOG")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"event": event, **fields}, ensure_ascii=False) + "\n")


def draw(lines: list[str]) -> None:
    sys.stdout.write("\x1b[2J\x1b[H" + "\n".join(lines) + "\n")
    sys.stdout.flush()


def config_dir() -> pathlib.Path:
    raw = os.environ.get("FREEBUFF_CONFIG_DIR")
    if not raw:
        raise SystemExit("FAKE_FREEBUFF_CONFIG_DIR is required")
    return pathlib.Path(raw)


def write_messages(chat: pathlib.Path, messages: list[dict]) -> None:
    path = chat / "chat-messages.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(messages, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_messages(chat: pathlib.Path) -> list[dict]:
    try:
        data = json.loads((chat / "chat-messages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def main() -> None:
    argv = sys.argv[1:]
    resume = None
    for i, arg in enumerate(argv):
        if arg == "--continue" and i + 1 < len(argv):
            resume = argv[i + 1]
    log("start", argv=argv, cwd=os.getcwd(), config=str(config_dir()))

    mode = os.environ.get("FAKE_FREEBUFF_MODE", "normal")
    if mode == "login":
        draw(["Freebuff", "Press ENTER to login..."])
        while True:
            time.sleep(1)
    if mode == "takeover":
        draw(["Take over", READY, "Enter: take over  Esc: back to draft"])
        while True:
            time.sleep(1)
    if mode == "hours":
        draw(
            [
                READY,
                "Not enough hours for DeepSeek V4.1 Flash Fast: an hour on it "
                "takes 3 hours. Choose another model or visit "
                "https://freebuff.com/plans.",
                "Enter: choose another model  Esc: back to draft",
            ]
        )
        while True:
            time.sleep(1)

    cfg = config_dir()
    cwd = pathlib.Path(os.getcwd())
    project = cfg / "projects" / cwd.name
    chats = project / "chats"
    chats.mkdir(parents=True, exist_ok=True)
    if resume:
        chat = chats / resume
        (chat).mkdir(parents=True, exist_ok=True)
        # Real Freebuff also opens an empty sibling directory on --continue.
        (chats / f"scratch-{time.time_ns()}").mkdir(exist_ok=True)
    else:
        chat = chats / datetime.datetime.now(datetime.UTC).strftime(
            "%Y-%m-%dT%H-%M-%S.%fZ"
        )
        chat.mkdir(parents=True, exist_ok=True)
    (chat / "log.jsonl").touch()
    log("chat", id=chat.name, resume=resume, dir=str(chat))

    messages = read_messages(chat) if resume else []
    active: dict | None = None
    pasted = bytearray()
    state = "normal"
    esc_at = 0.0
    csi = bytearray()
    buf = bytearray()
    tty.setraw(0)
    draw([READY])

    def append_message(msg: dict) -> None:
        nonlocal messages
        messages = [*messages, msg]
        write_messages(chat, messages)
        log("message", record=msg)

    def finish_turn(interrupted: bool = False) -> None:
        nonlocal active
        if active is None:
            return
        prompt = active["text"]
        if interrupted:
            blocks = [{"type": "text", "content": "[response interrupted]"}]
        elif "tool" in prompt:
            blocks = [
                {
                    "type": "text",
                    "content": "I will call a tool.",
                    "textType": "reasoning",
                },
                {
                    "type": "tool",
                    "toolCallId": "call-1",
                    "toolName": "Bash",
                    "input": {"command": "echo hi"},
                    "output": "hi\n",
                },
                {"type": "text", "content": f"answer: {prompt}", "textType": "text"},
            ]
        else:
            blocks = [
                {"type": "text", "content": f"answer: {prompt}", "textType": "text"}
            ]
        append_message(
            {
                "id": f"ai-{time.time_ns()}",
                "variant": "ai",
                "content": "",
                "blocks": blocks,
                "timestamp": "00:00",
                "metadata": {"allowInlineAds": True},
                "isComplete": True,
                "credits": 0,
            }
        )
        active = None
        draw([READY])

    def submit(text: str) -> None:
        nonlocal active, buf
        if not text.strip():
            return
        log("submit", text=text)
        append_message(
            {
                "id": f"user-{time.time_ns()}",
                "variant": "user",
                "content": text,
                "timestamp": "00:00",
            }
        )
        if "linger" in text:
            delay = 0.5
        elif "slow" in text:
            delay = 60.0
        else:
            delay = 0.25
        active = {"text": text, "started": time.monotonic(), "delay": delay}
        draw([BUSY, "Session active"])

    while True:
        if (
            active is not None
            and not active.get("wait")
            and (time.monotonic() - active["started"] >= active["delay"])
        ):
            finish_turn()
        if state == "esc" and time.monotonic() - esc_at > 0.05:
            state = "normal"
            log("escape")
            if active is not None:
                finish_turn(interrupted=True)
        ready, _, _ = select.select([0], [], [], 0.05)
        if not ready:
            continue
        data = os.read(0, 4096)
        if not data:
            return
        for b in data:
            if state == "normal":
                if b == 0x1B:
                    state = "esc"
                    esc_at = time.monotonic()
                elif b in (13, 10):
                    if buf:
                        text = buf.decode("utf-8", "replace")
                        buf.clear()
                        submit(text)
                else:
                    buf.append(b)
            elif state == "esc":
                if b == ord("["):
                    state = "csi"
                    csi.clear()
                else:
                    # A bare Escape is Freebuff's cancel gesture.
                    state = "normal"
                    log("escape")
                    if active is not None:
                        finish_turn(interrupted=True)
            elif state == "csi":
                csi.append(b)
                if 0x40 <= b <= 0x7E:
                    if bytes(csi) == b"200~":
                        state = "paste"
                        pasted.clear()
                    elif bytes(csi) == b"201~":
                        state = "normal"
                    else:
                        state = "normal"
            elif state == "paste":
                pasted.append(b)
                if pasted.endswith(b"\x1b[201~"):
                    buf.extend(pasted[:-6])
                    pasted.clear()
                    state = "normal"


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    main()
