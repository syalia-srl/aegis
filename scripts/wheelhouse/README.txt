Aegis offline wheelhouse

Bring standard CPython 3.13 with venv and bundled pip on x86-64 Linux.
The release workflow verifies the archive on Ubuntu 24.04 with glibc
2.39. Check with python3.13 -VV, uname -m and getconf GNU_LIBC_VERSION.
COMPONENTS.txt lists versions, license metadata and bundled notices.

Before transferring a production release from a connected machine,
verify the GitHub attestations for the archive and its checksum file.
Use the archive's actual filename and version tag:

    archive=aegis-harness-VERSION-cp313-linux-x86_64-gnu.tar.gz
    tag=vVERSION
    for file in "$archive" "$archive.sha256"; do
        gh attestation verify "$file" --repo syalia-srl/aegis \
            --signer-workflow syalia-srl/aegis/.github/workflows/release.yml \
            --source-ref "refs/tags/$tag" || exit 1
    done

Transfer both files. On the disconnected host, set archive to the
filename again, verify the transferred bytes and extract the package.

    archive=aegis-harness-VERSION-cp313-linux-x86_64-gnu.tar.gz
    sha256sum -c "$archive.sha256" && tar -xzf "$archive"
    cd "${archive%.tar.gz}"

Use a fresh virtual environment. From the extracted directory run:

    python3.13 -m venv "$HOME/.venvs/aegis"
    . "$HOME/.venvs/aegis/bin/activate"
    PIP_CONFIG_FILE=/dev/null python -m pip --isolated --disable-pip-version-check install --no-index --no-cache-dir --find-links=./wheels --only-binary=:all: --require-hashes -r requirements.txt
    python -m pip check
    aegis --version

If pip reports a missing dependency or bad hash, check the target,
recheck the archive checksum and extract a fresh copy. The interpreter,
venv and pip must already be on the host.

For upgrades, back up workspace state and install into a new versioned
environment. Switch launchers after checking the new version. Retain the
previous environment and matching state for rollback. To remove Aegis,
delete its virtual environment. Keep the workspace and its state.

Bring a browser and an agent CLI configured to use a reachable local
model. In a new workspace run aegis init, then aegis doctor and aegis
serve. Preserve existing workspace configuration. Open the authenticated
loopback URL privately and keep credentials with the CLI.

To disable network measurements, set this in .aegis.yaml before
starting the server:

    network:
      enabled: false

On versions that support model_ranking, add this at the top level
to disable ranking downloads. Skip it on v2.22.0, which already
uses the ranking bundled with the package.

    model_ranking: false

Use host network controls if egress must be blocked. Cold-cache repository
mapping may need separately provisioned grammars. Browser automation,
speech, annotations and embedding assets are outside this bundle.
