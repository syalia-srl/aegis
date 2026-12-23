# Aegis Constitution

## Harness integration

**HARNESS-1. Source of provider information.** Aegis may use or present public provider metadata from outside the installed harness when the source of each value can be identified. For private quota information, Aegis may use a documented, read-only provider API when the installed harness does not provide a usable reading for that account. The reading must identify its source and observation time and apply only to the account or workspace authorized by the credential. All other nonpublic provider information must come from the installed harness. When no permitted source supplies a value, Aegis must treat it as unknown.

**HARNESS-2. Authentication.** The installed harness handles authentication with its provider. Aegis may invoke the harness and relay the status it reports. A read-only quota lookup permitted by HARNESS-1 may use an existing credential that the provider authorizes for that endpoint and for use by an external client. Implementing a provider authentication flow in Aegis is outside the project's scope.

**HARNESS-3. Terms of use.** Every use of a harness CLI, provider API or credential must be permitted by the provider terms applicable to that use. Aegis must never impersonate the official client in an OAuth flow.

**HARNESS-4. Release compatibility.** Every Aegis release must support the latest stable version published for each supported harness at release time. That version is the maximum of the release's declared compatibility range. The minimum is the oldest version for which compatibility can be demonstrated with the release candidate. Both bounds must be verified before publication. Aegis may raise the minimum when supporting a new stable harness version requires a breaking integration change. Aegis has no obligation to preserve compatibility with older versions in that case.

## Non-objectives

**SCOPE-1. Users.** Aegis has no user model of its own. Registering users, assigning sessions to identities managed by aegis, and operating as a multi-user service are outside the project's scope.

**SCOPE-2. Quotas.** Aegis may display quota information from the sources allowed by HARNESS-1. Managing multiple quotas, pooling or allocating them, and switching to another quota to continue a task are outside the project's scope.
