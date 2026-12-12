---
"security": patch
---

Move the constitutional verifier, trust root and protected admission/promotion
path into this repository. The authority is the protected `authority` ref; the
trusted workflows live on `main` and hold the issuer and deploy credentials in
separate protected environments. No external authority repository or runtime
is required.
