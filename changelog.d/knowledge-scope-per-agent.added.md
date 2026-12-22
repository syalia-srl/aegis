- **Skills and memories can now be scoped per agent.** An agent's `knowledge:`
  block in `.aegis.yaml` limits which of its own skills and memories appear
  under its messages, in `skill_search` and `memory_search`, and in
  `skill_read`, `skill_run`, `skill_tool` and `memory_read`, using `allow` or
  `deny` over names or globs, plus `hint: false` to drop the "may be
  relevant" block. Each session uses its own agent's block: there is no
  inheritance or meet with the session that started it. It is a relevance
  filter, not a security boundary, and it does not cover aegis's native
  harness tools, workspace sources, or repository know-how.
help: config#scope-an-agent
