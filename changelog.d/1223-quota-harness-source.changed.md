- **Quota gauges show only what the harness reports.** Claude now takes its
  five-hour and weekly windows from the harness's own turn report instead of
  reading the OAuth token and calling Anthropic's usage endpoint; Cursor and
  OpenCode Go, which report no quota and offer no official command, show the
  reading as unknown instead of reading their local keys for a private
  endpoint. No provider account is reached directly any more.
help: usage#where-a-quota-reading-comes-from
