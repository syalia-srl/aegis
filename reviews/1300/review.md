# PR #1300 constitutional review

**Approved** on 23 December 2026 at `b8c9ca0efe852aa34824254f92fba881f5cfd26f`
against `release/2.23` at `8c4c6912cb4eaf89b01d1ae88370cbaec51d1a7c`.
I reviewed the four changed files independently. I found no violation.

## Release failure and fix

The [v2.23.0 job](https://github.com/syalia-srl/aegis/actions/runs/51444435667/job/158969874723)
reported three missing Chromium headless shell 1243 errors and 4,737 passes.
The build skipped packaging and upload. All four dependent jobs skipped.
The image, static HTML and PDF cases run Chromium through the server.
Their slow marker leaves them in `not live and not browser and not quarantine`.

I reproduced all three failures with an empty `PLAYWRIGHT_BROWSERS_PATH`.
The other three annotation tests passed. With the matching browser from
the recovery installation, all 16 cases in `test_annotation_view.py` and
`test_version.py` passed under that selector on Python 3.13 with three workers.

The existing composite action installs Chromium and its system dependencies
after locked sync and tag validation, before pytest. Removing this step in
memory restored the entire parsed base workflow, including all five jobs,
permissions, digest checks and provenance. All 13 local wheelhouse recovery
cases passed. The project and lock both say 2.23.1. Only the editable
project version changed in the lock. Locked sync and `uv lock --check` passed.
The notes carry forward the 2.23 changes and explain the failed tag.

## Articles

- **HARNESS-1**. The browser renders local test inputs. It adds no provider data source.
- **HARNESS-2**. The installer introduces no provider login or credential handling.
- **HARNESS-3**. No adapter, provider request or OAuth behavior changed.
- **HARNESS-4**. All five official stable channels matched the manifest.
  I checked both base canary reports against all ten bounds. The
  [release review](../v2.23.1/review.md) records the results and limits.
- **SCOPE-1**. The patch changes no user, host or session ownership behavior.
- **SCOPE-2**. It changes no quota source, allocation or retry policy.

The local machine already had system libraries. I did not run the hosted
tag workflow or the full release suite. Integrated CI, benchmarks, nightly
and both bound runs remain with the coordinator. Revisit if the diff changes.
