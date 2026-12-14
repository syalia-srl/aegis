"""One built-in web harness implementation, parameterized by its page adapter."""

from ..events import Catalog, Model
from ...harness import Launch
from ..common import DefaultHarness
from ...harness_ports import UnavailableGenerator
from .process import WebProcess
from .providers import Provider


class WebHarness(DefaultHarness):
    src = "web"
    tool_prefix = ""
    bin = ""  # built into aegis; no provider CLI to install or version-probe
    default_bin = ""
    steers_mid_turn = False
    steers_notices = False
    mcp_transports = frozenset()
    contains = frozenset({"harness_tools"})
    efforts = ()
    models_available = False
    models_why = "the model is chosen on the page"
    web = True

    def __init__(self, provider: Provider) -> None:
        self.provider = provider
        self.name, self.label = provider.name, provider.label
        self.generator = UnavailableGenerator(f"{self.label} has no one-shot calls")

    def resume_leftovers(
        self, resume_id: str, *, state_root, log_id: str, claude_home
    ) -> list:
        from pathlib import Path

        if not resume_id or "/" in resume_id or "\\" in resume_id:
            return []
        root = Path(state_root) / "browsers"
        if not root.is_dir():
            return []
        return [
            ("web", path)
            for path in root.iterdir()
            if path.name == resume_id or resume_id in path.name
        ]

    def process(self, launch: Launch) -> WebProcess:
        return WebProcess(launch, self.provider)

    async def probe(self, spec, stderr_path) -> Catalog:
        return Catalog(
            (),
            (
                Model(
                    "web",
                    "web",
                    self.label,
                    "Model and modes are selected in Chrome",
                    (),
                ),
            ),
        )
