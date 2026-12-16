# Group page as mini Fleet (#1262)

Status: implemented

## Why

A tab group is the unit of a task. Its page already filtered the Fleet to open
members, but closed work vanished from that surface, spend lived only on Usage,
and rename sat only in the tab menu. The page should read as a mini Fleet for
the task: open cards, closed history, spend, and one-shot actions.

## Shape

- **Open members** — unchanged: Fleet cards for every live member (quiet and
  workers included), ranked as the Fleet ranks.
- **Closed history** — archived sessions whose meta still carries the group
  key, newest first, as an archive table under the cards (Read / Reopen).
- **Spend** — sum of each member's `cost_usd` (open + closed) and tokens from
  `usage_parts` for those log ids, on a band above the cards.
- **Actions** — Rename group on the band (same path as the menu / double-click
  / `session_group`). Ungroup and Archive stay on the group menu.
- **Ungroup and Archive group…** — the group menu's two actions as buttons
  on the band; both leave the page, which has no members afterwards.
- **Name it** — a button on the band, and an entry in the group head's menu,
  that has a cheap agent name the group from its work now.

## Ops

`group.get` `{group}` returns `{key, name, title, closed, cost_usd, tokens,
open}`. The client already has open members from the sessions channel.

`group.autoname` `{group}` returns `{name, title, agent}`. It is
`GroupNames.suggest`: no debounce; the agent is `group_names:`'s, else
`btw:`'s (`no_generator` says which line to add); it reads open members as the
automatic naming does, plus up to ten closed ones by handle and title; the
name replaces a pinned one and leaves it as pinned as it was. Owner only, this
server's groups only.

## Deliberately out of scope

- Keeping an empty group after its last open member archives (the record still
  deletes; history on the page applies while the group lives).
- Far-server spend aggregation beyond members this server already holds.
- A new agent tool: rename remains `session_group` / `group.rename`.
