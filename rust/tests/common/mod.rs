//! Test helpers: a minimal Streamable HTTP MCP server and a throwaway HOME.
#![allow(dead_code)]

use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;

pub const TOKEN: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

#[derive(Clone, Debug)]
pub struct Request {
    pub path: String,
    pub headers: Vec<(String, String)>,
    pub body: Value,
}

impl Request {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers.iter().find(|(k, _)| k.eq_ignore_ascii_case(name)).map(|(_, v)| v.as_str())
    }
}

pub struct Mock {
    pub base: String,
    pub requests: Arc<Mutex<Vec<Request>>>,
}

impl Mock {
    /// MCP URL for a route: "" (normal), "auth", "forbidden", "redirect", "sse", "badinit".
    pub fn url(&self, route: &str) -> String {
        if route.is_empty() { format!("{}/mcp", self.base) } else { format!("{}/{route}/mcp", self.base) }
    }

    pub fn calls(&self) -> Vec<Request> {
        self.requests.lock().unwrap().iter().filter(|r| r.body["method"] == "tools/call").cloned().collect()
    }
}

fn schema(props: Value, required: &[&str]) -> Value {
    json!({"type": "object", "properties": props, "required": required})
}

pub fn tools() -> Vec<Value> {
    let s = json!({"type": "string"});
    let i = json!({"type": "integer"});
    let opt_i = json!({"anyOf": [{"type": "integer"}, {"type": "null"}]});
    let opt_s = json!({"anyOf": [{"type": "string"}, {"type": "null"}]});
    let record = |extra: Value| {
        let mut p = json!({"space": s, "id": s});
        for (k, v) in extra.as_object().unwrap() {
            p[k] = v.clone();
        }
        p
    };
    vec![
        json!({"name": "knowledge_read", "description": "Read", "inputSchema":
            schema(record(json!({"offset": i, "length": i, "version": opt_i})), &["space", "id"])}),
        json!({"name": "knowledge_write", "inputSchema": schema(json!({"space": s, "subject": s, "relation": s,
            "target": s, "fact": s, "source": s}), &["space"])}),
        json!({"name": "knowledge_update", "inputSchema": schema(record(json!({"revision": i, "fact": opt_s})), &["space", "id", "revision"])}),
        json!({"name": "knowledge_search", "inputSchema": schema(json!({"query": s, "spaces": {"type": "array", "items": s},
            "limit": i, "mode": s, "revisions": s, "offset": i, "budget": i, "relation": opt_s}), &["query", "spaces"])}),
        json!({"name": "knowledge_remember", "inputSchema": schema(json!({"space": s, "subject": s}), &["space"])}),
        json!({"name": "knowledge_remember_many", "inputSchema": schema(json!({"space": s,
            "items": {"type": "array", "items": {"type": "object"}}}), &["space", "items"])}),
        json!({"name": "knowledge_audit", "inputSchema": schema(json!({"space": s, "limit": i, "offset": i}), &["space"])}),
        json!({"name": "echo_flags", "inputSchema": schema(json!({"flag": {"type": "boolean"}, "n": {"type": "number"},
            "tags": {"type": "array", "items": i}, "meta": {"type": "object"}, "target_id": s}), &[])}),
        json!({"name": "space_list", "inputSchema": schema(json!({}), &[])}),
        json!({"name": "space_create", "inputSchema": schema(json!({"space": s}), &["space"])}),
        json!({"name": "server_info", "inputSchema": schema(json!({}), &[])}),
        json!({"name": "storage_put", "inputSchema": schema(json!({"path": s, "value": {}, "kind": s, "overwrite": {"type": "boolean"}}), &["path"])}),
        json!({"name": "storage_get", "inputSchema": schema(json!({"path": s, "reveal_secret": {"type": "boolean"}}), &["path"])}),
        json!({"name": "storage_exists", "inputSchema": schema(json!({"path": s}), &["path"])}),
        json!({"name": "fail_tool", "inputSchema": schema(json!({}), &[])}),
        json!({"name": "rpc_error", "inputSchema": schema(json!({}), &[])}),
        json!({"name": "text_tool", "inputSchema": schema(json!({}), &[])}),
    ]
}

pub fn skill_digest() -> String {
    use sha2::{Digest, Sha256};
    let data = std::fs::read(repo().join("skills/axknowledge/SKILL.md")).unwrap();
    format!("{:x}", Sha256::digest(data))[..12].to_string()
}

pub fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf()
}

fn result_for(route: &str, name: &str, args: &Value) -> Value {
    match name {
        "fail_tool" => json!({"isError": true, "content": [{"type": "text", "text":
            "Error executing tool fail_tool: {\"code\": \"REVISION_CONFLICT\", \"message\": \"Revision conflict\", \"retryable\": false, \"next\": \"Read\"}"}]}),
        "text_tool" => json!({"content": [{"type": "text", "text": "hello"}]}),
        "space_list" => json!({"structuredContent": {"result": ["gamestudio", "project:x", "development"]},
            "content": [{"type": "text", "text": "{}"}]}),
        "server_info" => json!({"structuredContent": {"code": "c", "cli": "c", "skill": skill_digest(),
            "tools": {"count": tools().len(), "schema": "abc"}, "search": {"default_mode": "auto"},
            "release": {"version": env!("CARGO_PKG_VERSION"), "min_version": "0.1.0", "tag": concat!("v", env!("CARGO_PKG_VERSION"))},
            "storage": {"admin": true, "general": true}}}),
        "storage_get" if args["path"].as_str().unwrap_or("").contains("/secret/") =>
            json!({"structuredContent": {"path": args["path"], "kind": "text", "size": 6, "value": "s3cr3t"}}),
        "storage_get" => json!({"structuredContent": {"path": args["path"], "kind": "binary", "size": 2, "value": "AP8="}}),
        "storage_exists" => json!({"structuredContent": {"exists": false, "route": route}}),
        _ => json!({"structuredContent": {"tool": name, "arguments": args, "text": "한글"}}),
    }
}

fn respond(stream: &mut TcpStream, status: &str, content_type: &str, body: &[u8], extra: &str) {
    let head = format!("HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\n{extra}\r\n", body.len());
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body);
}

fn serve(stream: TcpStream, requests: Arc<Mutex<Vec<Request>>>) {
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut stream = stream;
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line).unwrap_or(0) == 0 {
            return;
        }
        let path = line.split_whitespace().nth(1).unwrap_or("/").to_string();
        let mut headers = Vec::new();
        let mut length = 0usize;
        loop {
            let mut h = String::new();
            if reader.read_line(&mut h).unwrap_or(0) == 0 {
                return;
            }
            let h = h.trim_end();
            if h.is_empty() {
                break;
            }
            if let Some((k, v)) = h.split_once(':') {
                if k.eq_ignore_ascii_case("content-length") {
                    length = v.trim().parse().unwrap_or(0);
                }
                headers.push((k.trim().to_string(), v.trim().to_string()));
            }
        }
        let mut body = vec![0u8; length];
        if reader.read_exact(&mut body).is_err() {
            return;
        }
        let body: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
        let req = Request { path: path.clone(), headers, body: body.clone() };
        requests.lock().unwrap().push(req.clone());
        let route = path.trim_start_matches('/').trim_end_matches("mcp").trim_end_matches('/').to_string();
        match route.as_str() {
            "forbidden" => { respond(&mut stream, "403 Forbidden", "text/plain", b"", ""); continue; }
            "redirect" => { respond(&mut stream, "307 Temporary Redirect", "text/plain", b"", "Location: /mcp\r\n"); continue; }
            "auth" if req.header("authorization") != Some(&format!("Bearer {TOKEN}")) => {
                respond(&mut stream, "401 Unauthorized", "text/plain", b"", "");
                continue;
            }
            _ => {}
        }
        let id = body.get("id").cloned();
        let method = body["method"].as_str().unwrap_or("");
        let reply = match method {
            "initialize" if route == "badinit" => json!({"error": {"code": -32600, "message": "Unsupported protocol"}}),
            "initialize" => json!({"result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                "serverInfo": {"name": "ax", "version": "1"}}}),
            "tools/list" => {
                let all = tools();
                let half = all.len() / 2;
                if body["params"]["cursor"] == "p2" {
                    json!({"result": {"tools": all[half..]}})
                } else {
                    json!({"result": {"tools": all[..half], "nextCursor": "p2"}})
                }
            }
            "tools/call" => {
                let name = body["params"]["name"].as_str().unwrap_or("");
                if name == "rpc_error" {
                    json!({"error": {"code": -32602, "message": "Invalid params", "data": {"x": 1}}})
                } else {
                    json!({"result": result_for(&route, name, &body["params"]["arguments"])})
                }
            }
            _ => { respond(&mut stream, "202 Accepted", "application/json", b"", ""); continue; }
        };
        let mut message = json!({"jsonrpc": "2.0", "id": id});
        for (k, v) in reply.as_object().unwrap() {
            message[k] = v.clone();
        }
        let text = serde_json::to_string(&message).unwrap();
        if route == "sse" {
            let sse = format!("event: message\ndata: {text}\n\n");
            respond(&mut stream, "200 OK", "text/event-stream", sse.as_bytes(), "");
        } else {
            respond(&mut stream, "200 OK", "application/json", text.as_bytes(), "");
        }
    }
}

pub fn mock() -> Mock {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    let requests = Arc::new(Mutex::new(Vec::new()));
    let shared = requests.clone();
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let r = shared.clone();
            thread::spawn(move || serve(stream, r));
        }
    });
    Mock { base, requests }
}

/// A throwaway HOME (HOME and USERPROFILE) plus the environment axk sees.
pub struct Home {
    pub dir: PathBuf,
    pub env: Vec<(String, String)>,
}

impl Home {
    pub fn new() -> Home {
        let dir = std::env::temp_dir().join(format!("axk-test-{}-{}", std::process::id(), unique()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir = dunce::canonicalize(&dir).unwrap();
        let user_env = dir.with_extension("user-env.json");
        let env = vec![
            ("HOME".into(), dir.display().to_string()),
            ("USERPROFILE".into(), dir.display().to_string()),
            ("AXK_USER_ENV_FILE".into(), user_env.display().to_string()),
        ];
        Home { dir, env }
    }

    pub fn path(&self, rel: &str) -> PathBuf {
        self.dir.join(rel)
    }

    pub fn user_env(&self) -> Value {
        std::fs::read(self.dir.with_extension("user-env.json"))
            .map(|d| serde_json::from_slice(&d).unwrap())
            .unwrap_or(json!({}))
    }

    /// Every file and directory under HOME, relative and sorted.
    pub fn snapshot(&self) -> Vec<String> {
        fn walk(root: &Path, dir: &Path, out: &mut Vec<String>) {
            if let Ok(entries) = std::fs::read_dir(dir) {
                for e in entries.flatten() {
                    let p = e.path();
                    out.push(p.strip_prefix(root).unwrap().display().to_string());
                    if p.is_dir() && !p.is_symlink() {
                        walk(root, &p, out);
                    }
                }
            }
        }
        let mut out = Vec::new();
        walk(&self.dir, &self.dir, &mut out);
        out.sort();
        out
    }
}

impl Drop for Home {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
        let _ = std::fs::remove_file(self.dir.with_extension("user-env.json"));
    }
}

fn unique() -> u64 {
    use std::sync::atomic::{AtomicU64, Ordering};
    static N: AtomicU64 = AtomicU64::new(0);
    N.fetch_add(1, Ordering::SeqCst)
}

pub fn exe() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_axk"))
}

pub struct Run {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
}

impl Run {
    pub fn json(&self) -> Value {
        serde_json::from_str(&self.stdout).unwrap_or_else(|e| panic!("stdout is not JSON ({e}): {}\nstderr: {}", self.stdout, self.stderr))
    }

    pub fn error(&self) -> Value {
        serde_json::from_str(&self.stderr).unwrap_or_else(|e| panic!("stderr is not JSON ({e}): {}", self.stderr))
    }
}

/// Run a program with the HOME environment, a working directory and optional stdin.
pub fn run_in(program: &Path, args: &[&str], home: &Home, cwd: &Path, url: Option<&str>, stdin: Option<&[u8]>) -> Run {
    let mut cmd = Command::new(program);
    cmd.args(args).current_dir(cwd).env_remove("KG_URL").env_remove("KG_STORAGE_TOKEN_FILE");
    for (k, v) in &home.env {
        cmd.env(k, v);
    }
    if let Some(url) = url {
        cmd.env("KG_URL", url).env("KG_TIMEOUT", "10");
    }
    cmd.stdin(if stdin.is_some() { Stdio::piped() } else { Stdio::null() });
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = cmd.spawn().unwrap();
    if let Some(data) = stdin {
        child.stdin.take().unwrap().write_all(data).unwrap();
    }
    let Output { status, stdout, stderr } = child.wait_with_output().unwrap();
    Run {
        code: status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&stdout).into_owned(),
        stderr: String::from_utf8_lossy(&stderr).into_owned(),
    }
}

pub fn axk(args: &[&str], home: &Home, url: Option<&str>, stdin: Option<&[u8]>) -> Run {
    run_in(&exe(), args, home, &home.dir, url, stdin)
}

/// Write a private storage token file and return its path.
pub fn token_file(home: &Home) -> PathBuf {
    let path = home.path("token");
    std::fs::write(&path, format!("{TOKEN}\n")).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
    }
    path
}
