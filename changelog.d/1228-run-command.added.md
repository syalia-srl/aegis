- **One agent, one prompt, one value.** `aegis run` starts a fresh session, waits
  for its turn and prints the final message, validating a JSON Schema and
  retrying in the same session with the error when the value does not match.
  The session is closed when the run ends unless `--keep` is given, and its
  permission is the lowest of the agent's, the flag and the caller's. The tool
  `run` does the same for an agent, and the exit code says whether the value was
  valid, missing, not JSON, off the schema, too slow, refused before it started
  or the harness failed.
help: run
