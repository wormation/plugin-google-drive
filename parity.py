"""Compare installed Drive uploads to native uploads via the isolated mock worker."""
import argparse
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import uuid

ORIGIN = "https://www.googleapis.com"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com"
SCOPE = ORIGIN + "/auth/drive.file"
HOSTS = ["accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"]
NATIVE = "integration.googleDrive"
DOWNLOAD = dict(url="https://example.com/fixture.bin", responseFormat="binary")
CONFIG = dict(filename="Résumé 例.bin", parentId="folder_123")
ACCOUNT = "Drive smoke account"
LINK = "https://drive.google.com/file/d/example/view"
FILES = {"first.bin": b"\x00first", "second.bin": b"\xffsecond"}
MEDIA = "application/octet-stream"


def smoke_flow(kind, recipe):
    return {"format": 1, "variables": {}, "flows": [{
        "key": "4dede808-4095-4de9-a024-36497ac022c0", "name": "Google Drive · upload binary file",
        "credentials": [{"type": recipe, "name": ACCOUNT}],
        "settings": {"tags": ["node-smoke-test"], "timeout_ms": 180000},
        "definition": {"edges": [{"from": "start", "to": "download"}, {"from": "download", "to": "upload"},
                                 {"from": "upload", "to": "receipt"}],
                       "nodes": [
                           dict(id="start", type="trigger.start", position=dict(x=0, y=0), config={}),
                           dict(id="download", type="core.http", position=dict(x=280, y=0), config=DOWNLOAD),
                           dict(id="upload", type=kind, position=dict(x=560, y=0),
                                config=dict(filename="fixture.bin", credential="rustmation:credential:0")),
                           dict(id="receipt", type="core.set", position=dict(x=840, y=0),
                                config=dict(keepOnlySet=True, assignments=[
                                    dict(name="fileId", value="{{ $json.id }}")]))
                       ]}}]}


def output(call, run, node, port="main"):
    data = call("RunService/GetNodeData", runId=run, nodeId=node, side="DATA_SIDE_OUTPUT",
                sourceNodeId=node, sourcePort=port)
    assert data["selected"]["port"] == port, data
    return json.loads(data["itemsJson"])


def check_inputs(call, smoke, calls):
    """Reopen an HTTP v2 draft, then reject another item's valid run-local ID."""
    flow_id = smoke["id"]
    draft = deepcopy(smoke)
    nodes = {n["id"]: n for n in draft["nodes"]}
    nodes["download"].update(behaviorVersion=2, configJson=json.dumps(
        dict(DOWNLOAD, url="https://example.com/{{ $json.file }}")))
    config = dict(json.loads(nodes["upload"]["configJson"]), parentId=CONFIG["parentId"],
                  binaryId="{{ $json.binary.id }}", filename="{{ $json.binary.id }}.bin")
    nodes["upload"]["configJson"] = json.dumps(config)
    receipt = json.loads(nodes["receipt"]["configJson"])
    receipt["assignments"].append(dict(name="source", value="{{ $('download').linked().binary.id }}"))
    nodes["receipt"]["configJson"] = json.dumps(receipt)
    call("FlowService/SaveFlow", flow=draft, expectedDraftVersion=smoke["draftVersion"])
    saved = call("FlowService/GetFlow", id=flow_id)["flow"]
    download, = [n for n in saved["nodes"] if n["id"] == "download"]
    assert download["behaviorVersion"] == 2
    upload, = [n for n in saved["nodes"] if n["id"] == "upload"]
    assert json.loads(upload["configJson"]) == config
    for case in ("both", "stop", "collect"):
        calls.clear()
        if case != "both":
            upload["configJson"] = json.dumps(dict(config, binaryId="{{ $input.last().binary.id }}"))
        if case == "collect":
            upload["settings"] = {"onError": "ON_ERROR_ERROR_OUTPUT"}
        run = call("RunService/StartRun", flowId=flow_id, draft=saved,
                   inputJson=json.dumps([dict(file=name) for name in FILES]))["runId"]
        call("RunService/WatchRun", runId=run)
        status = call("RunService/GetRun", runId=run)["state"]["run"]
        downloads = output(call, run, "download")
        ids = [row["binary"]["id"] for row in downloads]
        assert len(set(ids)) == 2
        assert [row["binary"] for row in downloads] == [
            dict(id=ref, size=len(data)) for ref, data in zip(ids, FILES.values())]
        if case == "stop":
            assert status["status"] == "failed" and not calls
            continue
        assert status["status"] == "succeeded", status
        if case == "collect":
            failure, = output(call, run, "upload", "error")
            assert failure["error"].startswith("item 0:") and "selected input" in failure["error"]
            assert failure["item"] == downloads[0]
        receipts, linked, expected = [], [], []
        for ref, (name, data) in zip(ids, FILES.items()):
            if case == "collect" and ref == ids[0]:
                continue
            meta = dict(name=ref+".bin", mimeType=MEDIA, parents=["folder_123"])
            expected.append((meta, MEDIA.encode(), hashlib.sha256(data).hexdigest()))
            receipts.append(dict(meta, id=name, size=str(len(data)), webViewLink=LINK))
            linked.append(dict(fileId=name, source=ref))
        assert calls == expected
        assert output(call, run, "upload") == receipts
        assert output(call, run, "receipt") == linked
    calls.clear()
    restored = call("VersionService/RestoreVersion", flowId=flow_id, version=smoke["draftVersion"],
                    expectedDraftVersion=saved["draftVersion"])["flow"]
    assert restored["nodes"] == smoke["nodes"]
    assert not calls
    print("Two HTTP v2 binaries, linked receipts, stop/collect and draft rollback passed", flush=True)


def execute(call, kind, config, before=None):
    flow = call("FlowService/CreateFlow", name="Drive transfer")["flow"]
    start, = flow["nodes"]
    flow.update(nodes=[start, dict(id="download", type="core.http", configJson=json.dumps(DOWNLOAD)),
                       dict(id="upload", type=kind, configJson=json.dumps(config))],
                edges=[{"from": start["id"], "to": "download"}, {"from": "download", "to": "upload"}])
    run = call("RunService/StartRun", flowId=flow["id"], draft=flow,
               inputJson="[{}]", breakpointNodeIds=["upload"] if before else [])["runId"]
    if before:
        def paused():
            return call("RunService/GetRun", runId=run)["state"]["run"].get("breakpoint")
        api.cutover.ready(paused)
        pause = paused()
        before()
        call("RunService/ContinueRun", runId=run, pauseId=pause["id"])
    call("RunService/WatchRun", runId=run)
    if before:
        return call("RunService/GetRun", runId=run)["state"]["run"]
    return call("RunService/GetNodeData", runId=run, nodeId="upload", side="DATA_SIDE_OUTPUT")


def check(args):
    oauth = consent.OAuth(TOKEN)
    calls = []
    mode = "default"
    payload = b"\0\xffK\xc3\xa4se\r\n"

    def respond(method, path, headers, raw):
        if path == "/token":
            return oauth.exchange(method, path, headers, raw)
        if path == "/fixture.bin" or path[1:] in FILES:
            assert method == "GET" and headers["x-fixture-origin"] == "https://example.com"
            assert "Authorization" not in headers
            return 200, FILES.get(path[1:], payload)
        assert method == "POST" and headers["x-fixture-origin"] == ORIGIN
        assert path == "/upload/drive/v3/files?uploadType=multipart&fields=id%2Cname%2CmimeType%2Cparents%2Csize%2CwebViewLink&supportsAllDrives=true"
        assert headers["Authorization"] in ["Bearer access-native", "Bearer access-drive"]
        assert int(headers["Content-Length"]) == len(raw)
        prefix = "multipart/related; boundary="
        assert headers["Content-Type"].startswith(prefix)
        boundary = headers["Content-Type"][len(prefix):].encode()
        head = b"--" + boundary + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
        tail = b"\r\n--" + boundary + b"--\r\n"
        assert raw.startswith(head) and raw.endswith(tail)
        meta, part = raw[len(head):-len(tail)].split(b"\r\n--" + boundary + b"\r\nContent-Type: ", 1)
        mime, data = part.split(b"\r\n\r\n", 1)
        metadata = json.loads(meta)
        assert data in FILES.values() if mode == "pair" else data == payload
        calls.append((metadata, mime, hashlib.sha256(data).hexdigest()))
        if mode == "interrupted":
            return None, None
        if mode in ["expired", "denied"]:
            return (401 if mode == "expired" else 403), {"error": "access-drive"}
        if mode in ["limit", "oversize"]:
            return 200, b'{"id":"receipt"}'.ljust(65536 + int(mode == "oversize"))
        if mode == "missing-id":
            return 200, metadata
        file_id = next((name for name, blob in FILES.items() if data == blob), "receipt")
        return 200, dict(metadata, id=file_id, size=str(len(data)), body="ignored",
                         webViewLink=LINK, private=True, binary={"bytes": "ignored"},
                         status=200, headers=[]), {"X-Private": "ignored"}

    with api.tenant(respond) as call:
        first = call.sql("SELECT id FROM tenants")
        other = call("TeamService/CreateTenant", name="Second", slug="second")["tenantId"]
        call("TeamService/SwitchTenant", tenantId=other)
        foreign = json.loads(api.run(call, "core.http", DOWNLOAD, [{}])["itemsJson"])[0]
        call("TeamService/SwitchTenant", tenantId=first)
        native = call("CredentialService/CreateCredential", name="Native Drive", type="oauth2AuthorizationCode",
                      presetId="google-drive", fields=dict(origin=ORIGIN, authorizationUrl=AUTH,
                      tokenUrl=TOKEN+"/token", clientId="fixture", clientSecret="sentinel", scope=SCOPE))["credential"]["id"]
        oauth.authorize(call, native, "native", AUTH, SCOPE)
        provider = api.install(call, args.provider, "wormation/credential-provider-google" if args.marketplace else None)
        recipe, = [r for r in provider["credentialRequests"] if SCOPE in r["strategy"]]
        consent.activate(call, provider, [recipe["id"]], hosts=HOSTS)
        account = call("CredentialService/CreateCredential", type=recipe["id"], name=ACCOUNT,
                       fields=dict(client_id="fixture", client_secret="sentinel"))["credential"]["id"]
        oauth.authorize(call, account, "drive", AUTH, SCOPE)
        plugin = api.install(call, args.bundle, "wormation/plugin-google-drive" if args.marketplace else None)
        kind, = plugin["kinds"]
        component = base64.b64decode(json.loads(args.bundle.read_bytes())["component"], validate=True)
        assert kind == f"tenantpkg.google-drive.drive.upload@{plugin['version']}:{hashlib.sha256(component).hexdigest()}"
        target, = plugin["credentialRequests"]
        assert plugin["providerPin"] == provider["providerPin"] and SCOPE in target["strategy"]
        print(kind, target["id"], recipe["id"], hashlib.sha256(args.bundle.read_bytes()).hexdigest(), flush=True)
        operation, = plugin["operations"]
        assert operation["kind"] == kind and operation["operation"] == "binary-upload"
        activation = dict(package="google-drive", version=plugin["version"], installation=plugin["installation"],
                          enabled=True, hosts=HOSTS, approvedTypes=[target["id"]], acknowledgeUnsigned=True,
                          operations=[dict(operation, approved=True)])
        call("PluginService/SetPluginActivation", **activation)
        candidates = call("PluginService/ListPluginCredentials", package="google-drive",
                          version=plugin["version"])["candidates"]
        row, = [c for c in candidates if c["id"] == account]
        assert not row.get("reason") and not row.get("linked")
        call("PluginService/SetPluginActivation", **activation, changes=[
            dict(id=account, targetType=target["id"], revision=row["revision"], grant=True)])
        smoke = smoke_flow(kind, recipe["id"])
        if args.marketplace:
            assert json.loads(Path("smoke.json").read_text()) == smoke
        flow_id, = call("VersionService/ImportBundle", bundleJson=json.dumps(smoke))["flowIds"]
        saved = call("FlowService/GetFlow", id=flow_id)["flow"]
        node, = [n for n in saved["nodes"] if n["type"] == kind]
        assert json.loads(node["configJson"])["credential"] == account
        run = call("RunService/StartRun", flowId=flow_id, draft=saved, inputJson="[{}]")["runId"]
        call("RunService/WatchRun", runId=run)
        assert call("RunService/GetRun", runId=run)["state"]["run"]["status"] == "succeeded"
        assert calls == [({"name": "fixture.bin", "mimeType": "application/octet-stream"},
                          b"application/octet-stream", hashlib.sha256(payload).hexdigest())]
        assert output(call, run, "upload") == [dict(id="receipt", name="fixture.bin", mimeType=MEDIA,
                                                    size=str(len(payload)), webViewLink=LINK)]
        assert output(call, run, "receipt") == [dict(fileId="receipt")]
        mode = "pair"
        check_inputs(call, saved, calls)
        for mode, config, count, error in [
            ("default", dict(filename="fixture.bin"), 1, None),
            ("typed", dict(CONFIG, mediaType="text/plain; charset=utf-8", binaryId="{{ $json.binary.id }}"), 1, None),
            ("limit", CONFIG, 1, None), ("oversize", CONFIG, 1, "65536 bytes"),
            ("expired", CONFIG, 1, "authorize the credential again"),
            ("denied", CONFIG, 1, "check the parent folder"),
            ("missing-id", CONFIG, 1, "did not return valid file metadata"),
            ("interrupted", CONFIG, 1, "Google Drive upload"),
            ("max", CONFIG, 1, None), ("too-big", CONFIG, 0, "5,000,000 bytes")
        ]:
            if mode in ["max", "too-big"]:
                payload = (b"\0\xffK\xc3\xa4se\r\n" * 625001)[:5000000 + int(mode == "too-big")]
            pair = []
            for node, who in [(NATIVE, native), (kind, account)]:
                calls.clear()
                result = execute(call, node, dict(config, credential=who))
                assert "access-" not in json.dumps(result) and "sentinel" not in json.dumps(result)
                assert len(calls) == count and result["status"] == ("failed" if error else "succeeded"), (
                    mode, node, len(calls), result.get("error"))
                if error:
                    assert error in result["error"], (mode, node, result["error"])
                pair.append((calls.copy(), json.loads(result.get("itemsJson") or "[]")))
            assert pair[0] == pair[1], mode
            print(mode, count, "uploads per implementation", flush=True)
        calls.clear()
        payload = b"fixture"
        config = dict(CONFIG, credential=account)
        for item in [foreign, {"binary": {"id": str(uuid.uuid4())}}, {}]:
            result = api.run(call, kind, config, [item])
            assert result["status"] == "failed" and "binary" in result["error"] and not calls, result
        assert execute(call, kind, dict(config, binaryId=str(uuid.uuid4())))["status"] == "failed" and not calls
        result = api.run(call, kind, config, [foreign] * 17)
        assert "at most 16" in result["error"] and not calls
        api.check_second_version(call, args.bundle, dict(activation, operations=[]), flow_id)
        if args.migration:
            api.migration(call, [(NATIVE, native), (kind, account)], CONFIG, activation)
            assert not calls

        def withdraw():
            call("PluginService/SetPluginActivation", **dict(activation, operations=[]))
        assert execute(call, kind, config, withdraw)["status"] == "failed" and not calls
        call("PluginService/SetPluginActivation", **activation)
        oauth.revoked.add("refresh-drive")
        oauth.authorize(call, account, "drive", AUTH, SCOPE, expires=1)
        assert execute(call, kind, config)["status"] == "failed" and not calls
        assert "refresh-drive" in oauth.refreshes
        if args.export_smoke:
            args.export_smoke.write_text(json.dumps(smoke, ensure_ascii=False, indent=2)+"\n")
        print("Reference, operation grant and revoked consent checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wormation", type=Path, default=Path("../../wormation"))
    parser.add_argument("--bundle", type=Path, default=Path("target/google-drive.wormation-plugin"))
    parser.add_argument("--provider", type=Path, default=Path("../credential-provider-google/target/release-0.1.0/google-0.1.0.wormation-plugin"))
    parser.add_argument("--marketplace", action="store_true")
    parser.add_argument("--migration", action="store_true")
    parser.add_argument("--export-smoke", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.wormation.resolve() / "crates/plugin-host/fixtures"))
    import integration as api
    import consent
    check(args)
