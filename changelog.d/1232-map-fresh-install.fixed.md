- **`aegis map` works again on a fresh install.** The wayfind dependency
  allowed tree-sitter-language-pack 2.x, where the calls wayfind makes moved
  onto `Pack` and tag queries stop matching, so `aegis map repo` exited 1 on
  its first grammar fetch. wayfind 0.1.2 bounds the pack below 2 until the API
  port lands (syalia-srl/wayfind#8).
