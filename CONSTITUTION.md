# Aegis Constitution

## Authority

**AUTH-1. Maintainer authorization.** Creating, changing, deleting, or restoring the root `CONSTITUTION.md` requires a signature under the trusted maintainer key over the repository identity and the cryptographic digests of the exact previous and proposed text. The signed representation must distinguish an absent file from an empty file. The maintainer may sign directly or explicitly delegate the act of signing a single identified transition. The delegation applies only to the approved repository and pair of digests, expires once the transition is signed, and grants no standing authority to sign another transition.

**AUTH-2. Trusted authority.** Before admitting a constitutional change, the admission check must validate the signed transition under the previously trusted authority. At initial adoption, the maintainer establishes that authority independently of the candidate revision. The candidate must be unable to substitute its own trusted signer or disable enforcement.

## Verification

**VERIFY-1. Admission and publication.** Every revision admitted to main, and every artifact published, must carry a verifiable artifact from an independent reviewer. The check verifies that the artifact exists, authenticates it, and confirms that it names the exact revision and action. Without that artifact the action is blocked. How the reviewer establishes that the applicable articles are met is the reviewer's responsibility.

**VERIFY-2. Mechanical verification.** Each mechanically verifiable article must have a reproducible verification command identifiable by article ID. The command must evaluate the specified candidate in the specified event context and return a failing exit status if it detects a violation or lacks the evidence needed to decide.

**VERIFY-3. Independent judgment.** A reviewer agent who took no part in implementing the candidate change issues the artifact for every admission and every publication. The artifact identifies the reviewer, the repository, the exact candidate revision, the event and, where applicable, the pull request, and records the verdict and the reasoning. The check authenticates the artifact and establishes reviewer independence; it does not re-evaluate the reasoning.

**VERIFY-4. Challenging a verifier.** When a change affects a mechanically verifiable guarantee, its checker, or the inputs the checker observes, the reviewer must reproduce a permitted case and a deliberate violation on the final candidate. The checker must accept the permitted case and reject the violation for the expected reason. For a guarantee over a population, the challenge must include a case in which a required member disappears from the observed inputs while remaining subject to the article.

## Harness integration

**HARNESS-1. Source of provider information.** Aegis may use or present public provider metadata from outside the installed harness when the source of each value can be identified. For private quota information, Aegis may use a documented, read-only provider API when the installed harness does not provide a usable reading for that account. The reading must identify its source and observation time and apply only to the account or workspace authorized by the credential. All other nonpublic provider information must come from the installed harness. When no permitted source supplies a value, Aegis must treat it as unknown.

**HARNESS-2. Authentication.** The installed harness handles authentication with its provider. Aegis may invoke the harness and relay the status it reports. A read-only quota lookup permitted by HARNESS-1 may use an existing credential that the provider authorizes for that endpoint and for use by an external client. Implementing a provider authentication flow in Aegis is outside the project's scope.

**HARNESS-3. Terms of use.** Every use of a harness CLI, provider API or credential must be permitted by the provider terms applicable to that use. Aegis must never impersonate the official client in an OAuth flow.

**HARNESS-4. Release compatibility.** Every Aegis release must support the latest stable version published for each supported harness at release time. That version is the maximum of the release's declared compatibility range. The minimum is the oldest version for which compatibility can be demonstrated with the release candidate. Both bounds must be verified before publication. Aegis may raise the minimum when supporting a new stable harness version requires a breaking integration change. Aegis has no obligation to preserve compatibility with older versions in that case.

## Non-objectives

**SCOPE-1. Users.** Aegis has no user model of its own. Registering users, assigning sessions to identities managed by aegis, and operating as a multi-user service are outside the project's scope.

**SCOPE-2. Quotas.** Aegis may display quota information from the sources allowed by HARNESS-1. Managing multiple quotas, pooling or allocating them, and switching to another quota to continue a task are outside the project's scope.
