---
title: Harness sign-in
kind: howto
when: a session fails to sign in (a 401, "Not logged in"), or a harness needs to be signed in again
hints:
  - A failed Claude sign-in opens a card that runs claude auth login for you. #when-sign-in-fails
  - Sign in through Claude Code's own login; aegis never keeps the token. #official-claude-code-sign-in
---

Sessions in aegis sign in with your own subscription, through each harness's
own login. This page says what aegis does when a session fails to sign in, how
the official Claude Code login works here, and how the quota gauges read your
usage.

## Why sessions get logged out

Claude Code's stored sign-in (from its own login, `claude auth
login`) holds an access token that lasts about eight hours and a refresh token
that works once. When the access token expires, every running Claude Code
process tries to refresh it. The first one succeeds, the old refresh token
stops working, and the others fail with a 401. An aegis server runs many
sessions at once, so it meets this often. aegis cannot fix the race without
taking over the credential, which it does not do. It detects the failure and
opens the card that runs Claude Code's own login again.

## Renew from Settings or by an agent

**Settings → Harnesses** lists each harness aegis can sign in: whether it is
installed and its version. **Sign in** opens the same card in the session you
last looked at, without waiting for a turn to fail. The credential is the
harness's own, so aegis cannot say until when it lasts; run `claude auth
status --text` in a shell on the server to see Claude Code's own report.

An agent can open the card with the `signin_open` tool, for example to renew
before the sign-in expires. Only you can answer the card; the agent is woken
with `from aegis:login · renewed` when the sign-in is done.

## Official Claude Code sign-in

aegis never collects, stores, reads or passes on a Claude.ai credential or
session token. The sign-in is Claude Code's: aegis runs the published
`claude auth login` command in a terminal that keeps nothing on disk, and you
complete Anthropic's flow directly.

1. Press **Open sign-in page** and approve access in your browser.
2. If the page shows a code, press **Show terminal** and type it into the
   login there. The code goes to Claude Code, not into a field aegis reads.
3. Claude Code prints `Login successful` and writes its own credential, as it
   does in any terminal. aegis does not read that file.

If the login cannot start on the server, run `claude auth login` in a shell on
that machine as the server's user, then press **Start again** on the card.

An `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN`
already in the server's environment is inherited by every session unchanged:
aegis does not strip it or replace it. Claude Code's own precedence decides
which one it uses. To sign in through the browser instead, remove the variable
from the server's environment; that is your choice, not aegis's.

## When sign-in fails

When a turn fails to sign in (a 401, or "Not logged in"), every browser gets a
toast and the session's transcript shows a sign-in card. aegis runs the
harness's own login command on the server for you; for Claude that is
`claude auth login`. Sessions that fail while the card is open join its list
instead of opening another.

1. Press **Open sign-in page** and approve access in your browser.
2. If the page shows a code, press **Show terminal** and type it into the
   login there.

When Claude Code reports `Login successful`, every session on the list restarts
and is told to continue, and the card reads "Signed in". aegis does not check
or keep the credential; the official CLI already did both.

A wrong or expired code, **Cancel**, ten minutes without an answer, or a screen
aegis does not recognise ends the card as failed with the reason and the
login's last lines. The sessions keep waiting: **Start again** opens a new
card for them. A server restart ends an open card the same way.

For OpenCode the card runs `opencode auth login`. In 2.4.2, choose
**OpenCode**, then choose **OpenCode account** for a browser sign-in or **API
key (service account)** to paste a service account key. Older versions list
**OpenCode Go** and **OpenCode Console** separately. After the terminal
accepts a key, aegis checks it with one short turn on the first OpenCode
agent's model. A turn that OpenCode's provider refuses opens the card by itself.

**Show terminal** opens the terminal the login runs in, to see what it shows.
That terminal keeps nothing on disk, and any token on its screen is replaced
with `••••` before it is shown or kept. What you type on the card goes to the
login only: never into a transcript, a log or an agent's context. An agent can
see that a card is open but can never answer it.

## Quota with the harness's login

A harness login signs a Claude session in; it does not give aegis a second way
to read the account. Claude Code reports the five-hour, weekly and Opus windows
on each turn, and the gauges show those readings. They update as sessions run
and keep their last reading while none does; before the first turn reports,
the reading is unknown.

`aegis doctor` has no `claude.token` finding any more: there is no aegis-owned
Claude token file to report.
