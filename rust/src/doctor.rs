//! `axk doctor`: mapping, server, release, skill and storage report (Python enrollment.doctor).

use crate::mcp::Session;
use crate::scope::{canonical, read_descriptor, read_rules, resolve, rules_path};
use crate::storage::{load_token, token_file};
use crate::util::{file_digest, home};
use crate::{CliError, Result, EXIT_USAGE, VERSION};
use serde_json::{json, Map, Value};
use std::path::Path;

fn key(v: &str) -> Vec<u64> {
    v.split('.').map(|x| x.parse().unwrap_or(0)).collect()
}

/// `required` when older than the oldest supported release, `available` when older than the current one.
pub fn update_state(version: &str, release: &Value) -> Option<&'static str> {
    let (min, current) = (release["min_version"].as_str()?, release["version"].as_str()?);
    if key(version) < key(min) {
        Some("required")
    } else if key(version) < key(current) {
        Some("available")
    } else {
        None
    }
}

/// Compare this client and the installed skill with the server build (WO-17, WO-24).
pub fn versions(info: Option<&Value>, skill: &Path) -> Map<String, Value> {
    let mut out = Map::new();
    let Some(info) = info else {
        out.insert("server".into(), Value::Null);
        out.insert("advice".into(), json!(["Server has no server_info tool: it predates WO-17; update the server."]));
        return out;
    };
    let release = info.get("release").filter(|r| r.is_object());
    let update = release.and_then(|r| update_state(VERSION, r));
    // A compiled client cannot match the server's axk.py digest: it is current when it is the release.
    let cli_current = release.map(|r| r["version"] == VERSION).unwrap_or(true);
    let skill_current = match (skill.exists(), info.get("skill").and_then(Value::as_str)) {
        (true, Some(digest)) => json!(file_digest(skill).as_deref() == Some(digest)),
        _ => Value::Null,
    };
    let mut advice = Vec::new();
    if skill_current == json!(false) {
        advice.push("The installed knowledge skill differs from the server copy: update the skill (axk self-update).".to_string());
    }
    advice.push(format!(
        "MCP sessions should list {} tools (schema {}); reconnect the ax MCP server if yours differ.",
        info["tools"]["count"], info["tools"]["schema"].as_str().unwrap_or("")
    ));
    if let (Some(state), Some(r)) = (update, release) {
        advice.push(format!("axk {VERSION} is older than the release {} ({state}): run axk self-update", r["version"].as_str().unwrap_or("")));
    } else if !cli_current {
        advice.push(format!("axk {VERSION} differs from the server release {}", release.unwrap()["version"].as_str().unwrap_or("")));
    }
    out.insert("server".into(), info.clone());
    out.insert("client".into(), json!(VERSION));
    out.insert("implementation".into(), json!("rust"));
    out.insert("update".into(), json!(update));
    out.insert("cli_current".into(), json!(cli_current));
    out.insert("skill_current".into(), skill_current);
    out.insert("advice".into(), json!(advice));
    out
}

/// WO-30: how the OMP 'ax' entry passes the storage token, named without showing any value.
pub fn header_kind(entry: Option<&Value>, token: &Path) -> &'static str {
    let Some(auth) = entry.and_then(|e| e["headers"]["Authorization"].as_str()) else {
        return "none";
    };
    if auth == "AX_STORAGE_AUTHORIZATION" {
        return "environment";
    }
    match crate::install::token_header(&token.display().to_string(), cfg!(windows)) {
        Ok(h) if h == auth => "command",
        _ => "other",
    }
}

fn omp_entry() -> Option<Value> {
    let data = std::fs::read(crate::util::home().join(".omp/agent/mcp.json")).ok()?;
    let config: Value = serde_json::from_slice(&data).ok()?;
    config["mcpServers"].get("ax").cloned()
}

/// WO-25: whether this PC has a usable storage token, checked with a value-free request.
pub fn storage_check(url: &str) -> Value {
    let path = token_file();
    let file = path.display().to_string();
    let header = header_kind(omp_entry().as_ref(), &path);
    if !path.exists() {
        return json!({"token_file": file, "configured": false, "mcp_header": header});
    }
    let check = || -> Result<()> {
        let token = load_token(&path)?;
        let mut args = Map::new();
        args.insert("path".into(), json!("global/axk-doctor/probe"));
        Session::connect(url, Some(&token))?.call("storage_exists", args)?;
        Ok(())
    };
    let access = match check() {
        Ok(()) => json!("ok"),
        Err(e) => e.extra.get("code").cloned().unwrap_or(json!(e.message)),
    };
    json!({"token_file": file, "configured": true, "access": access, "mcp_header": header})
}

pub fn doctor(url: &str) -> Result<Value> {
    let root = canonical(&std::env::current_dir().map_err(|e| CliError::new(e.to_string(), EXIT_USAGE))?)?;
    let rules = read_rules(&rules_path())?;
    let spaces = resolve(&root, &rules)?;
    if let Some(spaces) = &spaces {
        let owner = root.ancestors().find(|p| rules.contains_key(&p.display().to_string())).unwrap();
        if owner.join(".omp/knowledge.json").exists() && read_descriptor(owner)?["searchSpaces"] != json!(spaces) {
            return Err(CliError::new("Local mapping differs from project metadata", EXIT_USAGE));
        }
    }
    let mut session = Session::connect(url, None)?;
    let tools = session.tools()?;
    let available = session.call("space_list", Map::new())?["result"].clone();
    let info = if tools.iter().any(|t| t["name"] == "server_info") { Some(session.call("server_info", Map::new())?) } else { None };
    let mut report = versions(info.as_ref(), &home().join(".omp/agent/skills/axknowledge/SKILL.md"));
    let mut storage = storage_check(url).as_object().unwrap().clone();
    if storage["mcp_header"] == "environment" {
        if let Some(Value::Array(advice)) = report.get_mut("advice") {
            advice.push(json!("The MCP setting still reads the storage token from AX_STORAGE_AUTHORIZATION: run axk self-update (or axk install) to read the token file instead."));
        }
    }
    storage.insert("server".into(), info.as_ref().and_then(|i| i.get("storage")).cloned().unwrap_or(Value::Null));
    report.insert("storage".into(), Value::Object(storage));
    let mut out = Map::new();
    let Some(spaces) = spaces else {
        if let Some(Value::Array(a)) = report.get_mut("advice") {
            a.insert(0, json!("No project mapping here: run axk init or axk attach in a project folder."));
        }
        out.insert("status".into(), json!("unmapped"));
        out.insert("primary".into(), Value::Null);
        out.extend(report);
        return Ok(Value::Object(out));
    };
    let available: Vec<Value> = available.as_array().cloned().unwrap_or_default();
    if !available.contains(&json!(spaces[0])) {
        return Err(CliError::new("Primary space unavailable or access denied", EXIT_USAGE));
    }
    out.insert("status".into(), json!("connected"));
    out.insert("primary".into(), json!(spaces[0]));
    out.insert("unavailable".into(), json!(spaces.iter().filter(|s| !available.contains(&json!(s))).collect::<Vec<_>>()));
    out.extend(report);
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn r5_update_states() {
        let r = json!({"version": "99.0.0", "min_version": "98.0.0", "tag": "v99.0.0"});
        assert_eq!(update_state("0.3.0", &r), Some("required"));
        let r = json!({"version": "99.0.0", "min_version": "0.3.0"});
        assert_eq!(update_state("0.3.0", &r), Some("available"));
        let r = json!({"version": "0.3.0", "min_version": "0.3.0"});
        assert_eq!(update_state("0.3.0", &r), None);
        assert_eq!(update_state("0.10.0", &json!({"version": "0.9.0", "min_version": "0.1.0"})), None, "numeric, not text order");
        let none = versions(None, Path::new("/nonexistent"));
        assert_eq!(none["server"], Value::Null);
    }

    #[test]
    fn d1_header_kinds_never_show_values() {
        let token = Path::new("/h/.config/ax/storage-token");
        let entry = |auth: &str| json!({"type": "http", "url": "u", "headers": {"Authorization": auth}});
        let command = crate::install::token_header("/h/.config/ax/storage-token", false).unwrap();
        assert_eq!(header_kind(Some(&entry(&command)), token), "command");
        assert_eq!(header_kind(Some(&entry("AX_STORAGE_AUTHORIZATION")), token), "environment");
        assert_eq!(header_kind(Some(&json!({"type": "http", "url": "u"})), token), "none");
        assert_eq!(header_kind(None, token), "none");
        assert_eq!(header_kind(Some(&entry("Bearer secret-value")), token), "other");
        let other = crate::install::token_header("/elsewhere/token", false).unwrap();
        assert_eq!(header_kind(Some(&entry(&other)), token), "other");
    }
}
