# Google Drive for Wormation

`google-drive` provides `drive.upload` on Wormation 0.32.0 or newer with
protocol 0.3 active on the server and all workers. The worker streams each
input file directly to `POST https://www.googleapis.com/upload/drive/v3/files`.
Only the binary reference and metadata enter the workflow.

## Connect a test account

1. Enable the Drive API in Google Cloud. Create a web OAuth client and
   register the exact callback URL shown by Wormation.
2. Install [Google 0.1.0](https://github.com/wormation/credential-provider-google/releases/tag/v0.1.0).
   Approve **Google · Drive file upload** (`drive`) and `accounts.google.com`,
   `oauth2.googleapis.com` and `www.googleapis.com`. Create a credential named
   `Drive smoke account`, enter the client ID and secret and authorize
   `https://www.googleapis.com/auth/drive.file` with the test account.
3. Install this package, review its digest, approve the same hosts and
   Drive binding, grant **binary-upload** for this version and link that
   account explicitly. Enable the plugin.
4. Import `smoke.json`. Replace the placeholder download URL with a known
   HTTPS fixture you can share with Google. Run once and check the new
   `fixture.bin` in Drive against the source. Each run creates a file.

## Upload and migration

Use HTTP Request with **Binary** output upstream. Leave Binary object ID at
`{{ $json.binary.id }}`. The ID must match the current input item and belong
to this tenant and run. Set a file name (1–1,024 UTF-8 bytes, no control
characters), optionally a source MIME type (default `application/octet-stream`)
and an app-accessible parent folder ID. Leave the parent blank for the root.
Expressions are evaluated per item. The receipt contains `id` and whichever
of `name`, `mimeType`, `parents`, `size` and `webViewLink` Drive returned.

Maximum file size: 5,000,000 bytes. Maximum response: 64 KiB. The host
limits this non-batched node to 16 uploads and one invocation deadline
(default 30 seconds; each upload requests at most 120 seconds). Larger
item sets fail before writing. Keep native nodes for other reference
patterns or flows exceeding those budgets. Review the draft replacement,
select the newly authorized account and publish separately. Restore and
republish the native revision to roll back; retain dependencies for pinned
runs. Automatic retries are disabled. After a lost reply check Drive
before retrying, as the upload may already have succeeded.

## Verification

With Rust, `wasm32-unknown-unknown`, `wasm-tools` and the Wormation CLI:

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
sh build.sh
wormation-server plugin pack --manifest manifest.toml --provider-manifest provider.toml \
  --component plugin.wasm --output target/google-drive.wormation-plugin
python3 -B parity.py --wormation ../../wormation --provider PATH_TO_GOOGLE_BUNDLE
```

The parity test needs Docker, the debug server and the isolated worker
built by `python3 crates/plugin-host/fixtures/mock_worker.py` in core.
It uses disposable tenants and loopback responses for OAuth, fixture
downloads and uploads. Use `--bundle PATH --export-smoke smoke.json` for
a CI candidate. For published assets add `--marketplace` and, with the
matching core replacement catalog, `--migration` to test editor and MCP
review, publication, pinning and rollback.

Releases use the [Wormation release action](https://github.com/wormation/plugin-release-action) on version tags matching the package manifest.
