use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use wormation_plugin_sdk::guest_v3::{self as api, *};

struct Drive;
const KIND: &str = "drive.upload";
const URL: &str = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id%2Cname%2CmimeType%2Cparents%2Csize%2CwebViewLink&supportsAllDrives=true";
const FILE_ID: &str = "{{ $json.binary.id }}";
const CONTENT_TYPE: &str = "application/octet-stream";

#[derive(Deserialize)]
#[serde(default, rename_all = "camelCase")]
struct Config {
    binary_id: String,
    filename: String,
    media_type: String,
    parent_id: String,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            binary_id: FILE_ID.into(),
            filename: String::new(),
            media_type: CONTENT_TYPE.into(),
            parent_id: String::new(),
        }
    }
}

impl Config {
    fn parse(config: &Value) -> Result<Self, String> {
        let config: Self = serde_json::from_value(config.clone())
            .map_err(|error| format!("invalid Google Drive configuration: {error}"))?;
        if config.filename.trim().is_empty() {
            return Err("enter the Drive file name".into());
        }
        Ok(config)
    }
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DriveFile {
    id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    name: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    mime_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    parents: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    size: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    web_view_link: Option<String>,
}

fn folder_id(input: &str) -> Result<&str, String> {
    let input = input.trim();
    let Some(path) = input.strip_prefix("https://drive.google.com/drive/") else {
        return Ok(input);
    };
    let mut segments = path.split(['?', '#']).next().unwrap_or_default().split('/');
    let first = segments.next();
    let folders = if first == Some("u") {
        segments
            .next()
            .and_then(|n| n.parse::<u32>().ok())
            .ok_or("Invalid Drive account index")?;
        segments.next()
    } else {
        first
    };
    if folders != Some("folders") {
        return Err("Paste a Drive folder URL or folder ID".into());
    }
    segments
        .next()
        .filter(|id| !id.is_empty() && segments.all(str::is_empty))
        .ok_or_else(|| "Missing or invalid Drive folder ID".into())
}

fn upload(source: &Source) -> Result<String, String> {
    let render = |field: &str| -> Result<String, String> {
        let raw = host::render(field, source)?;
        Ok(
            match serde_json::from_str::<Value>(&raw).map_err(|_| "invalid rendered field")? {
                Value::String(s) => s,
                Value::Null => String::new(),
                value => value.to_string(),
            },
        )
    };
    let id = render("binaryId")?;
    uuid::Uuid::parse_str(id.trim()).map_err(|_| "invalid binary object ID")?;
    let name = render("filename")?;
    let mime = render("mediaType")?;
    let parent = render("parentId")?;
    let parent = folder_id(&parent)?;
    let metadata = multipart(name, &mime, parent)?;
    let reply = host::upload(
        &host::HttpRequest {
            method: "POST".into(),
            url: URL.into(),
            headers: vec![],
            body: None,
            timeout_ms: 120_000,
            max_response_bytes: 65536,
        },
        source,
        id.trim(),
        &metadata,
    )
    .map_err(|message| match message.as_str() {
        "plugin HTTP response exceeds requested limit" => {
            "Google Drive upload: response exceeds 65536 bytes".into()
        }
        "upload exceeds 5,000,000 bytes" => {
            "Google Drive upload is limited to 5 MB (5,000,000 bytes)".into()
        }
        _ => format!("Google Drive upload: {message}"),
    })?;
    receipt(reply, parent)
}

fn multipart(name: String, mime: &str, parent: &str) -> Result<String, String> {
    if name.trim().is_empty() || name.len() > 1024 || name.chars().any(char::is_control) {
        return Err("file name must contain 1 to 1024 bytes and no control characters".into());
    }

    let media_type: mime::Mime = (if mime.trim().is_empty() {
        CONTENT_TYPE
    } else {
        mime.trim()
    })
    .parse()
    .map_err(|_| "invalid file media type")?;
    if media_type
        .essence_str()
        .starts_with("application/vnd.google-apps.")
    {
        return Err("use the source media type for file uploads".into());
    }

    let mut metadata = json!({"name": name, "mimeType": media_type.essence_str()});
    if !parent.is_empty() {
        if parent.len() > 256
            || !parent
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
        {
            return Err("enter a valid Drive parent folder ID".into());
        }
        metadata["parents"] = json!([parent]);
    }

    Ok(json!({"mediaType":media_type.to_string(),"metadata":metadata}).to_string())
}

fn receipt(reply: host::HttpResponse, parent: &str) -> Result<String, String> {
    use http::StatusCode;
    let status = StatusCode::from_u16(reply.status).map_err(|_| "invalid HTTP status")?;
    match status {
        StatusCode::UNAUTHORIZED => {
            return Err(
                "Google Drive rejected the OAuth grant (HTTP 401); authorize the credential again"
                    .into(),
            );
        }
        status @ (StatusCode::FORBIDDEN | StatusCode::NOT_FOUND) if !parent.is_empty() => {
            return Err(format!(
                "Google Drive returned HTTP {status}; check the parent folder and permissions"
            ));
        }
        status if !status.is_success() => {
            return Err(format!("Google Drive upload returned HTTP {status}"));
        }
        _ => {}
    }

    let body = if status == StatusCode::NO_CONTENT && reply.body.is_empty() {
        Value::Null
    } else {
        serde_json::from_slice(&reply.body)
            .map_err(|_| "Google Drive upload: response is not valid JSON")?
    };
    let result: DriveFile = serde_json::from_value(body)
        .map_err(|_| "Google Drive did not return valid file metadata")?;
    if result.id.is_empty() {
        return Err("Google Drive did not return a file ID".into());
    }
    serde_json::to_string(&result).map_err(|_| "could not encode Google Drive file metadata".into())
}

impl api::exports::wormation::node::node::Guest for Drive {
    fn descriptors() -> Vec<Descriptor> {
        vec![Descriptor {
            kind: KIND.into(),
            display_name: "Google Drive".into(),
            category: "Integrations".into(),
            description: "Upload a workflow file to Google Drive.".into(),
            icon: "plugin:drive".into(),
            inputs: vec!["main".into()],
            outputs: vec!["main".into()],
            dynamic_outputs: false,
            automatic_retry: false,
            requires: vec![Capability::BinaryUpload, Capability::Expressions],
            config_schema: json!({"lookups":{"parentId":{
                "path":"/drive/v3/files",
                "query":{"q":{"value":"mimeType = 'application/vnd.google-apps.folder' and trashed = false"},
                    "fields":{"value":"nextPageToken,files(id,name)"},"pageSize":{"value":"25"},
                    "orderBy":{"value":"name"},"supportsAllDrives":{"value":"true"},"includeItemsFromAllDrives":{"value":"true"}},
                "page":{"cursor":"pageToken","next":"/nextPageToken"},
                "items":"/files","label":["/name"],"value":"/id"
            }},"fields":[
                {"name":"binaryId","label":"Binary object ID","type":"string","expression":true,"required":true,"default":FILE_ID},
                {"name":"filename","label":"File name","type":"string","expression":true,"required":true},
                {"name":"mediaType","label":"Media type","type":"string","expression":true,"default":CONTENT_TYPE},
                {"name":"parentId","label":"Parent folder","type":"string","expression":true,"default":"","placeholder":"My Drive root","description":"Search folders accessible to this app, paste a Drive folder URL or enter an ID. Leave blank for the root."}
            ]}).to_string(),
        }]
    }
    fn output_ports(_: String, _: String) -> Vec<String> {
        vec!["main".into()]
    }
    fn execute(kind: String, ctx: Context) -> Result<NodeResult, NodeError> {
        if kind != KIND || ctx.resumed {
            return Err(NodeError::Config(
                "Expected a fresh Drive invocation".into(),
            ));
        }

        let raw = serde_json::from_str(&ctx.config)
            .map_err(|_| NodeError::Config("Invalid configuration".into()))?;
        Config::parse(&raw).map_err(NodeError::Config)?;
        let mut rows = Vec::new();
        for port in ctx.inputs.iter().filter(|p| p.port == "main") {
            let items: Vec<serde::de::IgnoredAny> = serde_json::from_str(&port.items)
                .map_err(|_| NodeError::Config("Invalid input".into()))?;
            if items.len() > 16 {
                return Err(NodeError::Config(
                    "Drive permits at most 16 uploads per invocation".into(),
                ));
            }
            for index in 0..items.len() {
                let source = Source {
                    port: "main".into(),
                    index: index as u32,
                };

                let result = upload(&source);
                match result {
                    Ok(item) => rows.push(Outcome::Item(OutputItem {
                        port: "main".into(),
                        item,
                        origin: Some(source),
                    })),
                    Err(message) => {
                        rows.push(Outcome::Failure(ItemError {
                            origin: source,
                            message,
                        }));
                        if !ctx.collect_item_errors {
                            break;
                        }
                    }
                }
            }
        }
        Ok(NodeResult::Output(rows))
    }
}
api::export_v3!(Drive with_types_in api);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn folder_links_never_fall_back_to_root() {
        assert_eq!(folder_id("  ").unwrap(), "");
        assert_eq!(
            folder_id("https://drive.google.com/drive/u/1/folders/ab-C_2?usp=sharing").unwrap(),
            "ab-C_2"
        );
        assert_eq!(
            folder_id("https://drive.google.com/drive/folders/abc/").unwrap(),
            "abc"
        );
        for value in [
            "https://drive.google.com/drive/folders/",
            "https://drive.google.com/drive/folders/a/b",
            "https://other.invalid/drive/folders/abc",
        ] {
            assert!(
                folder_id(value)
                    .and_then(|id| multipart("a".into(), "", id))
                    .is_err()
            );
        }
    }
    #[test]
    fn validates_metadata_before_upload() {
        let name = "ü".repeat(512);
        assert!(multipart(name.clone(), "", &"a".repeat(256)).is_ok());
        for bad in [" ", "bad\nname", &format!("{name}x")] {
            assert!(multipart(bad.into(), "", "").is_err());
        }
        for bad in ["invalid", "application/vnd.google-apps.document"] {
            assert!(multipart("x".into(), bad, "").is_err());
        }
        for bad in ["../folder", &"a".repeat(257)] {
            assert!(multipart("x".into(), "", bad).is_err());
        }
        let metadata = multipart("x".into(), "text/plain; charset=utf-8", "a_b-1").unwrap();
        assert_eq!(
            serde_json::from_str::<Value>(&metadata).unwrap(),
            json!({
                "mediaType":"text/plain; charset=utf-8",
                "metadata":{"name":"x","mimeType":"text/plain","parents":["a_b-1"]}
            })
        );
    }

    fn parse(body: Value) -> Result<String, String> {
        receipt(
            host::HttpResponse {
                status: 200,
                headers: vec![("X-Request-Id".into(), "private".into())],
                body: body.to_string().into_bytes(),
            },
            "",
        )
    }

    #[test]
    fn only_returns_drive_receipt_fields() {
        let expected = json!({
            "id": "x", "name": "file.bin", "mimeType": CONTENT_TYPE,
            "parents": ["a", "b"], "size": "42", "webViewLink": "https://drive.google.com/file/d/x/view"
        });
        let mut reply = expected.clone();
        reply["binary"] = json!({"id":"private", "bytes":[1,2]});
        reply["body"] = json!("private");
        reply["headers"] = json!([]);
        reply["status"] = json!(200);
        assert_eq!(
            serde_json::from_str::<Value>(&parse(reply).unwrap()).unwrap(),
            expected
        );
        assert_eq!(
            parse(json!({"id":"x","parents":null,"private":true})).unwrap(),
            r#"{"id":"x"}"#
        );
    }

    #[test]
    fn requires_a_single_valid_file_receipt() {
        for bad in [
            json!({"id":""}),
            json!({"id":"x","size":42}),
            json!({"id":"x","parents":"a"}),
            json!({}),
            json!([{"id":"x"}]),
            Value::Null,
        ] {
            assert!(parse(bad).is_err());
        }
    }
}
