---
title: Web agents in Chrome
kind: howto
when: running Gemini, DeepSeek, Qwen or ChatGPT as an aegis agent through your signed-in Chrome extension, or understanding why those four consumer adapters are refused
hints:
  - The four consumer web adapters are disabled by their provider terms. #provider-terms
  - Use the official Codex CLI or a provider API instead. #what-to-use
---

The four consumer web adapters are disabled: Gemini web, DeepSeek web, Qwen web
and ChatGPT web. Each provider's own terms prohibit automated extraction of the
conversation, so aegis refuses to launch a new session, resume one, or read its
page. It does not substitute another harness and does not send the task to a
paid API on its own. Saved transcripts and files remain readable, and no stored
session is deleted.

## Provider terms

| Adapter | Instrument | Effective | Clause |
|---|---|---|---|
| ChatGPT web | [OpenAI Terms of Use](https://openai.com/policies/row-terms-of-use/) | January 1, 2026 | Automatically or programmatically extracting data or Output is prohibited. |
| Qwen web | [Qwen Service Agreement](https://qwen.ai/termsservice) | February 6, 2026 | Extracting data or outputting content through automated or programmatic means, and using bots to access the Service, are prohibited. |
| DeepSeek web | [DeepSeek Terms of Use](https://cdn.deepseek.com/policies/en-US/deepseek-terms-of-use.html) | March 27, 2026 | Capturing or copying any content of the Services with robots or other automatic setups is prohibited. |
| Gemini web | [Google Terms of Service](https://policies.google.com/terms) | July 30, 2026 | Automated access to content in violation of the page's machine-readable instructions is prohibited; `gemini.google.com/robots.txt` disallows `/app/` and `/chat/`. |

The assessment lives in `src/aegis/harnesses/web_agent/terms.py` with the source URL, the
clause and the date it was read. It is a reading of the primary text, not a
legal opinion. A provider that changes its terms, or a written authorization
that covers this use, changes that record in a reviewed commit.

## What to use

- Use the official Codex CLI for ChatGPT-class work: configure an agent with
  `harness: codex`. It keeps its normal sign-in, models and tools.
- Use an official provider API client for Gemini, DeepSeek or Qwen.
- Generic Chrome tools are unchanged. `browser_open`, `browser_click` and the
  other browser tools still drive a page you choose; this refusal covers only
  the four `web-*` harness adapters.

## What a refusal looks like

Spawning or resuming a blocked adapter records an actionable error instead of
opening a tab. For example:

```text
This session cannot start: ChatGPT web is unavailable. OpenAI Terms of Use,
effective January 1, 2026, prohibit automatically or programmatically
extracting data or Output (https://openai.com/policies/row-terms-of-use/).
aegis will not launch, resume or read this consumer web adapter, and it will
not switch to another harness or a paid API for you. Use the officially
supported Codex CLI by configuring an agent with `harness: codex`. The saved
transcript and files stay readable; nothing was deleted.
```

The same refusal reaches `session_spawn` when an agent selects a blocked
harness, and the Chrome bridge refuses before it touches a tab.

## How the driver worked

The code remains so a future, authorized adapter can be reinstated. The rest of
this page describes it; none of it starts while the assessment is blocked.

Gemini, DeepSeek, Qwen and ChatGPT ran as ordinary aegis sessions using your own
signed-in Chrome tabs. The common driver read completed responses through the
aegis extension and returned local command results to the same conversation.
There was no provider API key or additional OAuth flow.

## Start a session

Pair your browser in Settings → Chrome first (chrome). In a new session, choose
Gemini web, DeepSeek web, Qwen web or ChatGPT web from the Harness chip. The
agent preset still supplies its permissions, working directory and
instructions. The model and effort chips are hidden: choose the actual model,
research mode and other provider options in Chrome.

Automatic launch requires extension 0.5.3 or newer. Download and reload it
from Settings → Chrome after updating.

Send a task. The harness automatically opens and assigns a new provider tab
in the paired Chrome browser with Scripts enabled. Sign in if needed. New
sessions require an empty conversation; existing chats cannot be adopted.
Resuming a session returns to its saved conversation. Each backing tab belongs
to one web session at a time. The extension emulates an active page for the web
runtime without bringing the tab forward. Submissions use trusted Chrome input;
simultaneous web sessions serialize this short input step. Pause and disabling
Scripts also disable the background activation.

The transcript uses the usual prose, Bash and result rows. Its connection row
says when Chrome is disconnected, Scripts is off or the person must intervene.
Open in Chrome brings the backing tab forward. This action requires extension
0.5.1 or newer; download and reload it from Settings → Chrome after updating.

## Configure an agent

The four names are web-gemini, web-deepseek, web-qwen and web-chatgpt. For
example:

```yaml
agents:
  research:
    harness: web-gemini
    model: web
    effort: high
    permission: full
    description: Research online and prepare proposals for another agent.
```

The internal model value is web; the required effort field is ignored by this
driver. Starting a blocked adapter is refused with the message above. Extra MCP
servers are unsupported; the local aegis command provides aegis tools. Actual
provider model identity, token usage and cost are unavailable and are not
estimated.

## Simple conversations

Web agents answer messages without operational notices, automatic knowledge
hints or reminders about CPU, memory, disk, plans and idle time. This also
applies to resumed sessions. A normal final reply ends the turn automatically:
no `turn_end` call is needed. Explicit Aegis calls, including queues and their
result messages, remain available.

## Local commands

Web sessions receive a compact dedicated bridge brief: working directory,
permissions, Bash execution and tool discovery. The task is sent separately.
The normal coding-agent primer and ancestor AGENTS.md and CLAUDE.md files are
not injected automatically; relevant context is loaded on demand. The brief’s
acknowledgement cannot execute commands. A completed response requests one local command with a top-level
Bash fence whose first nonblank line is exactly the execution marker:

~~~~markdown
```bash
# aegis: execute
# Find Chrome's help page
aegis call help_search query="Chrome" limit=1
```
~~~~

Unmarked blocks, quoted examples, list-nested blocks and incomplete responses
do not run. Several marked blocks in one response are refused together. The
provider receives real stdout, stderr and the exit code as text. It must wait
for that result before continuing.

Commands run as Bash in the session's directory and environment, using its own
local aegis credentials. Discover a tool with `aegis tools <tool>` and invoke it
with `aegis call <tool> key=value`. The read and write permission levels refuse
all free-form Bash; auto and full allow it. Disabling the agent's harness tools
also refuses Bash. These levels are a dispatch policy, not an OS sandbox.

A command times out after 120 seconds. Remaining children in its process group
are stopped when the command returns, even if they redirected their output.
Keep required work in the foreground. Interrupt stops its process group and
asks the provider to stop generating. Each output stream sent to the provider
is capped at 64 KiB; the result names the full local output files when
truncated. Execution and message delivery are recorded durably. If a restart
leaves a command or a submission uncertain, aegis stops and asks for
reconciliation; it does not blindly execute or send again.

## Work in Chrome

Pause the tab in the extension before clicking, changing model or uploading
files. Resume when ready; the session waits while the person holds the tab.
Verification and sign-in dialogs also pause the driver. Manual messages and
completed replies are imported before the next aegis task; observed manual
prompts are labelled From Chrome and never consume a pending composer message.
Keep the tab on the saved conversation. Changing a completed response or
opening a different chat requires reconciliation before commands can continue.

Upload files manually in Chrome for now. Generated image and artifact import,
provider-specific research activity and automatic model changes are not exposed
by this first version. An agent can use `file_send` through local Bash for files
it already created in the aegis environment.
