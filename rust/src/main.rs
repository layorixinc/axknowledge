//! axk: single-file client for the axknowledge MCP server (WO-29). Same commands, JSON output and
//! exit codes as the Python axk: 0 success, 1 tool/server error, 2 usage error, 3 configuration or
//! connection error.

mod cli;
mod doctor;
mod install;
mod mcp;
mod scope;
mod storage;
mod util;

use serde_json::{json, Map, Value};
use std::io::{IsTerminal, Read};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
pub const DEFAULT_URL: &str = "http://192.168.219.105:8742/mcp";
pub const EXIT_TOOL: i32 = 1;
pub const EXIT_USAGE: i32 = 2;
pub const EXIT_CONNECT: i32 = 3;

#[derive(Debug)]
pub struct CliError {
    pub message: String,
    pub code: i32,
    pub extra: Map<String, Value>,
}

impl CliError {
    pub fn new(message: impl Into<String>, code: i32) -> CliError {
        CliError { message: message.into(), code, extra: Map::new() }
    }

    pub fn with(mut self, key: &str, value: Value) -> CliError {
        self.extra.insert(key.into(), value);
        self
    }
}

pub type Result<T, E = CliError> = std::result::Result<T, E>;

fn emit(value: &Value) {
    println!("{}", serde_json::to_string_pretty(value).unwrap());
}

fn fail(e: CliError) -> i32 {
    let mut out = Map::new();
    out.insert("error".into(), json!(e.message));
    out.extend(e.extra.into_iter().filter(|(_, v)| !v.is_null()));
    eprintln!("{}", serde_json::to_string_pretty(&Value::Object(out)).unwrap());
    e.code
}

fn stdin_bytes() -> Option<Vec<u8>> {
    let stdin = std::io::stdin();
    if stdin.is_terminal() {
        return None;
    }
    let mut data = Vec::new();
    stdin.lock().read_to_end(&mut data).ok()?;
    Some(data)
}

fn call(url: &str, tool: &str, args: Map<String, Value>) -> Result<Value> {
    mcp::Session::connect(url, None)?.call(tool, args)
}

fn run(argv: Vec<String>) -> Result<()> {
    let url = std::env::var("KG_URL").ok().filter(|v| !v.is_empty()).unwrap_or_else(|| DEFAULT_URL.into());
    if let Some(first) = argv.first().filter(|a| !a.starts_with('-') && !cli::known(a)) {
        let mut session = mcp::Session::connect(&url, None)?;
        let tools = session.tools()?;
        let Some(tool) = tools.iter().find(|t| t["name"] == first.as_str()) else {
            let commands: Vec<&str> = cli::EXPLICIT.iter().map(|(n, _, _)| *n).chain(["call", "tools"]).collect();
            let mut commands = commands;
            commands.sort();
            return Err(CliError::new(format!("unknown command or tool: {first}"), EXIT_USAGE)
                .with("commands", json!(commands))
                .with("tools", mcp::names(&tools)));
        };
        let args = cli::discovered_args(tool, &argv[1..])?;
        emit(&session.call(first, args)?);
        return Ok(());
    }
    let m = cli::build().try_get_matches_from(std::iter::once("axk".to_string()).chain(argv)).unwrap_or_else(|e| e.exit());
    let (name, sub) = m.subcommand().unwrap();
    match name {
        "audit" => emit(&call(&url, "knowledge_audit", cli::pick(sub, &["space", "limit", "offset"]))?),
        "init" | "attach" | "detach" | "projects" | "sync" => {
            let get = |k: &str| sub.try_get_one::<String>(k).ok().flatten().map(String::as_str);
            let current = sub.try_get_one::<bool>("current").ok().flatten().copied().unwrap_or(false);
            emit(&scope::enroll(name, get("profile"), get("id"), current, &url)?);
        }
        "doctor" => emit(&doctor::doctor(&url)?),
        "scope" | "recall" | "remember" => {
            let spaces = scope::scope()?;
            let fields = cli::record_fields();
            if name == "remember" {
                let picked = cli::pick(sub, &fields);
                scope::safe_record(picked.values().filter_map(Value::as_str))?;
                if let (Some(spaces), Some(s)) = (&spaces, sub.get_one::<String>("space")) {
                    if *s != spaces[0] {
                        return Err(CliError::new(
                            format!("axk remember writes to the primary space {} only (got -s {s}); use knowledge_remember for an explicit other space", spaces[0]),
                            EXIT_USAGE,
                        ));
                    }
                }
            } else if name == "recall" {
                scope::safe_record(sub.get_one::<String>("query").map(String::as_str))?;
            }
            let spaces = spaces.ok_or_else(|| CliError::new("No registered knowledge scope", EXIT_USAGE))?;
            if name == "scope" {
                emit(&json!({"primary": spaces[0], "spaces": spaces}));
                return Ok(());
            }
            let mut session = mcp::Session::connect(&url, None)?;
            if name == "remember" {
                let mut args = Map::new();
                args.insert("space".into(), json!(spaces[0]));
                args.extend(cli::pick(sub, &[&fields[..], &["replaces", "revision"]].concat()));
                emit(&session.call("knowledge_remember", args)?);
            } else {
                let available = session.call("space_list", Map::new())?["result"].as_array().cloned().unwrap_or_default();
                let selected: Vec<String> = spaces.into_iter().filter(|s| available.contains(&json!(s))).collect();
                if selected.is_empty() {
                    return Err(CliError::new("No accessible mapped spaces", EXIT_TOOL));
                }
                let mut out = session.call("knowledge_search", cli::search_args(sub, selected.clone()))?;
                if let Some(o) = out.as_object_mut() {
                    o.insert("searched".into(), json!(selected));
                }
                emit(&out);
            }
        }
        "storage" => {
            let (op, opm) = sub.subcommand().unwrap();
            let stdin = if op == "put" && opm.get_one::<String>("file").is_none() { stdin_bytes() } else { None };
            let (tool, args, output) = storage::storage_call(op, opm, stdin)?;
            let token = storage::load_token(&storage::token_file())?;
            let result = mcp::Session::connect(&url, Some(&token))?.call(&tool, args)?;
            emit(&match output {
                Some(path) => storage::write_output(&path, result)?,
                None => result,
            });
        }
        "tools" => {
            let tools = mcp::Session::connect(&url, None)?.tools()?;
            emit(&if sub.get_flag("names") { json!(tools.iter().map(|t| t["name"].clone()).collect::<Vec<_>>()) } else { json!(tools) });
        }
        "call" => {
            let text = match sub.get_one::<String>("json") {
                Some(j) => j.clone(),
                None => stdin_bytes().map(|d| String::from_utf8_lossy(&d).into_owned()).unwrap_or_default(),
            };
            let args = if text.trim().is_empty() {
                Map::new()
            } else {
                match serde_json::from_str::<Value>(&text) {
                    Ok(Value::Object(o)) => o,
                    Ok(_) => return Err(CliError::new("JSON arguments must be an object", EXIT_USAGE)),
                    Err(e) => return Err(CliError::new(format!("invalid JSON arguments: {e}"), EXIT_USAGE)),
                }
            };
            emit(&call(&url, sub.get_one::<String>("tool").unwrap(), args)?);
        }
        "install" => install::install(sub)?,
        "uninstall" => install::uninstall(sub)?,
        "self-update" => install::update(sub, &url)?,
        _ => {
            let (tool, args) = cli::explicit_call(name, sub)?;
            emit(&call(&url, tool, args)?);
        }
    }
    Ok(())
}

fn main() {
    let argv: Vec<String> = std::env::args_os().skip(1).map(|a| a.to_string_lossy().into_owned()).collect();
    let code = match run(argv) {
        Ok(()) => 0,
        Err(e) => fail(e),
    };
    std::process::exit(code);
}
