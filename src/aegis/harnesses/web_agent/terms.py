"""What each provider's own terms allow a consumer web adapter to do.

These are readings of the provider's primary text, taken on the date in
``checked``. They are not a legal opinion and not a licence: a provider that
later changes its terms, or a person who holds a written authorization, changes
this record in a reviewed commit, with the new source beside it.

A blocked adapter refuses to launch, resume or read its page. It never
substitutes another harness, and it never sends the task to a paid API on its
own. The session's transcript and files stay readable; nothing is deleted.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Assessment:
    status: str
    instrument: str = ""
    url: str = ""
    effective: str = ""
    prohibits: str = ""
    guidance: str = ""
    checked: str = "2026-12-08"

    @property
    def blocked(self) -> bool:
        return self.status == "blocked"

    def refusal(self, label: str) -> str | None:
        """The actionable refusal for a blocked provider, or None when allowed."""
        if not self.blocked:
            return None
        return (
            f"{label} is unavailable. {self.instrument}, effective {self.effective}, "
            f"{self.prohibits} ({self.url}). aegis will not launch, resume or read this "
            "consumer web adapter, and it will not switch to another harness or a paid "
            f"API for you. {self.guidance} The saved transcript and files stay "
            "readable; nothing was deleted."
        )


PERMITTED = Assessment(status="permitted")

# Primary sources read on 2026-12-08. The clause is quoted so a reader can find
# it in the instrument without trusting this summary.
ASSESSMENTS = {
    "web-chatgpt": Assessment(
        status="blocked",
        instrument="OpenAI Terms of Use",
        url="https://openai.com/policies/row-terms-of-use/",
        effective="January 1, 2026",
        prohibits=(
            "prohibit automatically or programmatically extracting data or Output "
            "('What you cannot do')"
        ),
        guidance=(
            "Use the officially supported Codex CLI by configuring an agent with "
            "`harness: codex`."
        ),
    ),
    "web-qwen": Assessment(
        status="blocked",
        instrument="Qwen Service Agreement",
        url="https://qwen.ai/termsservice",
        effective="February 6, 2026",
        prohibits=(
            "prohibits extracting data or outputting content through automated or "
            "programmatic means, and using bots to access the Service (Section II.2)"
        ),
        guidance="Use an official Qwen API client or another supported harness.",
    ),
    "web-deepseek": Assessment(
        status="blocked",
        instrument="DeepSeek Terms of Use",
        url="https://cdn.deepseek.com/policies/en-US/deepseek-terms-of-use.html",
        effective="March 27, 2026",
        prohibits=(
            "prohibit capturing or copying any content of the Services with robots "
            "or other automatic setups (Section 3.5(3))"
        ),
        guidance="Use DeepSeek's official API or another supported harness.",
    ),
    "web-gemini": Assessment(
        status="blocked",
        instrument="Google Terms of Service",
        url="https://policies.google.com/terms",
        effective="July 30, 2026",
        prohibits=(
            "prohibit using automated means to access content in violation of the "
            "machine-readable instructions on the page ('Don't abuse our services'); "
            "gemini.google.com/robots.txt disallows /app/ and /chat/"
        ),
        guidance="Use the official Gemini API or another supported harness.",
    ),
}
