- **A cascade can fall to another harness or account.** An entry `- agent: X`
  in an agent's `models:` borrows X's harness, models, connection and pool
  while the session keeps its own role. Every start skips to the first free
  engine; a turn that exhausts one engine hands off to a session on the next,
  with the task, the last turns and an instruction to read the old session,
  and a queue task follows it. The session card names the engines it would
  fall to next ("· then sonnet").

help: config#cascades
