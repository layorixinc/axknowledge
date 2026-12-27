//! WO-29 M1 / R1-R3 / R5: the axk binary against a mock MCP server (same contract as Python axk).
mod common;

use common::*;
use serde_json::{json, Value};

fn ok(run: &Run) -> Value {
    assert_eq!(run.code, 0, "stdout: {}\nstderr: {}", run.stdout, run.stderr);
    run.json()
}

fn failed(run: &Run, code: i32) -> Value {
    assert_eq!(run.code, code, "stdout: {}\nstderr: {}", run.stdout, run.stderr);
    run.error()
}

#[test]
fn m1_read_sends_typed_arguments_and_identity_headers() {
    let (m, h) = (mock(), Home::new());
    let out = ok(&axk(&["read", "-s", "gamestudio", "--id", "x"], &h, Some(&m.url("")), None));
    assert_eq!(out, json!({"tool": "knowledge_read", "arguments": {"space": "gamestudio", "id": "x", "offset": 0, "length": 3000}, "text": "한글"}));
    // Python axk prints the same JSON layout: two-space indent, non-ASCII kept, key order kept.
    assert!(ok_text(&axk(&["read", "-s", "gamestudio", "--id", "x"], &h, Some(&m.url("")), None)).contains("\"text\": \"한글\""));
    let call = m.calls().pop().unwrap();
    assert_eq!(call.header("x-kg-agent"), Some("axk-cli"));
    assert!(call.header("x-kg-client").is_some_and(|c| !c.is_empty()));
    assert!(call.header("accept").unwrap().contains("text/event-stream"));
    assert!(call.header("authorization").is_none(), "knowledge commands send no token");
    let methods: Vec<String> = m.requests.lock().unwrap().iter().map(|r| r.body["method"].as_str().unwrap_or("").to_string()).collect();
    assert_eq!(&methods[..2], ["initialize", "notifications/initialized"]);
}

fn ok_text(run: &Run) -> String {
    assert_eq!(run.code, 0, "{}", run.stderr);
    run.stdout.clone()
}

#[test]
fn m1_tool_error_body_is_flattened() {
    let (m, h) = (mock(), Home::new());
    let err = failed(&axk(&["fail_tool"], &h, Some(&m.url("")), None), 1);
    assert_eq!(err, json!({"error": "Revision conflict", "tool": "fail_tool", "code": "REVISION_CONFLICT", "retryable": false, "next": "Read"}));
}

#[test]
fn m1_jsonrpc_error_keeps_code_and_data() {
    let (m, h) = (mock(), Home::new());
    let err = failed(&axk(&["rpc_error"], &h, Some(&m.url("")), None), 1);
    assert_eq!(err, json!({"error": "Invalid params", "code": -32602, "data": {"x": 1}}));
}

#[test]
fn m1_plain_text_results_and_sse_responses() {
    let (m, h) = (mock(), Home::new());
    assert_eq!(ok(&axk(&["text_tool"], &h, Some(&m.url("")), None)), json!("hello"));
    let out = ok(&axk(&["read", "-s", "g", "--id", "x"], &h, Some(&m.url("sse")), None));
    assert_eq!(out["text"], "한글");
}

#[test]
fn m1_connection_failures_exit_3() {
    let (m, h) = (mock(), Home::new());
    let err = failed(&axk(&["space-list"], &h, Some(&m.url("forbidden")), None), 3);
    assert!(err["error"].as_str().unwrap().contains("HTTP 403"), "{err}");
    let err = failed(&axk(&["space-list"], &h, Some(&m.url("redirect")), None), 3);
    assert!(err["error"].as_str().unwrap().contains("307"), "redirects are never followed: {err}");
    let err = failed(&axk(&["space-list"], &h, Some(&m.url("badinit")), None), 3);
    assert!(err["error"].as_str().unwrap().contains("handshake"), "{err}");
    let err = failed(&axk(&["space-list"], &h, Some("http://127.0.0.1:9/mcp"), None), 3);
    assert!(err["error"].as_str().unwrap().contains("cannot reach"), "{err}");
    assert_eq!(m.requests.lock().unwrap().iter().filter(|r| r.path == "/mcp").count(), 0, "redirect target was requested");
}

#[test]
fn r1_search_arguments_match_python() {
    let (m, h) = (mock(), Home::new());
    let out = ok(&axk(&["search", "타일 크기", "--spaces", "a,b", "c", "-n", "3", "--mode", "local", "--revisions", "all",
        "--relation", "Decision"], &h, Some(&m.url("")), None));
    let args = serde_json::to_string(&out["arguments"]).unwrap();
    assert_eq!(args, r#"{"query":"타일 크기","spaces":["a","b","c"],"limit":3,"mode":"local","revisions":"all","offset":0,"budget":12000,"relation":"Decision"}"#);
    let err = failed(&axk(&["search", "q", "--spaces", "Upper"], &h, Some(&m.url("")), None), 2);
    assert!(err.to_string().contains("lower-case") || err.to_string().contains("lower"), "{err}");
}

#[test]
fn r1_usage_errors_exit_2() {
    let (m, h) = (mock(), Home::new());
    let err = failed(&axk(&["update", "-s", "g", "--id", "x", "--revision", "1"], &h, Some(&m.url("")), None), 2);
    assert_eq!(err["error"], "update requires at least one of --subject, --relation, --target, --fact, --source");
    let run = axk(&["read", "-s", "g"], &h, Some(&m.url("")), None);
    assert_eq!(run.code, 2, "missing --id is a usage error");
    let err = failed(&axk(&["no_such_tool"], &h, Some(&m.url("")), None), 2);
    assert_eq!(err["error"], "unknown command or tool: no_such_tool");
    assert!(err["tools"].as_array().unwrap().contains(&json!("knowledge_read")));
    let run = axk(&["write", "-s", "g", "--subject", "s", "--relation", &"r".repeat(101), "--target", "t", "--fact", "f",
        "--source", "x"], &h, Some(&m.url("")), None);
    assert_eq!(run.code, 2, "relation over 100 characters");
    assert!(m.calls().is_empty());
}

#[test]
fn r1_fact_from_stdin_and_record_fields_in_order() {
    let (m, h) = (mock(), Home::new());
    let out = ok(&axk(&["write", "-s", "g", "--subject", "s", "--relation", "r", "--target", "t", "--fact", "-", "--source", "x"],
        &h, Some(&m.url("")), Some("본문 한 줄\n".as_bytes())));
    assert_eq!(serde_json::to_string(&out["arguments"]).unwrap(),
        r#"{"space":"g","subject":"s","relation":"r","target":"t","fact":"본문 한 줄","source":"x"}"#);
}

#[test]
fn m1_schema_options_for_discovered_tools() {
    let (m, h) = (mock(), Home::new());
    let out = ok(&axk(&["echo_flags", "--flag", "--n", "1.5", "--tags", "1", "2", "--meta", r#"{"a":1}"#, "--target-id", "7"],
        &h, Some(&m.url("")), None));
    assert_eq!(out["arguments"], json!({"flag": true, "n": 1.5, "tags": [1, 2], "meta": {"a": 1}, "target_id": "7"}));
    assert_eq!(ok(&axk(&["echo_flags", "--no-flag"], &h, Some(&m.url("")), None))["arguments"], json!({"flag": false}));
    let out = ok(&axk(&["knowledge_remember_many", "--space", "g", "--items", r#"[{"a":1}]"#, r#"{"b":2}"#], &h, Some(&m.url("")), None));
    assert_eq!(out["arguments"]["items"], json!([{"a": 1}, {"b": 2}]));
    let err = failed(&axk(&["knowledge_remember_many", "--space", "g", "--items", "x"], &h, Some(&m.url("")), None), 2);
    assert!(err["error"].as_str().unwrap().contains("--items takes JSON"));
}

#[test]
fn m1_call_and_tools() {
    let (m, h) = (mock(), Home::new());
    let out = ok(&axk(&["call", "knowledge_read", "--json", r#"{"space":"g","id":5}"#], &h, Some(&m.url("")), None));
    assert_eq!(out["arguments"], json!({"space": "g", "id": "5"}), "ints become strings where the schema says string");
    let out = ok(&axk(&["call", "knowledge_read"], &h, Some(&m.url("")), Some(br#"{"space":"g","id":"y"}"#)));
    assert_eq!(out["arguments"]["id"], "y");
    let names = ok(&axk(&["tools", "--names"], &h, Some(&m.url("")), None));
    assert_eq!(names.as_array().unwrap().len(), tools().len(), "both tools/list pages");
    let full = ok(&axk(&["tools"], &h, Some(&m.url("")), None));
    assert_eq!(full[0]["name"], "knowledge_read");
    assert!(full[0]["inputSchema"].is_object());
}

#[test]
fn r2_storage_secret_rules_and_values() {
    let (m, h) = (mock(), Home::new());
    let url = m.url("auth");
    let err = failed(&axk(&["storage", "get", "global/secret/K"], &h, Some(&url), None), 2);
    assert_eq!(err["error"], "secret paths need --reveal-secret and --output FILE");
    let err = failed(&axk(&["storage", "get", "projects/x/secret/K", "--reveal-secret"], &h, Some(&url), None), 2);
    assert_eq!(err["error"], "a secret value is only written to a file: add --output FILE");
    // No token file: refused before connecting.
    let err = failed(&axk(&["storage", "exists", "global/n/t"], &h, Some(&url), None), 2);
    assert!(err["error"].as_str().unwrap().contains("cannot read storage token file"));
    assert!(m.requests.lock().unwrap().is_empty());

    let token = token_file(&h);
    let mut h = h;
    h.env.push(("KG_STORAGE_TOKEN_FILE".into(), token.display().to_string()));
    let out = ok(&axk(&["storage", "put", "projects/x/m/r", "--kind", "json", "--overwrite"], &h, Some(&url), Some(br#"{"fps": 60}"#)));
    assert_eq!(serde_json::to_string(&out["arguments"]).unwrap(), r#"{"path":"projects/x/m/r","value":{"fps":60},"kind":"json","overwrite":true}"#);
    std::fs::write(h.path("blob"), [0u8, 0xff]).unwrap();
    let blob = h.path("blob").display().to_string();
    let out = ok(&axk(&["storage", "put", "global/b/b", "--file", &blob, "--kind", "binary"], &h, Some(&url), None));
    assert_eq!(out["arguments"]["value"], "AP8=");
    let out = ok(&axk(&["storage", "put", "global/n/t"], &h, Some(&url), Some("한글".as_bytes())));
    assert_eq!(out["arguments"]["value"], "한글");
    let err = failed(&axk(&["storage", "put", "global/n/t", "--kind", "json"], &h, Some(&url), Some(b"{x")), 2);
    assert!(err["error"].as_str().unwrap().starts_with("value is not valid json"));
    assert_eq!(m.calls().last().unwrap().header("authorization"), Some(format!("Bearer {TOKEN}").as_str()));

    // A secret goes only into a new private file; stdout carries the metadata without the value.
    let output = h.path("secret.out");
    let out = ok(&axk(&["storage", "get", "global/secret/K", "--reveal-secret", "--output", &output.display().to_string()], &h, Some(&url), None));
    assert_eq!(std::fs::read_to_string(&output).unwrap(), "s3cr3t");
    assert!(out.get("value").is_none() && out["output"] == output.display().to_string(), "{out}");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(&output).unwrap().permissions().mode() & 0o777, 0o600);
    }
    let err = failed(&axk(&["storage", "get", "global/secret/K", "--reveal-secret", "--output", &output.display().to_string()], &h, Some(&url), None), 2);
    assert!(err["error"].as_str().unwrap().contains("exists"));
    let bin_out = h.path("bin.out");
    ok(&axk(&["storage", "get", "global/b/b", "--output", &bin_out.display().to_string()], &h, Some(&url), None));
    assert_eq!(std::fs::read(&bin_out).unwrap(), vec![0u8, 0xff], "binary values are written byte-exact");

    std::fs::write(&token, "short\n").unwrap();
    let err = failed(&axk(&["storage", "exists", "global/n/t"], &h, Some(&url), None), 2);
    assert!(err["error"].as_str().unwrap().contains("does not hold a token"));
}

#[test]
fn r2_wrong_token_is_401() {
    let (m, h) = (mock(), Home::new());
    let token = h.path("token");
    std::fs::write(&token, "b".repeat(64)).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&token, std::fs::Permissions::from_mode(0o644)).unwrap();
        let mut h2 = Home::new();
        let t2 = h2.path("token");
        std::fs::write(&t2, "b".repeat(64)).unwrap();
        std::fs::set_permissions(&t2, std::fs::Permissions::from_mode(0o644)).unwrap();
        h2.env.push(("KG_STORAGE_TOKEN_FILE".into(), t2.display().to_string()));
        let err = failed(&axk(&["storage", "exists", "global/n/t"], &h2, Some(&m.url("auth")), None), 2);
        assert!(err["error"].as_str().unwrap().contains("chmod 600"), "{err}");
        std::fs::set_permissions(&token, std::fs::Permissions::from_mode(0o600)).unwrap();
    }
    let mut h = h;
    h.env.push(("KG_STORAGE_TOKEN_FILE".into(), token.display().to_string()));
    let err = failed(&axk(&["storage", "exists", "global/n/t"], &h, Some(&m.url("auth")), None), 3);
    assert!(err["error"].as_str().unwrap().contains("storage token was refused"), "{err}");
}

fn project(h: &Home, mapping: Value) -> std::path::PathBuf {
    let project = h.path("work/game");
    std::fs::create_dir_all(project.join(".git")).unwrap();
    let project = dunce::canonicalize(project).unwrap();
    let rules = h.path(".local/share/axknowledge/projects.json");
    std::fs::create_dir_all(rules.parent().unwrap()).unwrap();
    let mut map = serde_json::Map::new();
    map.insert(project.display().to_string(), mapping);
    std::fs::write(rules, serde_json::to_string(&map).unwrap()).unwrap();
    project
}

#[test]
fn r3_scope_recall_and_remember() {
    let (m, h) = (mock(), Home::new());
    let dir = project(&h, json!(["project:x", "gamestudio", "missing"]));
    let sub = dir.join("src");
    std::fs::create_dir_all(&sub).unwrap();
    let run = |args: &[&str], stdin: Option<&[u8]>| run_in(&exe(), args, &h, &sub, Some(&m.url("")), stdin);
    assert_eq!(ok(&run(&["scope"], None)), json!({"primary": "project:x", "spaces": ["project:x", "gamestudio", "missing"]}));
    let out = ok(&run(&["recall", "타일", "--limit", "3"], None));
    assert_eq!(out["searched"], json!(["project:x", "gamestudio"]));
    assert_eq!(serde_json::to_string(&out["arguments"]).unwrap(),
        r#"{"query":"타일","spaces":["project:x","gamestudio"],"limit":3,"mode":"auto","revisions":"current","offset":0,"budget":4096}"#);
    let fields = ["--subject", "s", "--relation", "Decision", "--target", "t", "--fact", "f", "--source", "x"];
    let out = ok(&run(&[&["remember"][..], &fields].concat(), None));
    assert_eq!(out["arguments"]["space"], "project:x");
    let err = failed(&run(&[&["remember", "-s", "gamestudio"][..], &fields].concat(), None), 2);
    assert!(err["error"].as_str().unwrap().contains("writes to the primary space project:x only"));
    let leak = ["--subject", "s", "--relation", "r", "--target", "t", "--fact", "api_key: abc", "--source", "x"];
    let err = failed(&run(&[&["remember"][..], &leak].concat(), None), 2);
    assert_eq!(err["error"], "Possible credential; omit sensitive material");
    let calls = m.calls().len();
    // Outside the project: no scope, never a substitute space.
    let err = failed(&axk(&["scope"], &h, Some(&m.url("")), None), 2);
    assert_eq!(err["error"], "No registered knowledge scope");
    assert_eq!(m.calls().len(), calls);
}

#[test]
fn r3_init_registers_and_creates_the_space() {
    let (m, h) = (mock(), Home::new());
    let dir = h.path("work/new-game");
    std::fs::create_dir_all(dir.join(".git")).unwrap();
    let run = |args: &[&str]| run_in(&exe(), args, &h, &dir, Some(&m.url("")), None);
    let out = ok(&run(&["init", "--profile", "gamestudio"]));
    assert_eq!(out, json!({"status": "registered", "synced": ["project:new-game"]}));
    let created: Vec<Value> = m.calls().iter().map(|c| c.body["params"].clone()).collect();
    assert_eq!(created.last().unwrap(), &json!({"name": "space_create", "arguments": {"space": "project:new-game"}}));
    let meta: Value = serde_json::from_slice(&std::fs::read(dir.join(".omp/knowledge.json")).unwrap()).unwrap();
    assert_eq!(meta, json!({"version": 1, "projectId": "new-game", "profile": "gamestudio", "space": "project:new-game",
        "searchSpaces": ["project:new-game", "gamestudio", "development", "common"], "writeSpace": "project:new-game"}));
    assert_eq!(ok(&run(&["scope"]))["primary"], "project:new-game");
    let rules = ok(&run(&["projects"]));
    assert_eq!(rules.as_object().unwrap().len(), 1);
    assert_eq!(ok(&run(&["detach"]))["status"], "detached");
    assert_eq!(ok(&run(&["projects"])), json!({}));
    let err = failed(&run(&["init", "--id", "Bad"]), 2);
    assert_eq!(err["error"], "Use --id with a lowercase project slug (1..64 characters)");
}

#[test]
fn r5_doctor_reports_rust_client_and_storage() {
    let (m, h) = (mock(), Home::new());
    let out = ok(&axk(&["doctor"], &h, Some(&m.url("")), None));
    assert_eq!(out["status"], "unmapped");
    assert_eq!(out["client"], env!("CARGO_PKG_VERSION"));
    assert_eq!(out["implementation"], "rust");
    assert_eq!(out["update"], Value::Null);
    assert_eq!(out["cli_current"], true);
    assert_eq!(out["skill_current"], Value::Null, "no skill installed yet");
    assert_eq!(out["storage"], json!({"token_file": h.path(".config/ax/storage-token").display().to_string(), "configured": false, "mcp_header": "none",
        "server": {"admin": true, "general": true}}));
    assert!(out["advice"][0].as_str().unwrap().starts_with("No project mapping here"));
}

#[test]
fn r1_version() {
    let h = Home::new();
    let run = axk(&["--version"], &h, None, None);
    assert_eq!((run.code, run.stdout.trim()), (0, format!("axk {}", env!("CARGO_PKG_VERSION")).as_str()));
}
