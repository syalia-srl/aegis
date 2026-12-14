"""Connection lifetimes for browser-only Canvas runtime operations."""

import re
from collections.abc import Callable

RUNTIME_PREFIX = "canvas.runtime_"
DROP = RUNTIME_PREFIX + "disconnect"


class HostConnection:
    def __init__(self, valid: Callable[[], bool] = lambda: True):
        self.open = True
        self.valid = valid
        self.cleanup: list[Callable[[], None]] = []

    def live(self) -> bool:
        return self.open and self.valid()

    def close(self) -> None:
        self.open = False
        for callback in self.cleanup:
            callback()
        self.cleanup.clear()


class LinkedHosts:
    """One browser scope per authenticated link and originating browser."""

    def __init__(self, valid: Callable[[], bool]):
        self.valid = valid
        self.hosts: dict[str, HostConnection] = {}

    def receive(self, frame: dict) -> HostConnection | None:
        scope = frame.get("host_scope")
        op = frame.get("op")
        if not (
            isinstance(scope, str)
            and re.fullmatch(r"[a-f0-9]{32}", scope)
            and isinstance(op, str)
            and op.startswith(RUNTIME_PREFIX)
        ):
            return None
        if op == DROP:
            if host := self.hosts.pop(scope, None):
                host.close()
            return None
        if scope not in self.hosts:
            if len(self.hosts) >= 1024:
                return None
            self.hosts[scope] = HostConnection(self.valid)
        return self.hosts[scope]

    def close(self) -> None:
        for host in self.hosts.values():
            host.close()
        self.hosts.clear()
