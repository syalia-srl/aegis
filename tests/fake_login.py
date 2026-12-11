"""A stand-in for `claude auth login` (#946): replays synthetic screens.

Prints the login url and the paste prompt, then reads one line from the
terminal. FAKECODE replays "Login successful" and exits 0; anything else
replays the bad-code screen and exits 1. FAKE_LOGIN_SILENT=1 prints a screen no
recipe knows and waits.

The Claude screens are synthetic, not a recording: the real command needs a
browser and an account. They carry the words Anthropic's CLI prints, which is
what the recipe matches.
"""

import json
import os
import sys
import termios
import time
from pathlib import Path

DATA = Path(__file__).parent / "data" / "sign-in" / "claude"


def chunks(name: str) -> list[str]:
    return [json.loads(line)["data"] for line in (DATA / name).read_text().splitlines()]


def play(parts: list[str]) -> None:
    for part in parts:
        sys.stdout.write(part)
        sys.stdout.flush()


if os.environ.get("FAKE_LOGIN_SILENT"):
    play(["Something new happened.\r\n"])
    time.sleep(300)
    sys.exit(0)

if sys.stdin.isatty():
    attrs = termios.tcgetattr(0)
    attrs[3] &= ~termios.ECHO
    termios.tcsetattr(0, termios.TCSANOW, attrs)

if sys.argv[1:2] == ["opencode"]:
    # opencode auth login, OpenCode Go: the menu, a choice, the key prompt, a key.
    go = [
        json.loads(line)["data"]
        for line in (DATA.parent / "opencode" / "go.jsonl").read_text().splitlines()
    ]
    menu = next(i for i, c in enumerate(go) if "Ctrl" in c or "to select" in c) + 1
    play(go[:menu])
    sys.stdin.readline()
    key = next(i for i, c in enumerate(go) if "API key" in c) + 1
    play(go[menu:key])
    sys.stdin.readline()
    play(go[key:])
    sys.exit(0)

good = chunks("auth-login.jsonl")
cut = next(i for i, c in enumerate(good) if "Paste" in c) + 1
play(good[:cut])
line = sys.stdin.readline().strip()
if line == "FAKECODE":
    play(good[cut:])
    sys.exit(0)
bad = chunks("auth-login-bad-code.jsonl")
play(bad[next(i for i, c in enumerate(bad) if "Paste" in c) + 1 :])
sys.exit(1)
