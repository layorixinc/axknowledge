//! Streamable HTTP MCP client (JSON-RPC over POST; JSON or SSE replies). The server is stateless.

use crate::{CliError, Result, EXIT_CONNECT, EXIT_TOOL, EXIT_USAGE, VERSION};
use serde_json::{json, Map, Value};
use std::time::Duration;

pub const PROTOCOL: &str = "2025-06-18";

pub struct Session {
    agent: ureq::Agent,
    url: String,
    headers: Vec<(String, String)>,
    next_id: u64,
    protocol: Option<String>,
    session_id: Option<String>,
    connected: bool,
    tools: Option<Vec<Value>>,
}

enum Reply {
    Message(Value),
    Empty,
}

fn timeout() -> Result<f64> {
    match std::env::var("KG_TIMEOUT") {
        Ok(v) if !v.is_empty() => v
            .parse::<f64>()
            .ok()
            .filter(|t| *t > 0.0 && t.is_finite())
            .ok_or_else(|| CliError::new("KG_TIMEOUT must be a number of seconds", EXIT_CONNECT)),
        _ => Ok(60.0),
    }
}

fn identity() -> (String, String) {
    let client = std::env::var("KG_CLIENT")
        .ok()
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| gethostname::gethostname().to_string_lossy().chars().take(64).collect());
    let agent = std::env::var("KG_AGENT").ok().filter(|v| !v.is_empty()).unwrap_or_else(|| "axk-cli".into());
    (client, agent)
}

impl Session {
    /// Connect and complete the MCP handshake. A token is only sent to `url`; redirects are never followed.
    pub fn connect(url: &str, token: Option<&str>) -> Result<Session> {
        let t = timeout()?;
        let agent = ureq::AgentBuilder::new()
            .redirects(0)
            .timeout_connect(Duration::from_secs_f64(t.min(10.0)))
            .timeout_read(Duration::from_secs_f64(t))
            .timeout_write(Duration::from_secs_f64(t))
            .build();
        let (client, who) = identity();
        let mut headers = vec![("X-KG-Client".to_string(), client), ("X-KG-Agent".to_string(), who)];
        if let Some(token) = token {
            headers.push(("Authorization".into(), format!("Bearer {token}")));
        }
        let mut s = Session {
            agent,
            url: url.to_string(),
            headers,
            next_id: 0,
            protocol: None,
            session_id: None,
            connected: false,
            tools: None,
        };
        let init = s.request(
            "initialize",
            json!({"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "axk", "version": VERSION}}),
        )?;
        s.protocol = init.get("protocolVersion").and_then(Value::as_str).map(str::to_string);
        s.post(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}))?;
        s.connected = true;
        Ok(s)
    }

    fn status_error(&self, code: u16) -> CliError {
        let url = &self.url;
        match code {
            401 => CliError::new(
                format!("HTTP 401 from {url}: the storage token was refused (check {})", crate::storage::token_file().display()),
                EXIT_CONNECT,
            ),
            403 => CliError::new(format!("HTTP 403 from {url}: client outside the server's LAN or sent an Origin header"), EXIT_CONNECT),
            _ if !self.connected => CliError::new(format!("MCP handshake with {url} failed: HTTP {code}"), EXIT_CONNECT),
            _ => CliError::new(format!("HTTP {code} from {url}"), EXIT_CONNECT),
        }
    }

    fn post(&mut self, body: &Value) -> Result<Reply> {
        let mut req = self
            .agent
            .post(&self.url)
            .set("Content-Type", "application/json")
            .set("Accept", "application/json, text/event-stream");
        for (k, v) in &self.headers {
            req = req.set(k, v);
        }
        if let Some(p) = &self.protocol {
            req = req.set("MCP-Protocol-Version", p);
        }
        if let Some(sid) = &self.session_id {
            req = req.set("Mcp-Session-Id", sid);
        }
        let resp = match req.send_string(&body.to_string()) {
            Ok(r) => r,
            Err(ureq::Error::Status(code, _)) => return Err(self.status_error(code)),
            Err(ureq::Error::Transport(t)) => {
                return Err(CliError::new(format!("cannot reach {}: {t}", self.url), EXIT_CONNECT));
            }
        };
        if !(200..300).contains(&resp.status()) {
            return Err(self.status_error(resp.status()));
        }
        if let Some(sid) = resp.header("mcp-session-id") {
            self.session_id = Some(sid.to_string());
        }
        let sse = resp.content_type().starts_with("text/event-stream");
        let text = resp
            .into_string()
            .map_err(|e| CliError::new(format!("cannot read the reply from {}: {e}", self.url), EXIT_CONNECT))?;
        if text.trim().is_empty() {
            return Ok(Reply::Empty);
        }
        let id = body.get("id").cloned();
        let parse = |s: &str| serde_json::from_str::<Value>(s).ok();
        let message = if sse {
            sse_events(&text).iter().filter_map(|e| parse(e)).find(|m| m.get("id") == id.as_ref())
        } else {
            parse(&text)
        };
        message
            .map(Reply::Message)
            .ok_or_else(|| CliError::new(format!("invalid reply from {}", self.url), EXIT_CONNECT))
    }

    fn request(&mut self, method: &str, params: Value) -> Result<Value> {
        self.next_id += 1;
        let body = json!({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params});
        let message = match self.post(&body)? {
            Reply::Message(m) => m,
            Reply::Empty => return Err(CliError::new(format!("empty reply from {} to {method}", self.url), EXIT_CONNECT)),
        };
        if let Some(err) = message.get("error") {
            let text = err.get("message").and_then(Value::as_str).unwrap_or("error").to_string();
            if !self.connected {
                return Err(CliError::new(format!("MCP handshake with {} failed: {text}", self.url), EXIT_CONNECT));
            }
            return Err(CliError::new(text, EXIT_TOOL)
                .with("code", err.get("code").cloned().unwrap_or(Value::Null))
                .with("data", err.get("data").cloned().unwrap_or(Value::Null)));
        }
        Ok(message.get("result").cloned().unwrap_or(Value::Null))
    }

    /// Every tool, following `nextCursor` pages; cached for the session.
    pub fn tools(&mut self) -> Result<Vec<Value>> {
        if let Some(t) = &self.tools {
            return Ok(t.clone());
        }
        let mut all = Vec::new();
        let mut cursor: Option<String> = None;
        loop {
            let params = match &cursor {
                Some(c) => json!({"cursor": c}),
                None => json!({}),
            };
            let page = self.request("tools/list", params)?;
            all.extend(page.get("tools").and_then(Value::as_array).cloned().unwrap_or_default());
            cursor = page.get("nextCursor").and_then(Value::as_str).filter(|c| !c.is_empty()).map(str::to_string);
            if cursor.is_none() {
                break;
            }
        }
        self.tools = Some(all.clone());
        Ok(all)
    }

    pub fn call(&mut self, name: &str, arguments: Map<String, Value>) -> Result<Value> {
        let tools = self.tools()?;
        let Some(tool) = tools.iter().find(|t| t["name"] == name) else {
            return Err(CliError::new(format!("unknown tool: {name}"), EXIT_USAGE).with("available", names(&tools)));
        };
        let arguments = coerce_arguments(arguments, tool)?;
        let result = self.request("tools/call", json!({"name": name, "arguments": arguments}))?;
        let payload = result_payload(&result);
        if result.get("isError").and_then(Value::as_bool).unwrap_or(false) {
            if let Some(body) = error_body(&payload) {
                let mut err = CliError::new(body["message"].as_str().unwrap_or("").to_string(), EXIT_TOOL).with("tool", json!(name));
                for (k, v) in body.iter().filter(|(k, _)| *k != "message") {
                    err = err.with(k, v.clone());
                }
                return Err(err);
            }
            return Err(match payload {
                Value::String(s) => CliError::new(s, EXIT_TOOL).with("tool", json!(name)),
                other => CliError::new("tool returned an error", EXIT_TOOL).with("tool", json!(name)).with("result", other),
            });
        }
        Ok(payload)
    }
}

pub fn names(tools: &[Value]) -> Value {
    let mut n: Vec<String> = tools.iter().filter_map(|t| t["name"].as_str().map(str::to_string)).collect();
    n.sort();
    json!(n)
}

/// The `data:` payloads of each server-sent event.
fn sse_events(text: &str) -> Vec<String> {
    let mut events = Vec::new();
    let mut data: Vec<&str> = Vec::new();
    for line in text.lines().chain(std::iter::once("")) {
        if line.is_empty() {
            if !data.is_empty() {
                events.push(data.join("\n"));
                data.clear();
            }
        } else if let Some(d) = line.strip_prefix("data:") {
            data.push(d.strip_prefix(' ').unwrap_or(d));
        }
    }
    events
}

pub fn result_payload(result: &Value) -> Value {
    if let Some(s) = result.get("structuredContent").filter(|v| !v.is_null()) {
        return s.clone();
    }
    let mut texts = Vec::new();
    let mut others = Vec::new();
    for block in result.get("content").and_then(Value::as_array).into_iter().flatten() {
        if block.get("type") == Some(&json!("text")) {
            let text = block.get("text").and_then(Value::as_str).unwrap_or("");
            texts.push(serde_json::from_str(text).unwrap_or_else(|_| Value::String(text.to_string())));
        } else {
            others.push(block.clone());
        }
    }
    texts.extend(others);
    match texts.len() {
        0 => Value::Null,
        1 => texts.pop().unwrap(),
        _ => Value::Array(texts),
    }
}

/// WO-06: the server's {code, message, retryable, next} after the SDK's "Error executing tool X: " prefix.
pub fn error_body(payload: &Value) -> Option<Map<String, Value>> {
    let text = payload.as_str()?;
    let start = text.find('{')?;
    let body: Map<String, Value> = serde_json::from_str(&text[start..]).ok()?;
    (body.contains_key("code") && body.contains_key("message")).then_some(body)
}

pub fn schema_type(schema: &Value) -> Option<String> {
    match schema.get("type") {
        Some(Value::String(t)) => return Some(t.clone()),
        Some(Value::Array(ts)) => {
            if let Some(t) = ts.iter().filter_map(Value::as_str).find(|t| *t != "null") {
                return Some(t.to_string());
            }
        }
        _ => {}
    }
    for key in ["anyOf", "oneOf"] {
        for option in schema.get(key).and_then(Value::as_array).into_iter().flatten() {
            if let Some(t) = schema_type(option).filter(|t| t != "null") {
                return Some(t);
            }
        }
    }
    None
}

fn flag(key: &str) -> String {
    format!("--{}", key.replace('_', "-"))
}

/// Adapt CLI-produced scalars to the server's declared property types (e.g. id as int or str).
pub fn coerce_arguments(arguments: Map<String, Value>, tool: &Value) -> Result<Map<String, Value>> {
    let props = &tool["inputSchema"]["properties"];
    let mut out = Map::new();
    for (key, mut value) in arguments {
        let prop = props.get(&key).cloned().unwrap_or(json!({}));
        match schema_type(&prop).as_deref() {
            Some("string") if value.is_i64() || value.is_u64() => value = Value::String(value.to_string()),
            Some("integer") if value.is_string() => {
                let n: i64 = value.as_str().unwrap().trim().parse().map_err(|_| CliError::new(format!("{} must be an integer", flag(&key)), EXIT_USAGE))?;
                value = json!(n);
            }
            Some("array") if schema_type(prop.get("items").unwrap_or(&json!({}))).as_deref() != Some("string") => {
                value = json_items(&key, value)?;
            }
            _ => {}
        }
        out.insert(key, value);
    }
    Ok(out)
}

/// Arrays of objects (e.g. knowledge_remember_many --items) take JSON: one array, or one object per value.
fn json_items(key: &str, values: Value) -> Result<Value> {
    let Some(list) = values.as_array().filter(|l| l.iter().all(Value::is_string)) else {
        return Ok(values);
    };
    let mut items = Vec::new();
    for text in list {
        let parsed: Value = serde_json::from_str(text.as_str().unwrap())
            .map_err(|_| CliError::new(format!("{} takes JSON (an array or one object per option)", flag(key)), EXIT_USAGE))?;
        match parsed {
            Value::Array(a) => items.extend(a),
            other => items.push(other),
        }
    }
    Ok(Value::Array(items))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sse_and_payloads() {
        assert_eq!(sse_events("event: message\ndata: {\"a\":1}\n\ndata: x\ndata: y\n"), vec!["{\"a\":1}", "x\ny"]);
        assert_eq!(result_payload(&json!({"content": [{"type": "text", "text": "[1]"}, {"type": "image", "data": "x"}]})),
            json!([[1], {"type": "image", "data": "x"}]));
        assert_eq!(result_payload(&json!({"content": []})), Value::Null);
        assert!(error_body(&json!("Error executing tool t: {\"code\": \"X\", \"message\": \"m\"}")).is_some());
        assert!(error_body(&json!("plain")).is_none());
        assert_eq!(schema_type(&json!({"anyOf": [{"type": "null"}, {"type": "integer"}]})).as_deref(), Some("integer"));
        assert_eq!(schema_type(&json!({"type": ["null", "string"]})).as_deref(), Some("string"));
    }
}
