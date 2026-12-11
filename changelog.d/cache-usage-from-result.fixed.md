- **A turn's cache share counts what its result reports when no message
  does.** An endpoint that sends the whole prompt on every assistant line and
  names the cache only on the final result (Command Code) showed `cache_hit:
  0` and the red alarm on a session whose calls were 97.6% cached. The result's
  usage now fills the window once per turn, replacing the entries whose
  messages reported none; Anthropic's per-message counting is unchanged.
