//! Command line: the same commands, options and argument rules as Python axk.

use crate::mcp::schema_type;
use crate::{CliError, Result, DEFAULT_URL, EXIT_USAGE, VERSION};
use clap::{Arg, ArgAction, ArgMatches, Command};
use serde_json::{json, Map, Value};
use std::io::Read;

pub const FIELDS: [(&str, usize); 5] = [("subject", 512), ("relation", 100), ("target", 512), ("fact", 12000), ("source", 2000)];

/// Explicit subcommands: name -> (tool, help).
pub const EXPLICIT: [(&str, &str, &str); 13] = [
    ("write", "knowledge_write", "create a record"),
    ("read", "knowledge_read", "read a record"),
    ("update", "knowledge_update", "update a record (optimistic revision)"),
    ("delete", "knowledge_delete", "delete a record"),
    ("search", "knowledge_search", "search records across spaces"),
    ("link", "knowledge_link", "link two records"),
    ("unlink", "knowledge_unlink", "remove a link"),
    ("neighbors", "knowledge_neighbors", "linked records"),
    ("history", "knowledge_history", "record version history"),
    ("metrics", "knowledge_metrics", "server capacity and search counters (admin)"),
    ("restore", "knowledge_restore", "restore a history version"),
    ("space-create", "space_create", "create a space"),
    ("space-list", "space_list", "list spaces"),
];

const OTHER: [&str; 16] = [
    "audit", "scope", "recall", "remember", "init", "attach", "detach", "projects", "doctor", "sync", "call", "storage", "tools",
    "install", "uninstall", "self-update",
];

pub fn known(name: &str) -> bool {
    EXPLICIT.iter().any(|(n, _, _)| *n == name) || OTHER.contains(&name)
}

// ---------------------------------------------------------------------------------------------
// Value rules

/// A nonempty string within `limit` characters; "-" reads it from stdin (one trailing newline dropped).
pub fn nonempty(limit: Option<usize>) -> impl Fn(&str) -> std::result::Result<String, String> + Clone + Send + Sync + 'static {
    move |value: &str| {
        let mut value = value.to_string();
        if value == "-" {
            let mut s = String::new();
            std::io::stdin().read_to_string(&mut s).map_err(|e| e.to_string())?;
            value = s.strip_suffix("\r\n").or_else(|| s.strip_suffix('\n')).unwrap_or(&s).to_string();
        }
        if value.trim().is_empty() {
            return Err("must be a nonempty string".into());
        }
        if let Some(limit) = limit {
            let n = value.chars().count();
            if n > limit {
                return Err(format!("exceeds {limit} characters ({n})"));
            }
        }
        Ok(value)
    }
}

pub fn space_name(value: &str) -> std::result::Result<String, String> {
    let value = nonempty(None)(value)?;
    if value != value.to_lowercase() {
        return Err(format!("space must be lower-case: '{value}'"));
    }
    Ok(value)
}

pub fn space_list(values: &[String]) -> std::result::Result<Vec<String>, String> {
    let mut out = Vec::new();
    for raw in values {
        for part in raw.split(',').map(str::trim).filter(|p| !p.is_empty()) {
            out.push(space_name(part)?);
        }
    }
    if out.is_empty() {
        return Err("at least one space is required".into());
    }
    Ok(out)
}

fn int_min(min: i64) -> impl Fn(&str) -> std::result::Result<i64, String> + Clone + Send + Sync + 'static {
    move |v: &str| {
        let n: i64 = v.trim().parse().map_err(|_| format!("not an integer: '{v}'"))?;
        if n < min {
            return Err(format!("must be >= {min}"));
        }
        Ok(n)
    }
}

// ---------------------------------------------------------------------------------------------
// Builders

fn space(required: bool) -> Arg {
    Arg::new("space").long("space").short('s').required(required).value_parser(space_name).help("knowledge space, e.g. gamestudio")
}

fn id() -> Arg {
    Arg::new("id").long("id").required(true).value_parser(nonempty(None)).help("record id")
}

fn revision() -> Arg {
    Arg::new("revision").long("revision").required(true).value_parser(int_min(0)).help("expected current revision")
}

fn fields(cmd: Command, required: bool) -> Command {
    FIELDS.iter().fold(cmd, |cmd, (name, limit)| {
        let extra = if *name == "fact" { " ('-' reads stdin)" } else { "" };
        cmd.arg(Arg::new(*name).long(*name).required(required).value_parser(nonempty(Some(*limit))).help(format!("max {limit} chars{extra}")))
    })
}

fn search_options(cmd: Command, budget: &'static str) -> Command {
    cmd.arg(Arg::new("query").required(true).value_parser(nonempty(None)).help("search query"))
        .arg(Arg::new("limit").long("limit").short('n').value_parser(int_min(1)).default_value("8"))
        .arg(Arg::new("mode").long("mode").value_parser(["auto", "hybrid", "local"]).default_value("auto")
            .help("auto: vector search plus a Jev judge; hybrid: vector search only; local never sends queries externally"))
        .arg(Arg::new("revisions").long("revisions").value_parser(["current", "all"]).default_value("current")
            .help("all also searches past versions of live records (local only)"))
        .arg(Arg::new("relation").long("relation").value_parser(nonempty(Some(100))).help("restrict to relation"))
        .arg(Arg::new("offset").long("offset").value_parser(int_min(0)).default_value("0"))
        .arg(Arg::new("budget").long("budget").value_parser(int_min(1)).default_value(budget).help("UTF-8 page budget, 4096..32000 bytes"))
}

fn explicit(name: &str, cmd: Command) -> Command {
    match name {
        "write" => fields(cmd.arg(space(true)), true),
        "read" => cmd.args([space(true), id()])
            .arg(Arg::new("offset").long("offset").value_parser(int_min(0)).default_value("0"))
            .arg(Arg::new("length").long("length").value_parser(int_min(1)).default_value("3000"))
            .arg(Arg::new("version").long("version").value_parser(int_min(1))),
        "update" => fields(cmd.args([space(true), id(), revision()]), false),
        "delete" => cmd.args([space(true), id(), revision()]),
        "restore" => cmd.args([space(true), id(), revision()])
            .arg(Arg::new("version").long("version").required(true).value_parser(int_min(0)).help("history version to restore")),
        "link" | "unlink" => cmd.args([space(true), id()])
            .arg(Arg::new("relation").long("relation").required(true).value_parser(nonempty(Some(100))))
            .arg(Arg::new("target_id").long("target-id").required(true).value_parser(nonempty(None)).help("target record id")),
        "neighbors" | "history" => cmd.args([space(true), id()]),
        "search" => search_options(cmd, "12000").arg(Arg::new("spaces").long("spaces").required(true).num_args(1..).action(ArgAction::Append)
            .value_name("SPACE").help("spaces to search (space or comma separated)")),
        "space-create" => cmd.arg(Arg::new("space").required(true).value_parser(space_name).help("space name, e.g. project:foo")),
        _ => cmd,
    }
}

fn storage() -> Command {
    let path = || Arg::new("path").required(true);
    let overwrite = || Arg::new("overwrite").long("overwrite").action(ArgAction::SetTrue);
    let mut cmd = Command::new("storage")
        .about("small files, values and settings by path (needs a storage token)")
        .subcommand_required(true)
        .subcommand(Command::new("put").about("store a value read from --file or stdin").arg(path())
            .arg(Arg::new("file").long("file").help("read the value from this file (default: stdin)"))
            .arg(Arg::new("kind").long("kind").value_parser(["text", "json", "binary"]).default_value("text"))
            .arg(overwrite()))
        .subcommand(Command::new("get").about("read a value (secret/ needs --reveal-secret and --output)").arg(path())
            .arg(Arg::new("reveal_secret").long("reveal-secret").action(ArgAction::SetTrue))
            .arg(Arg::new("output").long("output").help("write the value into this new file (mode 600)")))
        .subcommand(Command::new("list").about("list paths without values")
            .arg(Arg::new("prefix").long("prefix").default_value(""))
            .arg(Arg::new("after").long("after").default_value(""))
            .arg(Arg::new("limit").long("limit").value_parser(int_min(1)).default_value("100")));
    for name in ["info", "exists", "delete"] {
        cmd = cmd.subcommand(Command::new(name).about(format!("storage_{name}")).arg(path()));
    }
    for name in ["copy", "move"] {
        cmd = cmd.subcommand(Command::new(name).about(format!("storage_{name} within the same secrecy class"))
            .arg(Arg::new("source").required(true)).arg(Arg::new("destination").required(true)).arg(overwrite()));
    }
    cmd
}

fn installer() -> [Command; 3] {
    let yes = || Arg::new("yes").long("yes").action(ArgAction::SetTrue).help("apply the shown plan without asking");
    [
        Command::new("install").about("install this axk, the skill, the OMP policy extension and the 'ax' MCP entry")
            .arg(Arg::new("mode").long("mode").value_parser(["full", "mcp"]).default_value("full"))
            .arg(Arg::new("server").long("server").default_value("http://192.168.219.105:8742").help("axknowledge server"))
            .arg(Arg::new("mcp_url").long("mcp-url").help("MCP URL for the 'ax' entry (default SERVER/mcp)"))
            .arg(Arg::new("omp_config").long("omp-config").help("OMP MCP settings file (default ~/.omp/agent/mcp.json)"))
            .arg(Arg::new("storage_token_file").long("storage-token-file").help("token file from the administrator (copied, never printed)"))
            .arg(yes()),
        Command::new("uninstall").about("remove what axk install created")
            .arg(Arg::new("remove_token").long("remove-token").action(ArgAction::SetTrue))
            .arg(yes()),
        Command::new("self-update").about("replace this axk with a GitHub release after checking its SHA-256")
            .arg(Arg::new("tag").long("tag").help("release tag (default: the server's current release)"))
            .arg(Arg::new("force").long("force").action(ArgAction::SetTrue).help("reinstall even if already at that version")),
    ]
}

pub fn build() -> Command {
    let mut cmd = Command::new("axk")
        .version(VERSION)
        .about("Knowledge-service MCP client. Any other server tool can be run as 'axk TOOL_NAME --param value' (options derived from its input schema).")
        .after_help(format!(
            "Environment: KG_URL (default {DEFAULT_URL}), KG_TIMEOUT seconds (default 60), KG_STORAGE_TOKEN_FILE \
             (default ~/.config/ax/storage-token, mode 600; only 'axk storage' and 'axk doctor' send it). \
             Knowledge commands need no credentials on the LAN."
        ))
        .subcommand_required(true)
        .disable_help_subcommand(true);
    for (name, tool, help) in EXPLICIT {
        cmd = cmd.subcommand(explicit(name, Command::new(name).about(format!("{help} [{tool}]"))));
    }
    cmd = cmd
        .subcommand(Command::new("audit").about("recent changes with client IP and self-reported labels").arg(space(true))
            .arg(Arg::new("limit").long("limit").value_parser(int_min(1)).default_value("50"))
            .arg(Arg::new("offset").long("offset").value_parser(int_min(0)).default_value("0")))
        .subcommand(Command::new("scope").about("show registered primary and related spaces without connecting"))
        .subcommand(search_options(Command::new("recall").about("search accessible mapped spaces"), "4096"))
        .subcommand(fields(Command::new("remember").about("register verified evidence in the primary mapped space")
            .arg(Arg::new("space").long("space").short('s').value_parser(space_name).help("must be the primary space if given")), true)
            .arg(Arg::new("replaces").long("replaces").value_parser(nonempty(None)))
            .arg(Arg::new("revision").long("revision").value_parser(int_min(1))))
        .subcommand(Command::new("init").about("register current directory and provision its knowledge space")
            .arg(Arg::new("profile").long("profile").value_parser(["gamestudio", "development", "personal", "infrastructure", "isolated"]).default_value("development"))
            .arg(Arg::new("id").long("id").help("stable lowercase project slug (default: directory name)")))
        .subcommand(Command::new("attach").about("connect existing .omp/knowledge.json without creating a space"))
        .subcommand(Command::new("detach").about("remove local mapping only"))
        .subcommand(Command::new("projects").about("list local routes and pending registrations"))
        .subcommand(Command::new("doctor").about("check current mapping, versions, storage and server access"))
        .subcommand(Command::new("sync").about("retry pending registrations")
            .arg(Arg::new("current").long("current").action(ArgAction::SetTrue).help("only retry current project")))
        .subcommand(Command::new("call").about("call any tool with JSON arguments from stdin (or --json)")
            .arg(Arg::new("tool").required(true).help("tool name, e.g. knowledge_read"))
            .arg(Arg::new("json").long("json").help("JSON object of arguments instead of stdin")))
        .subcommand(storage())
        .subcommand(Command::new("tools").about("list server tools with input schemas")
            .arg(Arg::new("names").long("names").action(ArgAction::SetTrue).help("only print tool names")))
        .subcommands(installer());
    cmd
}

// ---------------------------------------------------------------------------------------------
// Arguments

/// Python `_pick`: the named options that have a value, ints as numbers.
pub fn pick(m: &ArgMatches, names: &[&str]) -> Map<String, Value> {
    let mut out = Map::new();
    for name in names {
        if let Ok(Some(n)) = m.try_get_one::<i64>(name) {
            out.insert((*name).into(), json!(n));
        } else if let Ok(Some(s)) = m.try_get_one::<String>(name) {
            out.insert((*name).into(), json!(s));
        }
    }
    out
}

pub fn record_fields() -> Vec<&'static str> {
    FIELDS.iter().map(|(n, _)| *n).collect()
}

pub fn search_args(m: &ArgMatches, spaces: Vec<String>) -> Map<String, Value> {
    let mut args = Map::new();
    args.insert("query".into(), json!(m.get_one::<String>("query")));
    args.insert("spaces".into(), json!(spaces));
    for name in ["limit", "mode", "revisions", "offset", "budget"] {
        args.extend(pick(m, &[name]));
    }
    args.extend(pick(m, &["relation"]));
    args
}

/// Tool and arguments for an explicit subcommand.
pub fn explicit_call(name: &str, m: &ArgMatches) -> Result<(&'static str, Map<String, Value>)> {
    let tool = EXPLICIT.iter().find(|(n, _, _)| *n == name).map(|(_, t, _)| *t).unwrap();
    let fields = record_fields();
    let args = match name {
        "write" => pick(m, &[&["space"][..], &fields].concat()),
        "read" => pick(m, &["space", "id", "offset", "length", "version"]),
        "update" => {
            let args = pick(m, &[&["space", "id", "revision"][..], &fields].concat());
            if !fields.iter().any(|f| args.contains_key(*f)) {
                return Err(CliError::new(format!("update requires at least one of --{}", fields.join(", --")), EXIT_USAGE));
            }
            args
        }
        "delete" => pick(m, &["space", "id", "revision"]),
        "search" => {
            let raw: Vec<String> = m.get_many::<String>("spaces").into_iter().flatten().cloned().collect();
            let spaces = space_list(&raw).map_err(|e| CliError::new(format!("--spaces: {e}"), EXIT_USAGE))?;
            search_args(m, spaces)
        }
        "link" | "unlink" => pick(m, &["space", "id", "relation", "target_id"]),
        "neighbors" | "history" => pick(m, &["space", "id"]),
        "restore" => pick(m, &["space", "id", "revision", "version"]),
        "space-create" => pick(m, &["space"]),
        _ => Map::new(),
    };
    Ok((tool, args))
}

// ---------------------------------------------------------------------------------------------
// Tools without an explicit subcommand: options from the input schema

pub fn discovered_args(tool: &Value, rest: &[String]) -> Result<Map<String, Value>> {
    let name = tool["name"].as_str().unwrap_or("tool").to_string();
    let schema = &tool["inputSchema"];
    let empty = Map::new();
    let props = schema.get("properties").and_then(Value::as_object).unwrap_or(&empty);
    let required: Vec<&str> = schema.get("required").and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_str).collect();
    let about = tool.get("description").and_then(Value::as_str).unwrap_or(&name).to_string();
    let mut cmd = Command::new(format!("axk {name}")).about(about).no_binary_name(true);
    for (key, prop) in props {
        let help = prop.get("description").or_else(|| prop.get("title")).and_then(Value::as_str).unwrap_or("").to_string();
        let t = schema_type(prop);
        let mut arg = Arg::new(key.clone()).long(key.clone()).help(help);
        if key.contains('_') {
            arg = arg.alias(key.replace('_', "-"));
        }
        if t.as_deref() == Some("boolean") {
            cmd = cmd.arg(arg.action(ArgAction::SetTrue))
                .arg(Arg::new(format!("no-{key}")).long(format!("no-{key}")).action(ArgAction::SetTrue).conflicts_with(key.clone()));
            continue;
        }
        arg = match t.as_deref() {
            Some("integer") => arg.value_parser(clap::value_parser!(i64)),
            Some("number") => arg.value_parser(clap::value_parser!(f64)),
            Some("object") => arg.value_parser(|v: &str| serde_json::from_str::<Value>(v).map(|_| v.to_string()).map_err(|e| format!("invalid JSON: {e}"))),
            Some("array") => {
                let arg = arg.num_args(1..).action(ArgAction::Set);
                match schema_type(prop.get("items").unwrap_or(&json!({}))).as_deref() {
                    Some("integer") => arg.value_parser(clap::value_parser!(i64)),
                    Some("number") => arg.value_parser(clap::value_parser!(f64)),
                    _ => arg,
                }
            }
            _ => arg,
        };
        cmd = cmd.arg(arg.required(required.contains(&key.as_str())));
    }
    let m = cmd.try_get_matches_from(rest).unwrap_or_else(|e| e.exit());
    let mut out = Map::new();
    for (key, prop) in props {
        let t = schema_type(prop);
        let given = |id: &str| m.value_source(id) == Some(clap::parser::ValueSource::CommandLine);
        let value = match t.as_deref() {
            Some("boolean") if given(key) => Some(json!(true)),
            Some("boolean") if given(&format!("no-{key}")) => Some(json!(false)),
            Some("boolean") => None,
            _ if !given(key) => None,
            Some("integer") => m.get_one::<i64>(key).map(|v| json!(v)),
            Some("number") => m.get_one::<f64>(key).map(|v| json!(v)),
            Some("object") => m.get_one::<String>(key).map(|v| serde_json::from_str(v).unwrap()),
            Some("array") => {
                let ints = m.try_get_many::<i64>(key).ok().flatten().map(|v| v.map(|x| json!(x)).collect::<Vec<_>>());
                let floats = || m.try_get_many::<f64>(key).ok().flatten().map(|v| v.map(|x| json!(x)).collect::<Vec<_>>());
                let strings = || m.try_get_many::<String>(key).ok().flatten().map(|v| v.map(|x| json!(x)).collect::<Vec<_>>());
                ints.or_else(floats).or_else(strings).map(Value::Array)
            }
            _ => m.get_one::<String>(key).map(|v| json!(v)),
        };
        if let Some(v) = value {
            out.insert(key.clone(), v);
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spaces_and_limits() {
        assert_eq!(space_list(&["a, b".into(), "c".into()]).unwrap(), ["a", "b", "c"]);
        assert!(space_list(&[",".into()]).is_err());
        assert!(space_name("Game").unwrap_err().contains("lower-case"));
        assert!(nonempty(Some(3))("abcd").unwrap_err().contains("exceeds 3"));
        assert_eq!(nonempty(Some(3))("한글임").unwrap(), "한글임", "limits count characters, not bytes");
        assert!(int_min(1)("0").is_err());
        build().debug_assert();
    }
}
