# Aegis Constitution

## Authority

**AUTH-1. Maintainer signature.** Creating, changing, deleting, or restoring the root `CONSTITUTION.md` requires the human maintainer's signature over the repository identity and the cryptographic digests of the exact previous and proposed text. The signed representation must distinguish an absent file from an empty file. The maintainer retains exclusive control of the signing credential.

**AUTH-2. Trusted authority.** Before admitting a constitutional change, the admission check must validate the signed transition under the previously trusted authority. At initial adoption, the maintainer establishes that authority independently of the candidate revision. The candidate must be unable to substitute its own trusted signer or disable enforcement.

## Verification

**VERIFY-1. Admission and publication.** Every revision admitted to main, and every artifact published, must carry a verifiable artifact from an independent reviewer. The check verifies that the artifact exists, authenticates it, and confirms that it names the exact revision and action. Without that artifact the action is blocked. How the reviewer establishes that the applicable articles are met is the reviewer's responsibility.

**VERIFY-2. Mechanical verification.** Each mechanically verifiable article must have a reproducible verification command identifiable by article ID. The command must evaluate the specified candidate in the specified event context and return a failing exit status if it detects a violation or lacks the evidence needed to decide.

**VERIFY-3. Independent judgment.** A reviewer agent who took no part in implementing the candidate change issues the artifact for every admission and every publication. The artifact identifies the reviewer, the repository, the exact candidate revision, the event and, where applicable, the pull request, and records the verdict and the reasoning. The check authenticates the artifact and establishes reviewer independence; it does not re-evaluate the reasoning.

**VERIFY-4. Challenging a verifier.** When a change affects a mechanically verifiable guarantee, its checker, or the inputs the checker observes, the reviewer must reproduce a permitted case and a deliberate violation on the final candidate. The checker must accept the permitted case and reject the violation for the expected reason. For a guarantee over a population, the challenge must include a case in which a required member disappears from the observed inputs while remaining subject to the article.

## Harness integration

**HARNESS-1. Source of provider information.** Aegis may use or present public provider metadata from outside the installed harness when the source of each value can be identified. All other external information about a provider must come from the installed harness. When the harness omits such a value, aegis must treat it as unknown.

**HARNESS-2. Authentication.** The installed harness handles authentication with its provider. Aegis may invoke the harness and relay the status it reports. Implementing a provider authentication flow in aegis is outside the project's scope.

**HARNESS-3. Terms of use.** Every aegis integration must use the harness CLI in accordance with the provider terms applicable to that use. Aegis must never impersonate the official client in an OAuth flow. To certify a change in how aegis uses a CLI or its credentials, the reviewer must identify the use assessed, the applicable terms and their date or version, and the provisions supporting the verdict.

## Non-objectives

**SCOPE-1. Users.** Aegis has no user model of its own. Registering users, assigning sessions to identities managed by aegis, and operating as a multi-user service are outside the project's scope.

**SCOPE-2. Quotas.** Aegis may display quota information reported by the installed harness. Managing multiple quotas, pooling or allocating them, and switching to another quota to continue a task are outside the project's scope.
