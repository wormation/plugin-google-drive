# <img src="icons/drive.svg" width="36" height="36" alt=""> Google Drive for Wormation

`google-drive` 0.2.0 provides `drive.upload` with plugin-owned OAuth.
It requires Wormation 0.77.0 or newer with protocol 0.3 active on the
server and all workers. The worker streams each
input file directly to `POST https://www.googleapis.com/upload/drive/v3/files`.
Only the binary reference and metadata enter the workflow.

## Connect a test account

1. Enable the Drive API in Google Cloud. Create a web OAuth client and
   register the exact callback URL shown by Wormation.
2. Verify the package digest and install this plugin.
   Approve **Google · Drive file upload** (`drive`) and `accounts.google.com`,
   `oauth2.googleapis.com` and `www.googleapis.com`. Grant **binary-upload**
   and enable the plugin.
3. Create a credential named `Drive smoke account`. Select **Use OAuth app**
   for a Google client registered in **Admin settings → OAuth apps**, or
   enter the client ID and secret. Authorize
   `https://www.googleapis.com/auth/drive.file` with the test account.
4. Import `smoke.json` with the matching package version and component
   digest. For a live test, replace the placeholder download URL with an
   HTTPS fixture you can share with Google. Each run creates a file.
   Compare `fixture.bin` to the source and check `fileId` in Edit Fields.

## Upload and migration

Use HTTP Request with **Binary** output upstream. Leave Binary object ID at
`{{ $json.binary.id }}`. The ID must match the current input item and belong
to this tenant and run. Set a file name (1–1,024 UTF-8 bytes, no control
characters), optionally a source MIME type (default `application/octet-stream`)
and a **Parent folder**. Approve `choices:parentId` to search by name.
The picker lists only folders already available to this app under `drive.file`.
Page through the results if needed. You can also paste a folder URL such as
`https://drive.google.com/drive/folders/ABC`, type or map an ID, or leave
the field blank for the root. A link does not grant access to the folder.
Expressions are evaluated per item. Each successful upload produces one
receipt on `main`, in input order. Use `{{ $json.id }}` in the next node.
The only optional fields are `name`, `mimeType`, `parents` (an array),
`size` (a string) and `webViewLink`. For example:

```json
{"id":"file-7","name":"fixture.bin","mimeType":"application/octet-stream","parents":["folder_123"],"size":"42"}
```

The receipt excludes HTTP metadata, file bytes and the input reference.
A missing file ID fails the item. By default execution stops at the first
failure. With the error output enabled, remaining inputs continue and the
error identifies the original input.

Maximum file size: 5,000,000 bytes. Maximum response: 64 KiB. The host
limits this non-batched node to 16 uploads and one invocation deadline
(default 30 seconds; each upload requests at most 120 seconds). Larger
item sets fail before writing. Keep native nodes for other reference
patterns or flows exceeding those budgets. Review the draft replacement,
select the newly authorized account and publish separately. Restore and
republish the native revision to roll back; retain dependencies for pinned
runs. Automatic retries are disabled. After a lost or invalid reply check
Drive before retrying, as the upload may already have succeeded.

### Upgrading from 0.1.x

Keep the old plugin, provider, credentials and grants for pinned flows
and queued runs. Approve 0.2.0 separately, authorize a new Drive credential
and select it with the new version in a draft.
Check the file IDs and downstream action count before publishing. To roll
back, restore the previous revision and republish without replaying uploads.

## Verification

With Rust, `wasm32-unknown-unknown`, `wasm-tools` and the Wormation CLI:

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
sh build.sh
wasm-tools component wit plugin.wasm
wormation-server plugin pack --manifest manifest.toml \
  --component plugin.wasm --output target/google-drive.wormation-plugin
python3 -B parity.py --wormation ../../wormation
```

The parity test needs Docker, the debug server and the isolated worker
built by `python3 crates/plugin-host/fixtures/mock_worker.py` in core.
It uses disposable tenants and loopback responses for OAuth, fixture
downloads and uploads. It imports the smoke flow, then saves and reopens
an HTTP Request v2 draft with two distinct binaries. It checks multipart
digests, receipt fields, linked inputs, errors, limits and draft rollback.
Set `WORMATION_PREVIOUS_SERVER` to a pre-retirement server binary to seed
the disposable tenant. Add `--previous PATH_TO_DRIVE_0.1.1 --legacy-provider PATH_TO_GOOGLE_0.1.0`
to check an upgrade and rollback without replaying the old upload.
The component must export `wormation:node/node@0.3.0`. Use
`--bundle PATH --export-smoke smoke.json` to pin the flow to a verified
candidate. For published assets add `--marketplace`.

Releases use the [Wormation release action](https://github.com/wormation/plugin-release-action) on version tags matching the package manifest.
